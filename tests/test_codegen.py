"""Slice B: code generation from an approved plan, validation (G2) and revision."""
import json
import unittest
from unittest import mock

from app import storage as storage_module
from app.maintenance import apply_locator_repair
from app.schemas import Locator
from model import codegen
from model.code_validation import locator_table, validate_code
from model.providers import ProviderResult

ORIGINS = ["http://localhost:8000"]
CFG = {"max_field_chars": 200}

INSPECTION = {
    "inspectionId": "11111111-1111-1111-1111-111111111111",
    "sourceUrl": "http://localhost:8000/login",
    "elements": [
        {"id": "el-1", "role": "textbox", "label": "Email", "attributes": {"type": "email"},
         "candidateLocators": [{"strategy": "label", "value": "Email", "matchCount": 1, "unique": True},
                               {"strategy": "css", "value": "input", "matchCount": 3, "unique": False}]},
        {"id": "el-2", "role": "button", "label": "Sign in", "attributes": {},
         "candidateLocators": [{"strategy": "role", "value": "button", "name": "Sign in",
                                "matchCount": 1, "unique": True}]},
        {"id": "el-3", "role": "link", "label": "Help", "attributes": {},
         "candidateLocators": [{"strategy": "css", "value": "a", "matchCount": 4, "unique": False}]},
    ],
}


def plan(cases=None):
    return {"planId": "plan-1", "inspectionId": INSPECTION["inspectionId"], "status": "approved",
            "testCases": cases if cases is not None else [{
                "id": "TC-1", "title": "Invalid email is rejected",
                "steps": [{"action": "fill", "elementId": "el-1", "value": "not-an-email"},
                          {"action": "click", "elementId": "el-2"}],
                "expectedResult": "An error message about the email is shown"}]}


def reply(payload, provider="groq"):
    return ProviderResult(text=json.dumps(payload), provider=provider, model="test-model", input_tokens=120,
                          output_tokens=40, tokens_estimated=False, response_time_ms=250.0)


GOOD = {"assertions": {"TC-1": [{"kind": "text_visible", "text": "valid email"},
                                {"kind": "visible", "elementId": "el-2"}]}}


def generate(plan_dict=None, model_reply=GOOD, provider="groq"):
    with mock.patch.object(codegen, "complete", return_value=reply(model_reply, provider)):
        return codegen.generate_code(plan_dict or plan(), INSPECTION, CFG)


