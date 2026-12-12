# 7. Test implementation and usage visibility (Phase 2, slice B)

How an approved test plan becomes reviewable Playwright code, and how model usage is shown.

```mermaid
flowchart LR
  PLAN["Approved test plan<br/>(gate G1)"] --> SPEC["Spec: steps from the plan<br/>+ assertions chosen by the model"]
  INS["Stored inspection<br/>(unique observed locators)"] --> SPEC
  SPEC --> RENDER["Template renders POM code<br/>+ LOCATORS table"]
  RENDER --> VAL["validate_code<br/>syntax, blocked constructs,<br/>locator report"]
  VAL --> REVIEW{{"G2 Code review<br/>edit / revise / approve"}}
  REVIEW -->|approved version| RUN["Execution<br/>(next stage)"]
```

## The model never writes code

For each approved test case the model only chooses **assertions** as JSON (kind, element ID, text). Steps come from the plan. The assistant checks every element ID against the stored inspection, picks one **unique observed locator** per element, and renders the source from a template. Consequences:

- Locators live in one `LOCATORS` table keyed by element ID, which is what the maintenance slice edits when it applies an approved repair, changing nothing else in the code.
- Model text can only appear as string literals (written with `json.dumps`), so page content or a hostile expected result cannot become code.
- A test case with no checkable assertion is skipped and listed in the warnings. The assistant never emits a test that cannot fail.
- The offline `mock` provider cannot decide assertions; its replies are ignored and reported.

The model is offered every observed element that has a unique locator (capped at 30, the elements the steps use first), because a check usually targets an element the steps never touch, such as a message area. The snapshot is taken **before** the steps run, so anything that appears only as a result of them has no element ID; those outcomes are checked with `text_visible` or `url_contains` using wording from the approved expected result. An expected result written as "an error is shown", with no wording the page will display and no element that could show it, is correctly reported as unassertable rather than guessed at: the fix is a more specific expected result in the plan.

## Validation (`model/code_validation.py`)

The code is parsed, never executed. `validate_code` reports:

| Check | Result |
|---|---|
| Syntax | `syntaxOk`, with the line of the error |
| Blocked constructs | imports other than `playwright`, `re`, `pytest`; `eval`, `exec`, `open`, `getattr` and similar; dunder access; `page.evaluate`, `route`, `set_input_files`, new browsers or contexts; `goto` to anything except `BASE_URL` or a literal URL on an allowed origin |
| Structure | a `LOCATORS` table of plain literals; locators built only inside `find()`; `find()` only with literal IDs present in the table; at least one test |
| Locator report | per element: exists in the inspection, the locator was observed, `matchCount == 1` |

Approval (gate G2) re-runs validation on the exact version and refuses unless `ok` is true. Editing approved code creates a new draft version; the approved version stays as it was.

## Revision

`POST /api/code/{id}/revise` gives the model the tester's feedback, optional failure details and the current tests. It returns changed steps and assertions only, from the same allowed vocabulary and element IDs. The current `LOCATORS` table is kept, so earlier approved repairs survive. A revision that removes or reduces assertions is flagged as weakened; the tester must decide, because a real failure must stay visible.

## Usage and timing (`GET /api/usage`)

Every model call (inspection suggestions, code generation, revision) is one row in the `logs` table with provider, model, input/output tokens (provider counts; estimates are labelled), model-only response time and a cache flag. The endpoint summarises them:

- averages per kind, per page and for the session (since the server started);
- reused (cached) results are listed but never counted in an average;
- browser time (inspection time) is shown next to, never added to, model time.

## Limitations

- Generated code has been checked statically and against stored locators; whether it passes against the live page is decided by the execution stage.
- A model can choose weak assertions. The tester reviews them at G2 and the revision report shows weakening, but the assistant cannot judge whether an assertion is meaningful.
- Hand-edited code cannot be revised automatically (the stored spec no longer matches); edit it directly or generate it again.
- Revision can only use elements already in the code's `LOCATORS` table.

## Trying it and recording evidence

Without the server or the UI:

```powershell
python -m model.codegen_cli --inspection evidence/inspection_output.json --plan contracts/sample-plan.json `
  --out evidence/phase2-mohamed/generated_test.py --save evidence/phase2-mohamed/codegen_usage_log.json
```

`--out` writes the generated code, `--save` appends one record per call (provider, model, tokens, model-only
response time, the validation report, the test case IDs and anything skipped) to a JSON list, the same shape
`model/cli.py` uses for inspection suggestions. `--seed plan-1` additionally stores the inspection and the
plan so the UI can generate from plan ID `plan-1`; it is a development shortcut and only accepts a plan file
that is already approved. A mock reply never reaches a usage record, because the mock provider cannot choose
assertions and generation stops before that.

## Tests

`tests/test_codegen.py`, `tests/test_routes_code.py` and `tests/test_code_sample.py` cover generation,
validation, the gates and usage with a stubbed provider. `e2e/test_phase2_code_ui.py` drives the panel in a
real browser against the fake model server: G1 refusal, generation, the validation report, G2 approval, a
hand edit that cannot be approved, a revision, and the usage panel.

