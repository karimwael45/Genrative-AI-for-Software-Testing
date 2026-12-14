# Execution and review (Slice C)

Start with `python start.py` in the activated environment. Have the reviewed code ID, an approved target origin and a visible desktop ready. Execution uses headed Chromium on the demo desktop and falls back to headless on Linux without DISPLAY. The inspector requires a display.

## Demo steps 4–7

4. **Approve execution.** After G2, open Execution. Check the code ID and version. Tick the one-run approval, choose **Approve and run**, expand the source in the dialog and select **Run once**. Cancel consumes the UI selection without starting a worker. A stale version or unsaved editor changes require a new review.
5. **Inspect results.** Show the test IDs, outcomes, timings and failure details. Open the screenshot for the failed test. The time covers the pytest session with Chromium running, including setup and screenshots. A timeout or worker error may leave no screenshot. Use history to distinguish earlier results from the current version.
6. **Provide feedback.** Describe the mismatch in the feedback box and save it. For example, ask the model to correct the input sequence and keep the expected result. Saving alone makes no model call.
7. **Revise and rerun with Mohamed.** Choose **Use failure details for revision** on the latest failed version. Review the copied failure summary and feedback, then select **Ask for a revision**. This calls `POST /api/code/{id}/revise` with `feedback` and `runResult`. A proposal that removes a check is refused. Review any new draft and approve it at G2. In Execution, verify the new version and choose **Approve and rerun**, then **Run once**. Report the actual outcome.

## Step 8 handoff

After G4, confirm the repaired version number in Execution. Use **Load code and refresh runs** if working across tabs. A repair that fails validation remains a draft. Rerun from the prior result with fresh approval for the newest approved version. Historical evidence stays tied to the original code.

After a network interruption refresh history before submitting again. Never infer success from an absent response. The server records the consent key and code version before it starts the worker. Interrupted runs expire after the configured timeout plus a cleanup allowance.