class GenerateTests(unittest.TestCase):
    def test_generated_code_is_valid_and_follows_the_locator_table_format(self):
        out = generate()
        report = validate_code(out["source"], INSPECTION, ORIGINS)
        self.assertTrue(report["ok"], report)
        self.assertEqual(sorted(locator_table(out["source"])), ["el-1", "el-2"])
        self.assertEqual(out["locatorsUsed"], ["el-1", "el-2"])
        self.assertEqual(locator_table(out["source"])["el-1"], {"strategy": "label", "value": "Email"})
        self.assertIn('BASE_URL = "http://localhost:8000/login"', out["source"])
        compile(out["source"], "generated", "exec")

    def test_usage_comes_from_the_provider(self):
        usage = generate()["usage"]
        self.assertEqual((usage["inputTokens"], usage["outputTokens"], usage["responseTimeMs"]), (120, 40, 250.0))
        self.assertFalse(usage["cached"])
        self.assertEqual(usage["kind"], "codegen")

    def test_a_maintenance_repair_changes_only_the_locator_entry(self):
        source = generate()["source"]
        repaired = apply_locator_repair(source, "el-1", Locator(strategy="label", value="Email"),
                                        Locator(strategy="css", value="#user-email"))
        old, new = source.splitlines(), repaired.splitlines()
        self.assertEqual(len(old), len(new))
        self.assertEqual([i for i, (a, b) in enumerate(zip(old, new)) if a != b], [old.index(
            next(l for l in old if l.strip().startswith('"el-1"')))])

    def test_elements_the_steps_never_touch_are_offered_for_assertions(self):
        """A check usually targets another element (a message area), so all usable ones are offered."""
        captured = {}

        def record(system, user, cfg):
            captured["user"] = user
            return reply({"assertions": {"TC-1": [{"kind": "visible", "elementId": "el-2"}]}})

        with mock.patch.object(codegen, "complete", record):
            codegen.generate_code(plan(), INSPECTION, CFG)
        first = captured["user"].splitlines()[0]
        self.assertIn("el-1", first)
        self.assertIn("el-2", first)
        self.assertNotIn("el-3", first)  # no unique observed locator, so not offered
        self.assertIn('"elementIdsUsedByTheSteps": ["el-1", "el-2"]', captured["user"])

    def test_an_assertion_on_an_element_outside_the_steps_is_kept(self):
        inspection = {**INSPECTION, "elements": INSPECTION["elements"] + [
            {"id": "el-4", "role": "status", "label": "Message", "attributes": {},
             "candidateLocators": [{"strategy": "testid", "value": "msg", "matchCount": 1, "unique": True}]}]}
        with mock.patch.object(codegen, "complete", return_value=reply(
                {"assertions": {"TC-1": [{"kind": "text_contains", "elementId": "el-4", "text": "invalid"}]}})):
            out = codegen.generate_code(plan(), inspection, CFG)
        self.assertIn("el-4", out["locatorsUsed"])
        self.assertIn("to_contain_text", out["source"])
        self.assertTrue(validate_code(out["source"], inspection, ORIGINS)["ok"])

    def test_the_number_of_offered_elements_is_capped(self):
        many = [{"id": f"el-{n}", "role": "button", "label": f"B{n}", "attributes": {},
                 "candidateLocators": [{"strategy": "testid", "value": f"b{n}", "matchCount": 1, "unique": True}]}
                for n in range(100, 200)]
        offered, steps = codegen.offered_elements(
            [{"steps": [{"action": "click", "elementId": "el-1"}]}],
            {e["id"]: e for e in INSPECTION["elements"] + many})
        self.assertEqual(len(offered), codegen.MAX_PROMPT_ELEMENTS)
        self.assertEqual(offered[0], "el-1")
        self.assertEqual(steps, ["el-1"])

    def test_unknown_element_in_a_model_assertion_is_dropped_and_flagged(self):
        out = generate(model_reply={"assertions": {"TC-1": [
            {"kind": "visible", "elementId": "el-999"}, {"kind": "visible", "elementId": "el-2"}]}})
        self.assertNotIn("el-999", out["source"])
        self.assertTrue(any("el-999" in w for w in out["warnings"]))

    def test_case_without_unique_locator_is_skipped_with_a_reason(self):
        cases = plan()["testCases"] + [{"id": "TC-2", "title": "Help link",
                                        "steps": [{"action": "click", "elementId": "el-3"}],
                                        "expectedResult": "Help opens"}]
        out = generate(plan(cases), {"assertions": {"TC-1": GOOD["assertions"]["TC-1"],
                                                     "TC-2": [{"kind": "visible", "elementId": "el-3"}]}})
        self.assertEqual([s["id"] for s in out["spec"]["skipped"]], ["TC-2"])
        self.assertTrue(any("TC-2" in w and "unique" in w for w in out["warnings"]))
        self.assertNotIn("el-3", out["source"])

    def test_case_needing_clarification_is_not_generated(self):
        cases = plan()["testCases"]
        cases[0]["needsClarification"] = True
        with self.assertRaises(codegen.CodegenError) as ctx:
            generate(plan(cases))
        self.assertTrue(any("clarification" in w for w in ctx.exception.warnings))

    def test_case_the_model_cannot_assert_is_skipped_not_emitted_without_a_check(self):
        with self.assertRaises(codegen.CodegenError) as ctx:
            generate(model_reply={"assertions": {}, "unassertable": {"TC-1": "expected result is too vague"}})
        self.assertTrue(any("too vague" in w for w in ctx.exception.warnings))

    def test_mock_provider_cannot_decide_assertions(self):
        with self.assertRaises(codegen.CodegenError) as ctx:
            generate(model_reply=GOOD, provider="mock")
        self.assertTrue(any("mock" in w.lower() for w in ctx.exception.warnings))

    def test_invalid_model_json_yields_no_tests(self):
        with mock.patch.object(codegen, "complete", return_value=ProviderResult(
                "not json", "groq", "m", 1, 1, False, 5.0)):
            with self.assertRaises(codegen.CodegenError):
                codegen.generate_code(plan(), INSPECTION, CFG)

    def test_assertions_given_in_the_plan_need_no_model_call(self):
        cases = plan()["testCases"]
        cases[0]["assertions"] = [{"kind": "visible", "elementId": "el-2"}]
        with mock.patch.object(codegen, "complete", side_effect=AssertionError("model must not be called")):
            out = codegen.generate_code(plan(cases), INSPECTION, CFG)
        self.assertIsNone(out["usage"])
        self.assertTrue(validate_code(out["source"], INSPECTION, ORIGINS)["ok"])

    def test_navigate_outside_the_inspected_site_is_skipped(self):
        cases = [{"id": "TC-1", "title": "x", "expectedResult": "y",
                  "steps": [{"action": "navigate", "value": "https://evil.example/steal"}]}]
        with self.assertRaises(codegen.CodegenError) as ctx:
            generate(plan(cases))
        self.assertTrue(any("outside the inspected site" in w for w in ctx.exception.warnings))

    def test_navigate_is_resolved_against_the_inspected_site(self):
        cases = plan()["testCases"]
        cases[0]["steps"] = [{"action": "navigate", "value": "/help"}] + cases[0]["steps"]
        out = generate(plan(cases))
        self.assertIn('app.page.goto("http://localhost:8000/help")', out["source"])
        self.assertTrue(validate_code(out["source"], INSPECTION, ORIGINS)["ok"])

    def test_hostile_text_stays_a_string_literal(self):
        evil = '"""\nimport os\nos.system("x")\n#'
        cases = plan()["testCases"]
        cases[0]["steps"][0]["value"] = evil
        cases[0]["title"] = evil
        out = generate(plan(cases), {"assertions": {"TC-1": [{"kind": "text_visible", "text": evil},
                                                              {"kind": "visible", "elementId": "el-2"}]}})
        report = validate_code(out["source"], INSPECTION, ORIGINS)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["blockedConstructs"], [])

    def test_empty_plan_raises(self):
        with self.assertRaises(codegen.CodegenError):
            generate(plan([]))


