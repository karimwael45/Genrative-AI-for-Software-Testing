# 10. Demo script

Maps the required demonstration sequence to who clicks what. Total time about 12 minutes.

## Before the demo

1. Add the instructor's origin to `allowed_origins` in `config/settings.yaml`. Serve the original site and its modified version on that same origin, one at a time (the rescan reads the same URL).
2. `GROQ_API_KEY` is set in `.env` and `model.provider` is `groq` (a mock answer is never accepted as evidence).
3. Start the assistant: `python start.py`. If the instructor's site needs port 8000, start the assistant on another port and open that one.
4. A visible desktop session is needed (headed Chromium). Open `http://127.0.0.1:8000`.
5. Keep **Usage** and **Version history** visible; they are shared by all steps.

## Steps

For steps 4–7 use the [execution and review walkthrough](09-execution-ui-handoff.md).

| # | Step | Owner | What to click and say |
|---|---|---|---|
| 1 | Inspect the page | Mostafa or Hana | Enter the site URL, **Inspect page**. Show elements, **Evidence** (locators and match counts), source URL tag. Note the inspection ID. G0: a URL on another origin is refused before a browser opens. |
| 2 | Review and approve test cases | Karim | Select elements, enter requirements, draft plan, answer the clarification, edit a step, **Approve plan (G1)**. |
| 3 | Review generated code | Mohamed | Generate code from the approved plan ID. Show `LOCATORS`, the validation report and **Approve code (G2)**. |
| 4 | Approve execution | Hana | Explicit go (G3); the visible browser runs the approved code. |
| 5 | Inspect results | Hana | Pass or fail per test, failure details, screenshots. |
| 6 | Provide feedback | Hana | Give feedback on a failure. |
| 7 | Revise and rerun | Mohamed, Hana | Revise the code from the feedback, approve it, rerun with approval. |
| 8 | Locator change and repair | **Mostafa** | See below. |
| 9 | Ambiguous change | **Mostafa** | See below. |
| 10 | Version diff and restore | Karim | Version history: compare two versions, restore an earlier one (new version, history kept). |
| 11 | Usage | Mohamed | Per-call tokens, model time, browser time shown separately, and the averages. |

## Step 8 (Mostafa): rescan, repair, rerun

Precondition: an approved code version `code-<planId>` built on the inspection from step 1, and the site is switched to the modified version in which one locator changed (for example an element id or its label).

1. In **Maintenance: rescan and repair** enter the inspection ID (it is filled in from the last inspection) and the code ID. Click **Rescan page**. Say: "A new snapshot is stored; the old one is kept."
2. Show the change list: the changed element with old and new values.
3. Show the repair card: old locator, proposed locator, score and evidence, status `proposed`. Say: "Only this locator would change. Assertions are not touched."
4. Click **Approve repair** (gate G4). The card says "Saved as code version N". Open **Version history** and diff N against N-1: only the `LOCATORS` entry (and the renumbered IDs) differ.
5. Rerun the affected test from the execution panel (Hana's part) using the repaired version and show that it passes. If it still fails, say so and show the failure details.

## Step 9 (Mostafa): ambiguous change and a rejection

Precondition: switch to the site version where one old element could be replaced by two similar ones (for example two buttons that both look like the old "Sign in").

1. Rescan with the same code ID.
2. The repair card shows `needs clarification`, the question and two candidates with evidence. There is no Approve button yet. Say: "The assistant does not choose."
3. Click **Use selected answer** with nothing chosen: the UI asks to choose. Select the right candidate, click again. The card becomes `proposed` with a single candidate.
4. Approve it, or click **Reject** on another repair to show that the code stays unchanged.
5. Optional, if time allows: switch to a version where the element is gone. The card says `no candidate`, no repair is offered and the test stays flagged.

## If something goes wrong

| Symptom | What to say or do |
|---|---|
| Rescan returns a browser error | The site is not on `allowed_origins`, or the server is down. Fix and click again; the old snapshot is unaffected. |
| "rescan" conflict (409) when approving | The code changed since the rescan. Rescan again. |
| Model fallback banner | The configured provider failed. Say which provider answered; do not present a mock answer as real. |
| No visible browser | The inspector needs a desktop session. Use the recorded run. |

Offline fallback for the maintenance panel only: open `http://127.0.0.1:8000/?mock=1` to show the panel with sample data (marked MOCK).

## Run evidence to show

Usage records in `evidence/model_usage_log.json` and `GET /api/usage`; approved test cases and code versions in Version history; the test suite: `python -m pytest -q`.
