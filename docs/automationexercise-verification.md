# Automation Exercise verification

Verified 13 December 2026 against https://automationexercise.com/.
Branch: `fix/automationexercise-validation`, based on fetched `origin/master` at `5b9e6e1`.

## Results

- All four live inspection API calls succeeded: Home (137 elements), Login/Signup (20), Products (128), Contact (20).
- Three real Groq draft calls succeeded without fallback. These were model drafts, not ready-to-run plans: they contained clarification questions, and the contact draft contained no cases.
- Reviewed cases were saved through the plan API. G1 rejected generation from each unapproved draft. Reviewed plans were approved, code was generated, edited to start at Home, validated, and approved through G2.
- Eight live browser checks passed, each in a fresh context starting at Home and clicking navigation to reach the target.
- Project regression suite: 209 passed, 15 subtests passed. The browser regression was rerun after adding link locators and passed. One existing Starlette/httpx deprecation warning remains.

| Live check                                             | Result |
| ------------------------------------------------------ | ------ |
| Invalid login credentials display the expected error   | Passed |
| Signup name/email proceeds to account-information page | Passed |
| Product search returns Blue Top                        | Passed |
| View Product opens Blue Top details                    | Passed |
| Contact fields retain entered name/message             | Passed |
| Empty login email is blocked by native validation      | Passed |
| Empty signup name is blocked by native validation      | Passed |
| Empty contact email is blocked by native validation    | Passed |

## Fixes

1. Added the explicitly requested practice origin to `config/settings.yaml`.
2. Added observed `data-qa`, `data-test`, and `data-cy` attributes as CSS locator candidates. This fixes the two identical Email Address fields on the login/signup page without hardcoding site-specific selectors in the inspector.
3. Added observed `href` CSS candidates for links with repeated labels, such as View Product. Candidates still require measured uniqueness; duplicate URLs are not treated as unique.
4. Corrected submit/button/reset input roles, and number/range input roles.

The API field structure is unchanged. Extra observed attributes remain inside the existing `attributes` dictionary and candidates use the existing `css` strategy.

## Remaining work and ownership

The fetched master has no integrated execution route or G3 run service. These checks use a separate verification script; they do not demonstrate a complete application execution workflow.

| Work                                                             | Owner based on existing component assignments |
| ---------------------------------------------------------------- | --------------------------------------------- |
| Isolated browser test execution and execution evidence           | P1 / Hana                                     |
| Execution endpoint, backend G3 enforcement, run persistence      | P4 / Mostafa                                  |
| Wire execution approval and results UI to backend                | P2 / Karim                                    |
| Generated-code behavior, including configurable Home entry point | P3 / Mohamed, coordinated with test-plan UI   |

Ownership is based on the repository component table and branch authors, not a new assignment or a claim about teammates' unpushed work.

The generator currently starts at the inspected URL. To follow the instructor's Home-first instruction, the reviewed code sets `BASE_URL` to Home and each case clicks the observed navigation link before interacting with fields. The plan model did not consistently make cases independent; review remains necessary.

This is a focused smoke suite, not full-site certification. Full account creation/deletion, successful authentication, actual contact submission, file uploads, cart/checkout, and every product/category flow were not tested. No accounts were created and no contact messages were sent. No G4 maintenance claims are made from this run.

## Reproduce and inspect evidence

From this checkout with project dependencies and headed Chromium installed:

```powershell
python -m scripts.verify_automationexercise
$env:RUN_BROWSER_TESTS = '1'
python -m pytest tests -q
```

The live script requires the configured real provider for meaningful model evidence and uses the existing API approval endpoints for its reviewed test artifacts. It calls the external site and writes new inspection/plan/code records into this checkout's database.

Evidence is local and git-ignored under `data/automationexercise-check/`: `summary.json`, four snapshots, original model drafts, reviewed plans/code, generated Python modules, and eight screenshots. Keeping original drafts separate from reviewed cases makes the human corrections explicit.

Changes are local to the attached worktree; they have not been committed, pushed, or merged. The original checkout was restored to its initial clean state.