class ConfigResolutionTests(unittest.TestCase):
    def test_the_config_is_read_at_call_time(self):
        """serve_app (and any harness) replaces model.model.load_model_config after import."""
        import model.model as model_module
        with mock.patch.object(model_module, "load_model_config", return_value={"max_field_chars": 7}):
            self.assertEqual(codegen.load_config(), {"max_field_chars": 7})


class ValidateTests(unittest.TestCase):
    BASE = ('from playwright.sync_api import expect\n\nBASE_URL = "http://localhost:8000/login"\n\n'
            'LOCATORS = {\n    "el-1": {"strategy": "label", "value": "Email"},\n}\n\n\n'
            'def find(page, element_id):\n    loc = LOCATORS[element_id]\n    return page.get_by_label(loc["value"])\n\n\n'
            'def test_a(page):\n    page.goto(BASE_URL)\n    expect(find(page, "el-1")).to_be_visible()\n')

    def check(self, source, inspection=INSPECTION):
        return validate_code(source, inspection, ORIGINS)

    def test_valid_code_passes(self):
        self.assertTrue(self.check(self.BASE)["ok"])

    def test_syntax_error_is_reported_with_the_line(self):
        report = self.check("def test_a(:\n    pass\n")
        self.assertFalse(report["syntaxOk"])
        self.assertIn("line 1", report["syntaxError"])
        self.assertFalse(report["ok"])

    def test_dangerous_constructs_are_blocked(self):
        for snippet in ("import os", "import subprocess", "from socket import socket", "from . import x",
                        "eval('1')", "exec('1')", "open('/etc/passwd')", "__import__('os')",
                        "x = ().__class__", "getattr(page, 'evaluate')"):
            with self.subTest(snippet=snippet):
                source = self.BASE.replace("    page.goto(BASE_URL)", "    page.goto(BASE_URL)\n    " + snippet, 1) \
                    if not snippet.startswith(("import", "from")) else snippet + "\n" + self.BASE
                report = self.check(source)
                self.assertTrue(report["blockedConstructs"], snippet)
                self.assertFalse(report["ok"])

    def test_in_page_script_and_file_access_are_blocked(self):
        for call in ("page.evaluate('1')", "page.route('**', None)", "page.set_input_files('a', 'b')",
                     "page.add_init_script('x')"):
            source = self.BASE.replace("    page.goto(BASE_URL)", "    page.goto(BASE_URL)\n    " + call, 1)
            self.assertTrue(self.check(source)["blockedConstructs"], call)

    def test_raw_locators_outside_find_are_blocked_but_get_by_text_is_allowed(self):
        raw = self.BASE.replace("    page.goto(BASE_URL)", "    page.goto(BASE_URL)\n    page.locator('#x').click()", 1)
        self.assertTrue(any(".locator outside find()" in b for b in self.check(raw)["blockedConstructs"]))
        text = self.BASE.replace("    page.goto(BASE_URL)", "    page.goto(BASE_URL)\n    page.get_by_text('Hi')", 1)
        self.assertTrue(self.check(text)["ok"])

    def test_navigation_outside_the_allowlist_is_blocked(self):
        goto = self.BASE.replace("page.goto(BASE_URL)", 'page.goto("https://example.com/")')
        self.assertTrue(any("goto target" in b for b in self.check(goto)["blockedConstructs"]))
        base = self.BASE.replace("http://localhost:8000/login", "https://example.com/")
        self.assertTrue(any("BASE_URL" in b for b in self.check(base)["blockedConstructs"]))

    def test_typing_a_foreign_url_into_a_field_is_not_navigation(self):
        source = self.BASE.replace("    page.goto(BASE_URL)",
                                   '    page.goto(BASE_URL)\n    find(page, "el-1").fill("https://example.com")', 1)
        self.assertTrue(self.check(source)["ok"])

    def test_locator_checks_against_the_inspection(self):
        cases = {
            '{"strategy": "label", "value": "Nope"}': "not_observed",
            '{"strategy": "css", "value": "input"}': "not_unique",
        }
        for entry, status in cases.items():
            report = self.check(self.BASE.replace('{"strategy": "label", "value": "Email"}', entry))
            self.assertEqual(report["locatorReport"][0]["status"], status)
            self.assertFalse(report["ok"])
        unknown = self.BASE.replace('"el-1": {', '"el-9": {').replace('find(page, "el-1")', 'find(page, "el-9")')
        self.assertEqual(self.check(unknown)["locatorReport"][0]["status"], "unknown_element")

    def test_missing_or_non_literal_table_is_a_problem(self):
        self.assertTrue(self.check("def test_a(page):\n    pass\n")["problems"])
        dynamic = self.BASE.replace('{"strategy": "label", "value": "Email"}', '{"strategy": "label", "value": VALUE}')
        self.assertTrue(any("plain string literals" in p for p in self.check(dynamic)["problems"]))

    def test_find_must_use_a_literal_id_present_in_the_table(self):
        dynamic = self.BASE.replace('find(page, "el-1")', "find(page, name)")
        self.assertTrue(any("literal element ID" in p for p in self.check(dynamic)["problems"]))
        missing = self.BASE.replace('find(page, "el-1")', 'find(page, "el-2")')
        self.assertTrue(any("not in LOCATORS" in p for p in self.check(missing)["problems"]))

    def test_no_test_function_is_a_problem(self):
        self.assertTrue(any("no test function" in p for p in self.check(self.BASE.replace("def test_a", "def helper"))["problems"]))


