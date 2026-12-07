"""Static checks for generated Playwright test code (gate G2, slice B).

The code is never executed here. validate_code() parses it and reports:
  * syntax errors;
  * blocked constructs (imports other than playwright/re/pytest, eval/exec/open,
    dunder access, page.evaluate and similar, URLs outside the allowlist);
  * structural problems (no LOCATORS table, raw locator strings outside find(), no tests);
  * a locator report that checks every LOCATORS entry against the stored inspection:
    the element must exist, the locator must be one that was observed, and it must be
    unique (matchCount == 1).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]

ALLOWED_IMPORT_ROOTS = frozenset({"playwright", "re", "pytest"})
FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "__import__", "open", "input", "breakpoint", "globals", "locals",
    "vars", "getattr", "setattr", "delattr", "dir", "exit", "quit",
})
# Methods that run script in the page, touch files, intercept traffic or open new browsers.
FORBIDDEN_ATTRIBUTES = frozenset({
    "evaluate", "evaluate_handle", "eval_on_selector", "eval_on_selector_all", "add_init_script",
    "add_script_tag", "add_style_tag", "expose_function", "expose_binding", "route", "route_from_har",
    "set_input_files", "launch", "launch_persistent_context", "new_context", "connect",
    "connect_over_cdp",
})
# Locator-building calls: allowed only inside find(), so every locator lives in LOCATORS.
RAW_LOCATOR_ATTRIBUTES = frozenset({
    "locator", "get_by_role", "get_by_label", "get_by_test_id", "get_by_placeholder",
    "get_by_alt_text", "get_by_title", "query_selector", "query_selector_all", "frame_locator",
    "wait_for_selector",
})
URL_PATTERN = re.compile(r"https?://[^\s'\"<>]+")


def load_allowed_origins() -> list[str]:
    settings = yaml.safe_load((ROOT / "config/settings.yaml").read_text(encoding="utf-8"))
    return list(settings.get("allowed_origins", []))


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _locators_assignment(tree: ast.AST):
    return next((n for n in tree.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "LOCATORS" for t in n.targets)), None)


def locator_table(source: str) -> dict | None:
    """The LOCATORS table as {elementId: {strategy, value, name?}}, or None if unreadable."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    assignment = _locators_assignment(tree)
    if assignment is None or not isinstance(assignment.value, ast.Dict):
        return None
    try:
        table = ast.literal_eval(assignment.value)
    except ValueError:
        return None
    return table if isinstance(table, dict) else None


def _locator_key(entry: dict) -> tuple:
    return (entry.get("strategy"), entry.get("value"), entry.get("name") or None)


def check_locator(element_id: str, entry, inspection: dict | None) -> dict:
    """One locatorReport item for one LOCATORS entry."""
    def item(status: str, message: str) -> dict:
        return {"elementId": element_id, "status": status, "message": message}

    if not isinstance(entry, dict) or not isinstance(entry.get("strategy"), str) \
            or not isinstance(entry.get("value"), str):
        return item("invalid", "Entry must be a dict with string 'strategy' and 'value'")
    if inspection is None:
        return item("unchecked", "No inspection to check against")
    element = next((e for e in inspection.get("elements", []) if e.get("id") == element_id), None)
    if element is None:
        return item("unknown_element", f"{element_id} is not in the stored inspection")
    observed = [c for c in element.get("candidateLocators", []) if _locator_key(c) == _locator_key(entry)]
    if not observed:
        return item("not_observed", "This locator was not observed for the element")
    count = observed[0].get("matchCount")
    if count != 1:
        return item("not_unique", f"The locator matched {count} elements when inspected; it must match exactly 1")
    return item("ok", "Observed and unique")


def _check_goto(node: ast.Call, origins: set, blocked: list) -> None:
    """page.goto may only open BASE_URL or a literal URL on an allowed origin."""
    target = node.args[0] if node.args else None
    if isinstance(target, ast.Name) and target.id == "BASE_URL":
        return
    if isinstance(target, ast.Constant) and isinstance(target.value, str) \
            and URL_PATTERN.fullmatch(target.value) and origin_of(target.value) in origins:
        return
    blocked.append(f"goto target must be BASE_URL or a literal URL on an allowed origin (line {node.lineno})")


def validate_code(source: str, inspection: dict | None = None, allowed_origins: list[str] | None = None) -> dict:
    """Validate generated code. Never executes it."""
    result = {"syntaxOk": True, "blockedConstructs": [], "problems": [], "locatorReport": [], "ok": False}
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        result["syntaxOk"] = False
        result["syntaxError"] = f"line {exc.lineno}: {exc.msg}"
        return result

    origins = set(allowed_origins if allowed_origins is not None else load_allowed_origins())
    blocked, problems = result["blockedConstructs"], result["problems"]

    find_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "find":
            find_nodes.update(id(n) for n in ast.walk(node))

    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORT_ROOTS:
                    blocked.append(f"import {alias.name} (line {line})")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in ALLOWED_IMPORT_ROOTS:
                blocked.append(f"from {'.' * node.level}{node.module or ''} import ... (line {line})")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES or node.id.startswith("__"):
                blocked.append(f"use of {node.id} (line {line})")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr in FORBIDDEN_ATTRIBUTES:
                blocked.append(f"call to .{node.attr} (line {line})")
            elif node.attr in RAW_LOCATOR_ATTRIBUTES and id(node) not in find_nodes:
                blocked.append(f".{node.attr} outside find(): locators must come from the LOCATORS table (line {line})")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "goto":
            _check_goto(node, origins, blocked)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "BASE_URL" for t in node.targets):
            value = node.value
            if not (isinstance(value, ast.Constant) and isinstance(value.value, str)
                    and origin_of(value.value) in origins):
                blocked.append(f"BASE_URL must be a literal URL on an allowed origin (line {line})")

    assignment = _locators_assignment(tree)
    table = locator_table(source)
    if assignment is None:
        problems.append("The code has no module-level LOCATORS table")
    elif table is None:
        problems.append("LOCATORS must be a dict of plain string literals")
    if not any(isinstance(n, ast.FunctionDef) and n.name.startswith("test_") for n in tree.body):
        problems.append("The code defines no test function (test_*)")

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "find" \
                and id(node) not in find_nodes:
            argument = node.args[1] if len(node.args) > 1 else None
            if not (isinstance(argument, ast.Constant) and isinstance(argument.value, str)):
                problems.append(f"find() needs a literal element ID (line {node.lineno})")
            elif table is not None and argument.value not in table:
                problems.append(f"find() uses {argument.value}, which is not in LOCATORS (line {node.lineno})")

    for element_id, entry in (table or {}).items():
        result["locatorReport"].append(check_locator(element_id, entry, inspection))

    locators_ok = inspection is not None and all(r["status"] == "ok" for r in result["locatorReport"])
    result["ok"] = not blocked and not problems and locators_ok
    return result
