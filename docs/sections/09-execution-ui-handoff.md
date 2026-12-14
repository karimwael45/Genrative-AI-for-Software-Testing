# Execution UI: Karim's handoff

Implemented in `web/execution.js` with the existing dashboard styling. The panel follows Test code and precedes Maintenance.

## Tester flow

1. Generate/review code in Test code, or enter a saved code ID in Run tests.
2. Code must be the latest version, G2-approved and valid, with no unsaved editor changes. Check the G3 box and click Approve and run. This approval is consumed once; every rerun needs fresh approval.
3. Watch queued/running status, then review per-test outcomes, errors, execution time, and evidence links. History identifies the exact code version. Historical results never count as evidence for newer versions.
4. Click Use failure details for revision to load the matching code and populate the existing revision form. Add feedback before requesting a revision. An older run cannot silently revise a newer code version.

Refresh reconnects after interrupted status polling. An uncertain POST outcome is never automatically retried. Unsaved edits, changing the selected code ID, version changes, and backend conflicts invalidate execution consent.

## Backend integration still required

No execution routes or runner implementation were added. On current master, the panel loads real stored code but reports execution unavailable and disables Run. It does not simulate production results.

The proposed additive interface is recorded in `contracts/api.md` and canonical Pydantic models in `app/schemas.py`: RunRequest, RunList, TestRun, RunTestResult, RunArtifact. P4 must implement run create/history/status/artifact routes and enforce G3 server-side; P1 supplies isolated execution and evidence. These interfaces are a handoff for team review, not an assertion that backend integration is complete. The schemas are not attached to routes yet.

The only integration hooks added to the existing code panel are `code:state` (current code, latest version, dirty/busy state) and `code:run-feedback` (explicitly requested failure feedback). No model, inspection, storage, or execution implementation was changed.

## Verification

`RUN_BROWSER_TESTS=1 python -m pytest tests -q`: 217 passed, 15 subtests passed, one existing Starlette/httpx deprecation warning.

Eight browser UI tests use **simulated API responses**, validated against the handoff schemas. They cover unavailable backend, draft/invalid code, fresh run/rerun consent, polling/results/history/evidence, safe rendering of page text, stale approval rejection, uncertain network outcomes, unsaved edits, changing code IDs, failure-feedback integration, and a 390px mobile viewport.

The actual app was separately checked with real stored approved code: missing execution route produces the unavailable message, and Run remains disabled. UI screenshots are under `data/execution-ui/`; filenames containing `simulated` are test fixtures, not real execution evidence.

Run locally with `python -m uvicorn app.app:app --host 127.0.0.1 --port 5123`, then open `http://127.0.0.1:5123/#execution-panel`. The separate Automation Exercise verification script remains available for real browser checks, but is not the G3 backend.
