# Shared API contracts

## Execution (Phase 2, Slice C)

Shared files changed for this slice include this contract, app/schemas.py (feedback and strict consent), app/storage.py (runs and PNG evidence), and web/index.html (approval and review controls).

- POST /api/runs/{runId}/feedback accepts {feedback} (1–1000 nonblank characters) for a finished run and returns the updated TestRun with optional feedback. This never calls the model. Send the failure summary as runResult with feedback to the existing code revision route. Execution-linked revisions must preserve existing assertions.
- POST /api/runs/{runId}/rerun accepts the same RunRequest as creation and returns a new TestRun (202). The parent must be finished and match codeId. Review and submit the latest approved version, including G4 repairs. A newer draft blocks execution until approved. A stale version returns 409, never silent substitution.
- Send a fresh Idempotency-Key (1–64 letters, digits, underscores or hyphens) per consent. Reuse or concurrent execution for the same code returns 409. Without a key, each parent/version pair (including initial creation) can be submitted once. History is newest first. PNGs are stored by run and artifact ID in SQLite.

- `GET /api/runs?codeId=...` returns RunList `{runs: TestRun[]}` for that code. Empty runs means supported but no history.
- `POST /api/runs` accepts RunRequest `{codeId, codeVersion, approved: true}` and returns a TestRun (200/201/202). This is an explicit one-run G3 approval; reruns need another approval. Backend must atomically verify the exact version is latest, G2-approved, and valid, recheck origin/locators, and reject stale/unapproved/invalid code with 409. UI checks never replace backend enforcement. Do not execute on GET or restore.
- `GET /api/runs/{runId}` returns TestRun for polling. Status: queued/running/passed/failed/error/cancelled. Only queued/running are nonterminal.
- TestRun: runId, codeId, codeVersion, status, startedAt/finishedAt (nullable timestamps), durationMs (nullable, browser execution only), tests[], artifacts[], error (nullable). Each test: testId, title, status (passed/failed/skipped/error), durationMs, error. Each artifact: artifactId, name.
- `GET /api/runs/{runId}/artifacts/{artifactId}` serves an authorized stored artifact; resolve IDs inside the run's artifact directory, never accept arbitrary filesystem paths. UI builds same-origin links from IDs.
- Backend failures use `{error: "..."}` and non-2xx status. Request replay/duplicate execution prevention belongs to the backend. A network failure after POST has an uncertain outcome: the UI must ask the tester to refresh history rather than automatically retry POST.

The UI keeps historical outcomes tied to their original code version, resets approval when code changes, and copies failures into revision feedback only on an explicit click. No demo/mock execution response is shipped with the product UI.

