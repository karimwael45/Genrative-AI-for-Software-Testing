"""Assisted maintenance logic: compare two stored inspections (slice D).

Elements are matched by stable keys (id attribute, test id, role + label),
never by element ID, because element IDs can be renumbered between scans.
"""
import ast
import json
from collections import defaultdict
from difflib import SequenceMatcher

from app.schemas import (Diff, Element, ElementChange, FieldChange, Inspection, Locator,
                         Repair, RepairCandidate)

TEST_ID_ATTRIBUTES = ("data-testid", "data-test", "data-test-id")


def _id_key(element: Element):
    value = element.attributes.get("id")
    return value or None


def _test_id_key(element: Element):
    for name in TEST_ID_ATTRIBUTES:
        value = element.attributes.get(name)
        if value:
            return (name, value)
    return None


def _role_label_key(element: Element):
    return (element.role, element.label) if element.label else None


# Passes run in order of how stable the key is.
MATCH_PASSES = (
    ("id", _id_key),
    ("test id", _test_id_key),
    ("role+name", _role_label_key),
)


def _match(old_elements, new_elements):
    """Return ([(old, new, matchedBy)], unmatched_old, unmatched_new)."""
    pairs = []
    old_left = list(old_elements)
    new_left = list(new_elements)
    for matched_by, key_of in MATCH_PASSES:
        old_groups, new_groups = defaultdict(list), defaultdict(list)
        for element in old_left:
            key = key_of(element)
            if key is not None:
                old_groups[key].append(element)
        for element in new_left:
            key = key_of(element)
            if key is not None:
                new_groups[key].append(element)
        used_old, used_new = set(), set()
        for key, olds in old_groups.items():
            news = new_groups.get(key, [])
            # Only a one-to-one key is a safe match; duplicates stay unmatched.
            if len(olds) == 1 and len(news) == 1:
                pairs.append((olds[0], news[0], matched_by))
                used_old.add(olds[0].id)
                used_new.add(news[0].id)
        old_left = [e for e in old_left if e.id not in used_old]
        new_left = [e for e in new_left if e.id not in used_new]
    return pairs, old_left, new_left


def _locator_key(locator):
    return (locator.strategy, locator.value, locator.name)


def _locator_label(key):
    strategy, value, name = key
    return f"locator.{strategy}:{value}" + (f"[{name}]" if name else "") + ".matchCount"


def element_changes(old: Element, new: Element) -> list[FieldChange]:
    changes = []
    for field in ("role", "label", "text", "tag"):
        before, after = getattr(old, field), getattr(new, field)
        if before != after:
            changes.append(FieldChange(field=field, before=before, after=after))
    for name in sorted(set(old.attributes) | set(new.attributes)):
        before, after = old.attributes.get(name), new.attributes.get(name)
        if before != after:
            changes.append(FieldChange(field=f"attributes.{name}", before=before, after=after))
    old_locators = {_locator_key(loc): loc for loc in old.candidateLocators}
    for loc in new.candidateLocators:
        key = _locator_key(loc)
        previous = old_locators.get(key)
        if previous is not None and previous.matchCount != loc.matchCount:
            changes.append(FieldChange(field=_locator_label(key),
                                       before=previous.matchCount, after=loc.matchCount))
    return changes


def diff_inspections(old: Inspection, new: Inspection) -> Diff:
    pairs, removed, added = _match(old.elements, new.elements)
    changed, unchanged = [], 0
    for old_element, new_element, matched_by in pairs:
        changes = element_changes(old_element, new_element)
        if changes:
            changed.append(ElementChange(oldElementId=old_element.id, newElementId=new_element.id,
                                         matchedBy=matched_by, changes=changes))
        else:
            unchanged += 1
    return Diff(oldInspectionId=old.inspectionId or "", newInspectionId=new.inspectionId or "",
                added=added, removed=removed, changed=changed, unchangedCount=unchanged)


# ---- Repair proposals ----

MATCHED_SCORE = {"id": 0.95, "test id": 0.95, "role+name": 0.9}
PLAUSIBLE_SCORE = 0.5   # below this a candidate is not offered
AMBIGUITY_MARGIN = 0.1  # runner-up this close to the best makes the case ambiguous


def _primary_locator(element: Element) -> Locator | None:
    """The locator a test would use: first unique one, else the first one."""
    for locator in element.candidateLocators:
        if locator.unique:
            return locator
    return element.candidateLocators[0] if element.candidateLocators else None


def _still_valid(locator: Locator, element: Element) -> bool:
    """True when the old locator is still on the element and not known to be non-unique."""
    for candidate in element.candidateLocators:
        if _locator_key(candidate) == _locator_key(locator):
            return candidate.unique is not False
    return False


def _best_new_locator(element: Element, before: Locator) -> Locator | None:
    """Prefer a unique locator of the same strategy, then any unique one."""
    unique = [loc for loc in element.candidateLocators if loc.unique]
    for loc in unique:
        if loc.strategy == before.strategy:
            return loc
    return unique[0] if unique else None


