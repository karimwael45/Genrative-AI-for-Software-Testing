# Phase 2 test design and artifact history

## Test design and gate G1

The tester selects elements in a saved inspection and supplies requirements. `model/test_design.py` sends the selected records through the provider layer with the same untrusted page-data wrapper used for inspection assistance. The backend validates the structured reply and its element IDs. It clears an expected result when the model flags uncertainty or cannot quote supporting words from the tester's requirements or answers. The tester checks that the quoted words actually support the expected result.

The tester can edit cases and their steps, provide an answer to one or more open questions, or resolve questions in a manual edit. Clarification keeps unanswered questions on the next draft and records the answers used for revision. The existing usage panel includes each model call under `test_design` with provider, tokens and model-only time. An offline mock opens an empty manual draft, labeled in the workspace.

Each saved edit or model refinement creates a new draft. G1 requires the version reviewed by the tester, at least one case, confirmed expected results, and no open questions. Element actions need unique locators from the inspection. Navigation steps stay on the inspected origin. On approval, the backend records the decision against the reviewed version. The code route reads the latest plan, checks its approval and uses the associated inspection.

## Version history

Plans, generated code, and code changed by a repair share the `artifact_versions` table. The history panel lists versions and notes. The unified diff compares the plan contents or the Python source, including locator changes. Restore copies the earlier contents to a new draft. Approval of an earlier version remains in history, and the draft needs review before it can advance. The backend checks the latest version when saving an edit, applying a repair, or approving a reviewed artifact so an intervening change is visible.

## Demonstration

1. Open the workspace with the instructor's page running on an allowed origin and a configured real provider. Inspect the page and select the elements the proposed case needs.
2. Enter a requirement that leaves an observable result open, for example “Enter a malformed email and submit.” Draft a plan and review the question. Answer it with the actual expected wording from the site requirements.
3. Use **Update draft with answers**, review the case, and edit its title or steps. Save the edit. Click **Approve plan (G1)** and point out that the approved ID fills the **Test code** form.
4. Open **Version history**, compare the draft versions, and restore an earlier one. Show the new version number, draft status and retained prior versions. Review and approve a complete draft before handing off to code generation.

Run the slice tests with `python -m pytest tests/test_routes_design.py -q`.

The [recorded session data](../../evidence/phase2-karim/test-design-session.json) covers a local email form that was inspected in headed Chromium. A temporary CPU adapter ran Qwen2.5 0.5B Instruct through the provider interface with JSON output constrained to one case. The tester corrected the action and confirmed the expected result before approving version 3. The record includes both model calls, the approved plan, and version 4 after restoring an earlier draft.

The [Groq browser session](../../evidence/phase2-karim/groq-test-design-session.json) records demo steps 2 and 10 against the repository's login fixture. Both test-design calls (draft and clarification) used `openai/gpt-oss-20b` with provider-reported tokens and zero fallback calls. It shows G1 blocking code generation before approval, the tester approving plan version 3, and list, diff, and restore through the Plan, Code, and Maintenance panels. Restores created new drafts and the previously approved versions remained accessible.