class ReviseTests(unittest.TestCase):
    def setUp(self):
        out = generate()
        self.code = {"codeId": "code-1", "planId": "plan-1", "source": out["source"], "spec": out["spec"]}

    def revise(self, payload, code=None, provider="groq"):
        with mock.patch.object(codegen, "complete", return_value=reply(payload, provider)):
            return codegen.revise_code(code or self.code, "The page also shows a banner", "AssertionError", INSPECTION, CFG)

    def test_added_assertion_is_applied_and_reported(self):
        out = self.revise({"tests": {"TC-1": {"assertions": GOOD["assertions"]["TC-1"]
                                              + [{"kind": "enabled", "elementId": "el-2"}]}},
                           "notes": ["added an enabled check"]})
        self.assertIn("to_be_enabled", out["source"])
        self.assertEqual(out["assertionChanges"][0]["added"], ["enabled el-2"])
        self.assertFalse(out["assertionChanges"][0]["weakened"])
        self.assertTrue(validate_code(out["source"], INSPECTION, ORIGINS)["ok"])
        self.assertEqual(out["usage"]["kind"], "revise")

    def test_removing_an_assertion_is_flagged_as_weakening(self):
        out = self.revise({"tests": {"TC-1": {"assertions": [{"kind": "visible", "elementId": "el-2"}]}}})
        self.assertTrue(out["assertionChanges"][0]["weakened"])
        self.assertTrue(any("weaken" in w for w in out["warnings"]))

    def test_unknown_test_and_unknown_elements_are_ignored(self):
        out = self.revise({"tests": {"TC-9": {"assertions": []},
                                     "TC-1": {"assertions": [{"kind": "visible", "elementId": "el-3"}]}}})
        self.assertEqual(out["assertionChanges"], [])
        self.assertTrue(any("TC-9" in w for w in out["warnings"]))
        self.assertTrue(any("TC-1: revision not applied" in w for w in out["warnings"]))

    def test_current_locators_are_kept_after_a_repair(self):
        repaired = apply_locator_repair(self.code["source"], "el-1", Locator(strategy="label", value="Email"),
                                        Locator(strategy="css", value="#user-email"))
        code = {**self.code, "source": repaired}
        out = self.revise({"tests": {"TC-1": {"assertions": GOOD["assertions"]["TC-1"]
                                              + [{"kind": "enabled", "elementId": "el-2"}]}}}, code)
        self.assertEqual(locator_table(out["source"])["el-1"], {"strategy": "css", "value": "#user-email"})

    def test_hand_edited_code_cannot_be_revised(self):
        with self.assertRaises(codegen.CodegenError):
            self.revise({"tests": {}}, {**self.code, "spec": None})

    def test_mock_provider_gives_no_revision(self):
        with self.assertRaises(codegen.CodegenError):
            self.revise({"tests": {}}, provider="mock")