def _change_evidence(old: Element, new: Element) -> list[str]:
    evidence = []
    for field in ("role", "label"):
        if getattr(old, field) == getattr(new, field):
            evidence.append(f"{field} '{getattr(old, field)}' unchanged")
        else:
            evidence.append(f"{field} changed '{getattr(old, field)}' -> '{getattr(new, field)}'")
    for name in sorted(set(old.attributes) | set(new.attributes)):
        before, after = old.attributes.get(name), new.attributes.get(name)
        if before != after:
            evidence.append(f"{name} changed {before} -> {after}")
    return evidence


def _similarity(old: Element, new: Element) -> tuple[float, list[str]]:
    """Deterministic score (0 to 1) and the evidence behind it."""
    score, evidence = 0.0, []
    if old.role == new.role:
        score += 0.4
        evidence.append(f"role {old.role} unchanged")
    if old.label == new.label:
        score += 0.3
        evidence.append(f"label '{old.label}' unchanged")
    else:
        ratio = SequenceMatcher(None, old.label.lower(), new.label.lower()).ratio()
        score += 0.3 * ratio
        evidence.append(f"label changed '{old.label}' -> '{new.label}' (similarity {ratio:.2f})")
    compared = [(k, v) for k, v in old.attributes.items() if k != "id"]
    if compared:
        same = [k for k, v in compared if new.attributes.get(k) == v]
        score += 0.3 * len(same) / len(compared)
        evidence.extend(f"{k}={old.attributes[k]} unchanged" for k in same
                        if old.attributes[k] not in (False, "", None))
    else:
        score += 0.3 * (1 if not new.attributes else 0.5)
    return round(score, 2), evidence


def _candidate(new_element: Element, before: Locator, score: float, evidence: list[str]):
    locator = _best_new_locator(new_element, before)
    if locator is None:
        return None
    return RepairCandidate(newElementId=new_element.id, locator=locator,
                           score=score, evidence=evidence)


def propose_repairs(codeId: str, codeVersion: int, locatorsUsed: list[str],
                    old: Inspection, new: Inspection) -> list[Repair]:
    """One repair per used element whose old locator no longer matches exactly one element.

    Ambiguity is never resolved here: close candidates produce a question.
    """
    old_by_id = {e.id: e for e in old.elements}
    unknown = [i for i in locatorsUsed if i not in old_by_id]
    if unknown:
        raise ValueError(f"Locators used by the code are not in the old inspection: {', '.join(unknown)}")
    new_by_id = {e.id: e for e in new.elements}
    pairs, _removed, added = _match(old.elements, new.elements)
    matched = {o.id: (n, by) for o, n, by in pairs}

    repairs = []
    for element_id in dict.fromkeys(locatorsUsed):
        old_element = old_by_id[element_id]
        before = _primary_locator(old_element)
        if before is None:
            continue
        pair = matched.get(element_id)
        if pair and _still_valid(before, pair[0]):
            continue  # still matches exactly one element, nothing to repair
        candidates = []
        if pair:
            new_element, matched_by = pair
            candidate = _candidate(new_element, before, MATCHED_SCORE[matched_by],
                                   [f"matched by {matched_by}"] + _change_evidence(old_element, new_element))
            if candidate:
                candidates.append(candidate)
        else:
            for new_element in added:
                score, evidence = _similarity(old_element, new_element)
                if score >= PLAUSIBLE_SCORE:
                    candidate = _candidate(new_element, before, score, evidence)
                    if candidate:
                        candidates.append(candidate)
            candidates.sort(key=lambda c: (-c.score, c.newElementId))
        status, question = "proposed", None
        if not candidates:
            status = "no_candidate"
        elif len(candidates) > 1 and candidates[0].score - candidates[1].score <= AMBIGUITY_MARGIN:
            status = "needs_clarification"
            options = " or ".join(f"'{c.locator.name or c.locator.value}' ({c.newElementId})" for c in candidates)
            question = (f"The locator for '{old_element.label}' no longer matches exactly one element. "
                        f"Which one is it now: {options}?")
        else:
            candidates = candidates[:1]  # one clearly best candidate
        repairs.append(Repair(codeId=codeId, codeVersion=codeVersion,
                              oldInspectionId=old.inspectionId or "", newInspectionId=new.inspectionId or "",
                              oldElementId=element_id, locatorBefore=before, status=status,
                              candidates=candidates, question=question))
    return repairs


# ---- Applying an approved repair to generated code (gate G4) ----

class RepairApplyError(Exception):
    """The locator table or the entry to repair cannot be edited safely."""


def _locator_dict(locator: Locator) -> dict:
    entry = {"strategy": locator.strategy, "value": locator.value}
    if locator.name is not None:
        entry["name"] = locator.name
    return entry


