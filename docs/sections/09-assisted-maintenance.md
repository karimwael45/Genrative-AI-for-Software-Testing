# 9. Assisted maintenance and gate G4 (Phase 2, slice D)

When the website changes, the assistant finds what moved, proposes locator repairs with evidence, asks when it cannot tell, and changes the test code only after the tester approves each repair.

```mermaid
flowchart LR
  OLD["Stored inspection<br/>(baseline the code is built on)"] --> DIFF
  RESCAN["Rescan (tester clicks)<br/>new stored inspection"] --> DIFF["diff_inspections<br/>added / removed / changed"]
  DIFF --> PROP["propose_repairs<br/>deterministic scoring"]
  CODE["Approved code version<br/>LOCATORS table"] --> PROP
  PROP --> ST{"candidates"}
  ST -->|"one plausible"| P["proposed"]
  ST -->|"two or more close"| Q["needs_clarification<br/>tester picks"]
  ST -->|"none"| N["no_candidate<br/>flagged, no fake repair"]
  Q -->|answer| P
  P --> G4{{"G4 Approve / Reject<br/>one repair at a time"}}
  G4 -->|approve| NEW["New code version<br/>locator changed only,<br/>revalidated"]
  G4 -->|reject| KEEP["Code unchanged"]
```

## What the assistant does

1. **Rescan** (`POST /api/rescan`, tester-triggered). It re-runs the same inspector on the stored URL and scope, with the same allowlist checks, and saves a **new** inspection. The old one is never changed. With a `codeId`, the baseline is the inspection that code version was built on, because element IDs (`el-1`, ...) only mean something inside the scan that produced them. If the tester typed a different inspection ID, it is replaced and a note says so.
2. **Diff** (`diff_inspections`, `GET /api/diff`). Elements are matched by stable keys, in order: `id` attribute, test id, role plus label (only when that pair is unique on both sides). Never by element ID, because the runner renumbers IDs on every scan. The result lists added, removed and changed elements (each change as field, before, after), and a count of unchanged ones.
3. **Repair proposals** (`propose_repairs`). For every locator in the code's `LOCATORS` table that no longer matches exactly one element, the assistant looks for the old element in the new scan. Scoring is deterministic and uses no model: role match 0.4, label similarity 0.3, attribute overlap 0.3. A candidate must score at least 0.5 and have a **unique** locator (`matchCount == 1`) in the new scan.
4. **Ambiguity.** If the runner-up scores within 0.1 of the best candidate, the repair becomes `needs_clarification` with a question and the candidates. The assistant never picks; the tester answers (`POST /api/repairs/{id}/answer`), which turns it into a normal proposal for that candidate.
5. **Removed element.** If nothing plausible exists, the status is `no_candidate`. It is shown as a warning with no repair offered, so a real failure is not hidden.

## Gate G4: what is enforced in the backend

| Rule | Enforcement |
|---|---|
| Only the tester applies a repair | `approve` is a separate call per repair; nothing is applied during rescan. |
| One repair at a time | Each repair is approved or rejected on its own. |
| Only a clear proposal can be approved | Status must be `proposed`; otherwise 409. |
| Concurrent clicks cannot double-apply | The status change is guarded by the expected status in the storage layer. The new source is computed **before** the claim, so a failure rolls the repair back to `proposed`. |
| Assertions are never touched | The repair edits one `LOCATORS` entry. Tests and `expect` lines stay the same. |
| Stale code is refused | If another version was saved in between (for example a tester edit), approve returns 409 "rescan". |
| The result is reviewable | The repaired code is a **new version** in `artifact_versions`; the old version stays and can be compared or restored. |

## Keeping the repaired code valid

The runner renumbers element IDs for every scan, so a repaired code version cannot keep the old IDs. On approval the code moves to the new inspection: the keys of `LOCATORS`, the `find()` arguments, the spec and `locatorsUsed` are renamed to the new scan's numbering. Elements that do not exist in the new scan become `stale-el-N` (and are skipped by later rescans). The mapping is stored as `idMap` with `repairOf`, and the code is validated again. The new version has status `approved` only if validation passes; otherwise it is a `draft` that needs a review. All repairs of one rescan can be applied one after another.

## Storage and API

- Table `repairs` (`repairId`, code, versions, old and new inspection, status, candidates, question, chosen element, applied version, optional model text) with a fixed set of allowed status transitions.
- Endpoints: `POST /api/rescan`, `GET /api/diff`, `GET /api/repairs`, `GET /api/repairs/{id}`, `POST /api/repairs/{id}/answer | approve | reject`. Field-level contract: `contracts/api.md`, fixture `contracts/sample-diff.json`.
- UI: the panel **Maintenance: rescan and repair** (`web/maintenance.js`). It shows the change list with old and new values, a repair card per locator with its evidence, Approve and Reject, and a question with radio choices for ambiguous cases. `?mock=1` shows sample data without a browser.

## Tests

`tests/test_maintenance.py`, `test_repair_storage.py`, `test_routes_maintenance.py`, `test_code_sample.py` (logic, storage and routes) and `e2e/test_phase2_ui.py` (a real browser against a small site in four versions: renamed id, two possible replacements, removed element, unchanged). They cover: a renamed id is repaired, a removed element gets no fake repair, two candidates trigger a question, an approved repair leaves assertions untouched, the old snapshot is kept, a stale code version is refused.

## Known limits

- The scoring thresholds (0.5 and 0.1) are first estimates. They were checked on the test site, not on a large set of real pages.
- When the `id` attribute **and** the label both change, the diff lists the element as removed plus added, while the repair still links them.
- Two removed elements can both claim the same new element; the tester sees both proposals and decides.
- Only locators are repaired. A changed page flow, a changed expected text or a new step is reported by the diff but not repaired.
- The model is not used for repairs. An optional, clearly labelled model explanation of ambiguous candidates is reserved in the contract (`modelExplanation`) but not generated.
- A failed rescan shows the raw browser error (HTTP 400). The inspector needs a visible desktop session (headed Chromium).