class CliTests(unittest.TestCase):
    """model.codegen_cli on the evidence inspection and the sample plan."""
    ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
    REPLY = {"assertions": {"TC-1": [{"kind": "text_visible", "text": "error"},
                                     {"kind": "visible", "elementId": "el-2"}]}}

    def run_cli(self, *extra):
        import contextlib
        import io
        from model import codegen_cli
        argv = ["codegen_cli", "--inspection", str(self.ROOT / "evidence/inspection_output.json"),
                "--plan", str(self.ROOT / "contracts/sample-plan.json"), *extra]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", argv), \
                mock.patch.object(codegen, "complete", return_value=reply(self.REPLY)), \
                mock.patch.object(codegen, "load_config", return_value=CFG), \
                mock.patch.object(codegen_cli, "load_model_config", return_value=CFG), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = codegen_cli.main()
        return code, out.getvalue(), err.getvalue()

    def test_prints_valid_code_and_usage(self):
        code, out, err = self.run_cli()
        self.assertEqual(code, 0, err)
        self.assertIn("LOCATORS = {", out)
        self.assertIn("validation: OK", err)
        self.assertIn("tokens in/out 120/40", err)

    def test_save_appends_a_usage_record_for_the_evidence_log(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            # a folder that does not exist yet, as in the documented evidence command
            log = Path(tmp) / "phase2-mohamed" / "codegen_usage_log.json"
            code, _, err = self.run_cli("--save", str(log),
                                        "--out", str(Path(tmp) / "phase2-mohamed" / "generated_test.py"))
            self.assertEqual(code, 0, err)
            records = json.loads(log.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual((record["call"], record["provider"], record["testCaseIds"]),
                             ("codegen", "groq", ["TC-1"]))
            self.assertEqual((record["inputTokens"], record["outputTokens"]), (120, 40))
            self.assertTrue(record["validation"]["ok"])
            self.assertTrue(record["setup"]["host"])
            self.assertTrue(Path(record["codeFile"]).exists())
            self.run_cli("--save", str(log))
            self.assertEqual(len(json.loads(log.read_text(encoding="utf-8"))), 2)

    def test_save_refuses_when_no_model_call_was_made(self):
        import tempfile
        from pathlib import Path
        plan = json.loads((self.ROOT / "contracts/sample-plan.json").read_text(encoding="utf-8-sig"))
        plan["testCases"][0]["assertions"] = [{"kind": "text_visible", "text": "allowlist"}]
        with tempfile.TemporaryDirectory() as tmp:
            plan_file = Path(tmp) / "plan.json"
            plan_file.write_text(json.dumps(plan), encoding="utf-8")
            log = Path(tmp) / "log.json"
            code, _, err = self.run_cli("--plan", str(plan_file), "--save", str(log))
            self.assertEqual(code, 1)
            self.assertIn("no model call", err)
            self.assertFalse(log.exists())

    def test_seed_stores_the_plan_for_the_ui(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(storage_module, "DATA_DIR", Path(tmp)):
            code, _, err = self.run_cli("--seed", "plan-dev")
            self.assertEqual(code, 0, err)
            stored = storage_module.get_version("testcases", "plan-dev", 1)["payload"]
            self.assertEqual(stored["status"], "approved")
            self.assertTrue(storage_module.load_inspection(stored["inspectionId"]))


if __name__ == "__main__":
    unittest.main()