def apply_locator_repair(source: str, element_id: str, before: Locator, after: Locator) -> str:
    """Return source with only the LOCATORS entry of element_id replaced.

    Only the text of that one entry's value is replaced, so no other character of the
    code (assertions included) can change. Refuses when the table or entry is missing,
    is not plain literals, or no longer holds the locator the repair was proposed for.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise RepairApplyError(f"Code does not parse: {exc.msg}") from None
    table = next((n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
                  and any(isinstance(t, ast.Name) and t.id == "LOCATORS" for t in n.targets)), None)
    if table is None:
        raise RepairApplyError("The code has no LOCATORS table")
    node = next((v for k, v in zip(table.keys, table.values)
                 if isinstance(k, ast.Constant) and k.value == element_id), None)
    if node is None:
        raise RepairApplyError(f"LOCATORS has no entry for {element_id}")
    try:
        current = ast.literal_eval(node)
    except ValueError:
        raise RepairApplyError(f"The LOCATORS entry for {element_id} is not a plain literal") from None
    if current != _locator_dict(before):
        raise RepairApplyError(f"The LOCATORS entry for {element_id} changed since the repair was proposed")
    raw = source.encode("utf-8")
    starts = [0]
    for line in raw.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)
    start = starts[node.lineno - 1] + node.col_offset
    end = starts[node.end_lineno - 1] + node.end_col_offset
    updated = (raw[:start] + json.dumps(_locator_dict(after)).encode("utf-8") + raw[end:]).decode("utf-8")
    ast.parse(updated)
    return updated


def current_locators(source: str) -> dict | None:
    """The code's LOCATORS table as {elementId: locator dict}, or None if it cannot be read."""
    try:
        tree = ast.parse(source)
        table = next(n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
                     and any(isinstance(t, ast.Name) and t.id == "LOCATORS" for t in n.targets))
        return ast.literal_eval(table)
    except (SyntaxError, StopIteration, ValueError):
        return None


STALE_PREFIX = "stale-"


def is_stale(element_id: str) -> bool:
    return element_id.startswith(STALE_PREFIX)


def element_id_map(old: Inspection, new: Inspection) -> dict[str, str]:
    """{old element ID: new element ID} for every element matched between two scans.

    The runner numbers elements in page order on every scan, so the same element can
    have a different ID in the new scan. Matching uses the stable keys of the diff.
    """
    pairs, _removed, _added = _match(old.elements, new.elements)
    return {o.id: n.id for o, n, _by in pairs}


def rename_element_ids(source: str, mapping: dict[str, str]) -> str:
    """Rename element IDs in the LOCATORS keys and in find(page, "<id>") calls.

    Only those string literals are replaced, by their exact positions, all in one pass
    (so swaps such as el-3 <-> el-5 are safe). Locator values and assertions are untouched.
    """
    mapping = {k: v for k, v in mapping.items() if k != v}
    if not mapping:
        return source
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise RepairApplyError(f"Code does not parse: {exc.msg}") from None
    table = next((n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
                  and any(isinstance(t, ast.Name) and t.id == "LOCATORS" for t in n.targets)), None)
    if table is None:
        raise RepairApplyError("The code has no LOCATORS table")
    keys = [k.value for k in table.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
    renamed = [mapping.get(k, k) for k in keys]
    if len(set(renamed)) != len(renamed):
        raise RepairApplyError("Renaming the element IDs would give two LOCATORS entries the same ID")
    nodes = [k for k in table.keys if isinstance(k, ast.Constant) and k.value in mapping]
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "find"
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in mapping):
            nodes.append(node.args[1])
    raw = source.encode("utf-8")
    starts = [0]
    for line in raw.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)
    spans = sorted((starts[n.lineno - 1] + n.col_offset, starts[n.end_lineno - 1] + n.end_col_offset, n.value)
                   for n in nodes)
    out, last = [], 0
    for start, end, value in spans:
        out += [raw[last:start], json.dumps(mapping[value]).encode("utf-8")]
        last = end
    updated = (b"".join(out) + raw[last:]).decode("utf-8")
    ast.parse(updated)
    return updated


def rename_in_spec(spec, mapping: dict[str, str]):
    """The same renaming inside the stored test spec (steps and assertions)."""
    if not isinstance(spec, dict):
        return spec
    spec = json.loads(json.dumps(spec))
    for test in spec.get("tests", []):
        for item in test.get("steps", []) + test.get("assertions", []):
            if isinstance(item, dict) and item.get("elementId") in mapping:
                item["elementId"] = mapping[item["elementId"]]
    return spec


def reconcile_with_code(repairs: list[Repair], source: str, new: Inspection) -> list[Repair]:
    """Make repairs describe the locator the code really holds now.

    A rescan may compare against an older baseline than the code. If the code's current
    locator is already valid in the new snapshot, the repair is dropped. If it is not,
    the repair is kept and its locatorBefore becomes the code's real locator.
    """
    table = current_locators(source)
    if table is None:
        return repairs
    reconciled = []
    for repair in repairs:
        entry = table.get(repair.oldElementId)
        if entry is None:
            reconciled.append(repair)
            continue
        current = Locator(strategy=entry.get("strategy", ""), value=entry.get("value", ""), name=entry.get("name"))
        if _locator_key(current) == _locator_key(repair.locatorBefore):
            reconciled.append(repair)
        elif not any(_still_valid(current, element) for element in new.elements):
            reconciled.append(repair.model_copy(update={"locatorBefore": current}))
    return reconciled
