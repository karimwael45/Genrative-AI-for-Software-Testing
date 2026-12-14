"""Slice B API: code generation (G1 on the plan, G2 on the code), edit, revise and usage."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
except ImportError:  # httpx not installed
    TestClient = None

from app import storage
from app.usage import summarize
from model import codegen
from model.providers import ProviderError, ProviderResult

INSPECTION = {
    "sourceUrl": "http://localhost:8000/login", "inspectionTimeMs": 812.5,
    "elements": [
        {"id": "el-1", "role": "textbox", "label": "Email", "attributes": {},
         "candidateLocators": [{"strategy": "label", "value": "Email", "matchCount": 1, "unique": True}]},
        {"id": "el-2", "role": "button", "label": "Sign in", "attributes": {},
         "candidateLocators": [{"strategy": "role", "value": "button", "name": "Sign in",
                                "matchCount": 1, "unique": True}]},
    ],
}
PLAN = {"inspectionId": None, "status": "approved", "testCases": [{
    "id": "TC-1", "title": "Invalid email", "expectedResult": "An error is shown",
    "steps": [{"action": "fill", "elementId": "el-1", "value": "bad"}, {"action": "click", "elementId": "el-2"}]}]}
GOOD = {"assertions": {"TC-1": [{"kind": "text_visible", "text": "error"}, {"kind": "visible", "elementId": "el-2"}]}}


def result(payload, ms=300.0):
    return ProviderResult(json.dumps(payload), "groq", "test-model", 100, 30, False, ms)


@unittest.skipIf(TestClient is None, "fastapi test client needs httpx")
class CodeApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patches = [mock.patch.object(storage, "DATA_DIR", Path(self.tmp.name)),
                   mock.patch.object(codegen, "load_config", return_value={"max_field_chars": 200}),
                   mock.patch("app.routes_code.generate_code", wraps=codegen.generate_code)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.inspection_id = storage.save_inspection(INSPECTION)["inspectionId"]
        storage.save_version("testcases", "plan-1", {**PLAN, "inspectionId": self.inspection_id})
        from app.app import app
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp.cleanup()

    def model(self, payload=GOOD, ms=300.0):
        return mock.patch.object(codegen, "complete", return_value=result(payload, ms))

    def create(self, plan_id="plan-1", payload=GOOD):
        with self.model(payload):
            return self.client.post("/api/code", json={"planId": plan_id})

    # ---- gate G1 and creation
    def test_unknown_plan_is_404(self):
        self.assertEqual(self.create("missing").status_code, 404)

    def test_unapproved_plan_cannot_generate_code(self):
        storage.save_version("testcases", "plan-draft", {**PLAN, "status": "draft", "inspectionId": self.inspection_id})
        with mock.patch.object(codegen, "complete", side_effect=AssertionError("no model call before G1")):
            response = self.client.post("/api/code", json={"planId": "plan-draft"})
        self.assertEqual(response.status_code, 409)
        self.assertIn("gate G1", response.json()["error"])

    def test_invalid_plan_id_is_422(self):
        self.assertEqual(self.client.post("/api/code", json={"planId": "../x"}).status_code, 422)

    def test_generate_stores_a_validated_draft_and_logs_usage(self):
        response = self.create()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["codeId"], body["version"], body["status"]), ("code-plan-1", 1, "draft"))
        self.assertTrue(body["validation"]["ok"], body["validation"])
        self.assertEqual(body["locatorsUsed"], ["el-1", "el-2"])
        self.assertEqual(self.client.get("/api/code/code-plan-1").json()["source"], body["source"])
        logs = self.client.get("/api/logs", params={"inspectionId": self.inspection_id}).json()
        self.assertEqual(logs["calls"][0]["kind"], "codegen")
        self.assertEqual(logs["calls"][0]["inputTokens"], 100)
        self.assertEqual(body["logId"], logs["calls"][0]["logId"])

    def test_generating_again_adds_a_version(self):
        self.create()
        self.assertEqual(self.create().json()["version"], 2)
        self.assertEqual(self.client.get("/api/code/code-plan-1", params={"version": 1}).json()["version"], 1)
        self.assertEqual(self.client.get("/api/code/code-plan-1", params={"version": 9}).status_code, 404)

    def test_nothing_checkable_is_422_with_warnings(self):
        response = self.create(payload={"assertions": {}, "unassertable": {"TC-1": "too vague"}})
        self.assertEqual(response.status_code, 422)
        self.assertTrue(any("too vague" in w for w in response.json()["warnings"]))

    def test_provider_failure_is_503(self):
        with mock.patch.object(codegen, "complete", side_effect=ProviderError("rate limited")):
            self.assertEqual(self.client.post("/api/code", json={"planId": "plan-1"}).status_code, 503)

    # ---- gate G2
    def test_approve_requires_valid_code_and_records_approval(self):
        self.create()
        response = self.client.post("/api/code/code-plan-1/approve")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "approved")
        self.assertTrue(response.json()["approvedAt"])
        self.assertEqual(self.client.get("/api/code/code-plan-1").json()["status"], "approved")

    def test_code_that_fails_validation_cannot_be_approved(self):
        source = self.create().json()["source"]
        edited = self.client.put("/api/code/code-plan-1", json={"source": "import os\n" + source})
        self.assertEqual(edited.status_code, 200)
        self.assertTrue(edited.json()["validation"]["blockedConstructs"])
        response = self.client.post("/api/code/code-plan-1/approve")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.get("/api/code/code-plan-1").json()["status"], "draft")

    def test_editing_approved_code_creates_a_new_draft_version(self):
        source = self.create().json()["source"]
        self.client.post("/api/code/code-plan-1/approve")
        edited = self.client.put("/api/code/code-plan-1", json={"source": source + "\n# reviewed\n", "note": "tidy"})
        self.assertEqual((edited.json()["version"], edited.json()["status"], edited.json()["spec"]), (2, "draft", None))
        self.assertEqual(self.client.get("/api/code/code-plan-1", params={"version": 1}).json()["status"], "approved")
        self.assertEqual(self.client.post("/api/code/code-plan-1/approve").json()["version"], 2)

    def test_unknown_code_is_404_everywhere(self):
        for call in (lambda: self.client.get("/api/code/nope"),
                     lambda: self.client.put("/api/code/nope", json={"source": "x"}),
                     lambda: self.client.post("/api/code/nope/approve"),
                     lambda: self.client.post("/api/code/nope/revise", json={"feedback": "x"})):
            self.assertEqual(call().status_code, 404)

    # ---- revise
    def test_revise_saves_a_new_draft_and_reports_assertion_changes(self):
        self.create()
        self.client.post("/api/code/code-plan-1/approve")
        richer = {"tests": {"TC-1": {"assertions": GOOD["assertions"]["TC-1"] + [{"kind": "enabled", "elementId": "el-2"}]}}}
        with self.model(richer):
            response = self.client.post("/api/code/code-plan-1/revise", json={"feedback": "also check it is enabled"})
        body = response.json()
        self.assertEqual((response.status_code, body["saved"], body["version"], body["status"]), (200, True, 2, "draft"))
        self.assertEqual(body["assertionChanges"][0]["added"], ["enabled el-2"])
        self.assertEqual(self.client.get("/api/code/code-plan-1", params={"version": 1}).json()["status"], "approved")

    def test_run_revision_cannot_drop_a_failed_check(self):
        self.create()
        weaker = {"tests": {"TC-1": {"assertions": [{"kind": "visible", "elementId": "el-2"}]}}}
        with self.model(weaker):
            response = self.client.post("/api/code/code-plan-1/revise",
                                        json={"feedback": "fix steps", "runResult": "Expected error text"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.get("/api/code/code-plan-1").json()["version"], 1)

    def test_revise_that_weakens_a_test_is_flagged(self):
        self.create()
        weaker = {"tests": {"TC-1": {"assertions": [{"kind": "visible", "elementId": "el-2"}]}}}
        with self.model(weaker):
            body = self.client.post("/api/code/code-plan-1/revise", json={"feedback": "make it pass"}).json()
        self.assertTrue(body["assertionChanges"][0]["weakened"])
        self.assertTrue(any("weaken" in w for w in body["warnings"]))

    def test_revise_with_no_effect_saves_nothing(self):
        self.create()
        with self.model({"tests": {}}):
            body = self.client.post("/api/code/code-plan-1/revise", json={"feedback": "no change"}).json()
        self.assertFalse(body["saved"])
        self.assertEqual(len(storage.list_versions("code", "code-plan-1")), 1)

    def test_hand_edited_code_cannot_be_revised(self):
        source = self.create().json()["source"]
        self.client.put("/api/code/code-plan-1", json={"source": source})
        with self.model({"tests": {}}):
            self.assertEqual(self.client.post("/api/code/code-plan-1/revise", json={"feedback": "x"}).status_code, 409)

    # ---- usage
    def test_usage_lists_calls_and_averages_fresh_calls_by_kind_and_page(self):
        self.create()
        with self.model({"tests": {}}, 500.0):
            self.client.post("/api/code/code-plan-1/revise", json={"feedback": "again"})
        storage.save_log({"inspectionId": self.inspection_id, "sourceUrl": INSPECTION["sourceUrl"],
                          "responseTimeMs": 9999, "cached": True, "inputTokens": 5, "outputTokens": 5})
        body = self.client.get("/api/usage", params={"inspectionId": self.inspection_id}).json()
        self.assertEqual((body["calls"][0]["kind"], body["fresh"], body["cachedCalls"]), ("codegen", 2, 1))
        self.assertEqual(body["averageResponseTimeMs"], 400.0)
        self.assertEqual(body["byKind"]["codegen"]["averageResponseTimeMs"], 300.0)
        self.assertEqual(body["byKind"]["revise"]["averageResponseTimeMs"], 500.0)
        self.assertEqual(body["byPage"][0]["sourceUrl"], INSPECTION["sourceUrl"])
        self.assertEqual((body["inputTokens"], body["outputTokens"]), (200, 60))
        self.assertEqual(body["session"]["calls"], 3)
        self.assertEqual(body["browserTimeMs"], {"inspection": 812.5})

    def test_usage_for_an_unknown_inspection_is_404(self):
        self.assertEqual(self.client.get("/api/usage", params={"inspectionId": "nope"}).status_code, 404)

    def test_usage_with_no_calls_has_no_average(self):
        body = self.client.get("/api/usage").json()
        self.assertEqual((body["fresh"], body["averageResponseTimeMs"]), (0, None))


class SummaryTests(unittest.TestCase):
    def test_cached_calls_are_excluded_from_averages_and_old_logs_default_to_inspect_assist(self):
        entries = [{"responseTimeMs": 100, "loggedAt": "2026-01-01T00:00:00+00:00"},
                   {"responseTimeMs": 300, "kind": "codegen", "loggedAt": "2026-01-02T00:00:00+00:00",
                    "tokenCountsEstimated": True, "fallbackUsed": True, "inputTokens": 7},
                   {"responseTimeMs": 9000, "cached": True, "loggedAt": "2026-01-02T00:00:00+00:00"}]
        out = summarize(entries, "2026-01-02T00:00:00+00:00")
        self.assertEqual(out["averageResponseTimeMs"], 200.0)
        self.assertEqual(sorted(out["byKind"]), ["codegen", "inspect_assist"])
        self.assertEqual((out["estimatedTokenCalls"], out["fallbackCalls"], out["inputTokens"]), (1, 1, 7))
        self.assertEqual(out["session"]["calls"], 2)


class VersionStatusTests(unittest.TestCase):
    def test_status_can_be_updated_but_source_is_immutable(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(storage, "DATA_DIR", Path(tmp)):
            storage.save_version("code", "c1", {"source": "a", "status": "draft"})
            updated = storage.update_version_payload("code", "c1", 1, {"status": "approved"})
            self.assertEqual(updated["payload"], {"source": "a", "status": "approved"})
            with self.assertRaises(ValueError):
                storage.update_version_payload("code", "c1", 1, {"source": "b"})
            with self.assertRaises(FileNotFoundError):
                storage.update_version_payload("code", "c1", 2, {"status": "x"})


if __name__ == "__main__":
    unittest.main()