GET / serves the UI. GET /web/sample-inspection.json serves a synthetic fixture.
POST /api/inspect accepts {"url":"http://localhost:8000/login"} and an optional "scope": {"selector": "#login-form" or null, "types": ["button","input"]} to refine the inspection; returns an inspection matching sample-inspection.json with a stored UUID and an inspectedAt UTC timestamp set by the backend when it is saved. The scope is forwarded to the worker and stored with the inspection.
GET /api/inspections/{inspectionId} returns a stored inspection without re-running the worker; unknown or malformed IDs return 404.
POST /api/assist accepts inspectionId, elementIds (nonempty array), goal, and optional clarificationAnswer (the tester's reply to the previous clarification question); returns the response shape in sample-model-call.json. The original fields (message, model, inputTokens, outputTokens, responseTimeMs, tokenCountsEstimated) are unchanged; the structured fields (summary, observations, nextAction, clarification, assumptions, grounding, provider, cached, outputValid, fallbackUsed, fallbackReason, logId) are additive. Every call is stored in the logs table.
GET /api/logs[?inspectionId=...] returns {calls, freshCalls, averageResponseTimeMs}; cached (reused) results are excluded from the average.
Errors use a non-2xx status and {"error":"message"}. Request validation uses 422; missing inspections 404; timeout 504; model stub 501; model provider unavailable or rate limited 503.
The worker accepts one JSON object with url (and optional scope) on stdin and emits one inspection or error JSON object on stdout. Worker errors exit nonzero.
Canonical field models are in app/schemas.py. Samples are synthetic, not demo evidence.

## Inspection fields (final naming: camelCase)
- Inspection: inspectionId, sourceUrl, inspectedAt, scope, inspectionTimeMs (browser time), elements.
- Element (required): id, role, label, attributes, candidateLocators. Optional: tag, labelSource (e.g. "aria-label", "label[for]", "placeholder"), text.
- Locator: strategy, value, optional name, matchCount (>= 0, measured on the live page), unique. If the worker omits unique, the backend sets it to matchCount == 1.
- Element IDs must be unique within an inspection; worker output with duplicate IDs or a negative matchCount is rejected with 400 and not stored.
- Fields not listed here are dropped before storage. Agree on new fields in this file and app/schemas.py first.

## Maintenance (Phase 2, slice D)
POST /api/rescan accepts {inspectionId, codeId?}. Re-runs the inspector on the stored sourceUrl and scope, stores a NEW inspection (the old one is kept), and returns {newInspectionId, baselineInspectionId, note, diff, repairs}. Tester-triggered only. With a codeId the baseline is always the inspection that code version is built on (element IDs only mean something in that scan); if the typed inspectionId differs it is replaced and `note` says so, otherwise `note` is null. `stale-` entries are skipped.
GET /api/diff?old=&new= returns a Diff (sample-diff.json). Unknown IDs return 404.
GET /api/repairs/{repairId} returns one Repair. GET /api/repairs?codeId= lists them.
POST /api/repairs/{repairId}/answer accepts {chosenElementId}; only valid when status is needs_clarification and the ID is a listed candidate. Sets status to proposed with that candidate.
POST /api/repairs/{repairId}/approve (gate G4) applies one repair. Refused with 409 unless status is proposed. Creates a new code version that changes only the locator; assertions are untouched. That version moves to the repair's newInspectionId: element IDs in LOCATORS keys, find() calls, spec and locatorsUsed are renamed to the new scan's numbering (an element missing from it becomes `stale-<id>`), it stores idMap and repairOf, and it is validated again. It is approved only if that validation passes, otherwise draft. Every repair of one rescan can be applied in turn; any other version in between (for example a tester edit) gives 409 "rescan". Sets status applied, appliedCodeVersion and appliedCodeStatus.
POST /api/repairs/{repairId}/reject sets status rejected.
Rules: a removed element yields status no_candidate with no candidates. Two or more plausible candidates yield needs_clarification and a question; the assistant never picks. Model text is optional, stored in modelExplanation and labelled as a suggestion in the UI. Candidate locators must be unique (matchCount 1) in the new snapshot.

### Diff fields
Diff: oldInspectionId, newInspectionId, added[Element], removed[Element], changed[{oldElementId, newElementId, matchedBy, changes[{field, before, after}]}], unchangedCount. Elements are matched by stable keys (id attribute, test id, role+name), not by element ID.
### Repair fields
Repair: repairId, codeId, codeVersion, oldInspectionId, newInspectionId, oldElementId, locatorBefore, status (proposed | needs_clarification | no_candidate | approved | rejected | applied), candidates[{newElementId, locator, score, evidence[]}], question, chosenElementId, locatorAfter, appliedCodeVersion, appliedCodeStatus, modelExplanation.

## Generated code format: locator table (Phase 2, agreed with Mohamed)
Generated test code keeps every locator in ONE module-level `LOCATORS` dict, keyed by the element ID from the inspection. Each value has the same fields as a Locator: `strategy`, `value`, optional `name`. Only string literals are allowed in the table, so a repair can edit it safely.
Page objects and tests use `LOCATORS["el-1"]` and never contain raw locator strings. Assertions never contain locators.
`CodeVersion.locatorsUsed` lists exactly the keys of `LOCATORS`.
A repair (gate G4) changes only the entry for one element ID in `LOCATORS`, and nothing else in the source except renaming element IDs (keys and find() arguments) to the new scan's numbering. If the entry cannot be found (for example the tester moved it by hand), the repair is refused with a clear error and the code is left unchanged.
`contracts/sample-code.json` is the fixture. `validate_code` should check that every `LOCATORS` entry exists in the inspection.

## Test implementation (Phase 2, slice B)
POST /api/code accepts {planId, inspectionId?}. Gate G1: the test plan (a `testcases` version) must have status approved, otherwise 409 and no model call. Returns a CodeVersion plus `usage` (the model call) and `logId`. The code id is `code-<planId>`; generating again adds a new version.
GET /api/code/{codeId}[?version=N] returns the latest (or the given) CodeVersion. Unknown code or version: 404.
PUT /api/code/{codeId} accepts {source, note?}: the tester's edit, validated against the stored inspection and saved as a NEW draft version (`spec` becomes null because the code was edited by hand).
POST /api/code/{codeId}/approve (gate G2) refuses with 409 and the validation report unless validation passes. Sets status approved and approvedAt on that exact version.
POST /api/code/{codeId}/revise accepts {feedback, runResult?}. The model proposes changed steps/assertions; the result is a NEW draft version plus `assertionChanges` ({testId, added[], removed[], weakened}), `unclear` (questions for the tester), `notes`, `usage`, `logId`, `saved`. Revisions that remove or reduce assertions are flagged, never hidden. Code edited by hand returns 409 (revise needs the stored `spec`).
GET /api/usage[?inspectionId=&sourceUrl=] returns every model call plus averages: `averageResponseTimeMs` over FRESH calls only, `cachedCalls`, `inputTokens`, `outputTokens`, `estimatedTokenCalls`, `fallbackCalls`, `byKind` (inspect_assist, codegen, revise), `byPage`, `session` (since server start) and, with inspectionId, `browserTimeMs.inspection`. Model time and browser time are never added together.

### CodeVersion fields
codeId, planId, inspectionId, version, status (draft | approved), source, locatorsUsed (exactly the keys of LOCATORS), validation, warnings[], spec (steps and assertions the source was rendered from, or null after a hand edit), createdBy (model | tester | revision | repair), approvedAt. Versions made by a repair also have idMap ({element ID in the repair's old scan: ID now in the code}) and repairOf ({oldInspectionId, newInspectionId}).
validation: {syntaxOk, syntaxError?, blockedConstructs[], problems[], locatorReport[{elementId, status, message}], ok}. locatorReport status: ok | unknown_element | not_observed | not_unique | invalid | unchecked. `ok` is true only when the syntax is valid, nothing is blocked, there are no problems and every locator is ok.

### What the generated code looks like (for the runner)
- It is a pytest module using the `page` fixture (pytest-playwright) and `playwright.sync_api.expect`.
- `BASE_URL` is the inspected page URL (an allowed origin). Every test starts with `page.goto(BASE_URL)` through the page object.
- All locators are in the LOCATORS table; `find(page, "el-1")` builds the locator. Tests contain no raw locator strings.
- Imports are limited to playwright, re and pytest. `validate_code` blocks eval/exec/open, dunder access, `page.evaluate`, `route`, `set_input_files`, new browsers/contexts, and `goto` to anything but BASE_URL or a literal URL on an allowed origin.
- Assertions come from the approved plan's expected results. A test case with no checkable assertion is skipped and reported (`spec.skipped`, `warnings`), never emitted as a test that cannot fail.

### What the plan must contain (for the test-design slice)
testCases[]: id, title, steps[{action: fill|select|click|check|navigate, elementId, value?}], expectedResult, needsClarification. Optional `assertions[{kind, elementId?, text?}]` per case; when present the model is not called for that case. Kinds: visible, hidden, enabled, disabled, checked, text_contains, value, url_contains, text_visible. `contracts/sample-plan.json` is the fixture.
An assertion may cite any observed element that has a unique locator, not only the ones the steps touch. The inspection is a snapshot taken BEFORE the steps run, so an element that appears only as a result of them (an error message, a banner) has no element ID: such an outcome is checked with text_visible or url_contains. Write expected results with the wording the page is expected to show, so there is something grounded to check.

## Test design (Phase 2, slice A)

- `POST /api/plans` accepts `{inspectionId, elementIds, requirements}` and creates a draft. Only selected elements from the saved inspection enter the prompt. Returns TestPlan plus `usage` and `logId`.
- `GET /api/plans/{planId}[?version=N]` reads the latest plan or a specific historical version.
- `PUT /api/plans/{planId}` accepts `{baseVersion, requirements, testCases, openQuestions}` and creates a new draft from the tester's edits. The inspection and selected IDs are preserved.
- `POST /api/plans/{planId}/clarify` accepts `{baseVersion, answers}`, where `answers` maps one or more outstanding question strings to the tester's answers. Answers to the app's case-specific expected-result questions are saved directly when all submitted questions are of that type, with `usage` and `logId` set to null. Other answers go through model revision. Unanswered questions stay open, and the new draft still requires G1 approval.
- `POST /api/plans/{planId}/approve` accepts `{baseVersion}`. Approves the reviewed version (G1). Returns 409 if the plan has changed, contains unresolved questions or expectations, has no cases, uses a target without a unique observed locator, or uses `check` on anything other than a checkbox or radio button. Editing or restoring creates a draft that needs fresh approval.

TestPlan fields are `planId`, `inspectionId`, `elementIds[]`, `requirements`, `testCases[]`, `openQuestions[]`, `answers` (map), `status` (draft or approved), `version`, `approvedAt`. A case includes `preconditions[]` and `requirementSource` alongside the code-generation fields above. Steps may also record `expectedResult` and `needsClarification`. Unknown or unselected element IDs are refused. Model-generated unresolved results are left blank. Invalid model output returns 422 and a usage log ID. The offline mock returns a labeled empty draft for manual editing.

## Artifact history

- `GET /api/versions?type=testcases|code&artifactId=...` returns `{versions:[{versionId, artifactType, artifactId, version, createdAt, note}]}`, oldest first.
- `GET /api/versions/diff?type=...&artifactId=...&a=N&b=N` returns `{diff}` with unified text differences between two versions. For code this compares the source, including locator repairs. For plans this compares the plan contents, excluding version and approval metadata.
- `POST /api/versions/restore` accepts `{type, artifactId, version, baseVersion?}` and returns the new version record including `payload`. The new version uses the selected content and starts as a draft for fresh review. When given, `baseVersion` must match the latest version (409 if it changed). A missing version returns 404.
- The code approval screen can pass `?version=N` to approve the exact code it reviewed. Code generated for a plan stays tied to that plan's inspection.

