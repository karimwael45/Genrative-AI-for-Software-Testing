"""Maintenance routes: rescan, diff, repairs and gate G4, with a mocked runner."""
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
from app.maintenance import RepairApplyError, apply_locator_repair
from app.schemas import Locator

ROOT = Path(__file__).resolve().parents[1]
URL = "http://localhost:8000/login"
CODE = json.loads((ROOT / "contracts" / "sample-code.json").read_text())


def element(element_id, role, label, attributes, locator):
    return {"id": element_id, "role": role, "label": label, "attributes": attributes,
            "candidateLocators": [{**locator, "matchCount": 1}]}


EMAIL = ("el-1", "textbox", "Email")
OLD = {"sourceUrl": URL, "elements": [
    element(*EMAIL, {"id": "email"}, {"strategy": "css", "value": "#email"}),
    element("el-2", "button", "Sign in", {"type": "submit"},
            {"strategy": "role", "value": "button", "name": "Sign in"}),
]}
RENAMED = {"sourceUrl": URL, "elements": [
    element(*EMAIL, {"id": "user-email"}, {"strategy": "css", "value": "#user-email"}),
    OLD["elements"][1],
]}
AMBIGUOUS = {"sourceUrl": URL, "elements": [
    OLD["elements"][0],
    element("el-5", "button", "Log in", {"type": "submit"},
            {"strategy": "role", "value": "button", "name": "Log in"}),
    element("el-6", "button", "Sign on", {"type": "submit"},
            {"strategy": "role", "value": "button", "name": "Sign on"}),
]}
REMOVED = {"sourceUrl": URL, "elements": [OLD["elements"][0]]}


@unittest.skipIf(TestClient is None, "fastapi test client needs httpx")
class MaintenanceRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(storage, "DATA_DIR", Path(self.tmp.name))
        self.patch.start()
        from app.app import app
        self.client = TestClient(app)
        self.old = storage.save_inspection(OLD)
        storage.save_version("code", "code-sample", dict(CODE))

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def rescan(self, page, code=True, code_id="code-sample"):
        body = {"inspectionId": self.old["inspectionId"], **({"codeId": code_id} if code else {})}
        with mock.patch("app.routes_maintenance.run_inspection", return_value=json.loads(json.dumps(page))):
            return self.client.post("/api/rescan", json=body)

    def code_versions(self):
        return storage.list_versions("code", "code-sample")

    def repair_for(self, response, element_id):
        return next(r for r in response.json()["repairs"] if r["oldElementId"] == element_id)

    def test_rescan_keeps_old_snapshot_and_proposes_repair(self):
        r = self.rescan(RENAMED)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(storage.load_inspection(self.old["inspectionId"]), self.old)
        self.assertNotEqual(r.json()["newInspectionId"], self.old["inspectionId"])
        repair = self.repair_for(r, "el-1")
        self.assertEqual(repair["status"], "proposed")
        self.assertEqual(repair["candidates"][0]["locator"]["value"], "#user-email")
        self.assertEqual(len(r.json()["diff"]["changed"]), 1)

    def test_rescan_without_code_only_diffs(self):
        r = self.rescan(RENAMED, code=False)
        self.assertEqual(r.json()["repairs"], [])
        self.assertEqual(len(r.json()["diff"]["changed"]), 1)

    def test_rescan_unknown_inspection_is_404(self):
        r = self.client.post("/api/rescan", json={"inspectionId": "00000000-0000-0000-0000-000000000000"})
        self.assertEqual(r.status_code, 404)

    def test_diff_endpoint(self):
        new = self.rescan(RENAMED).json()["newInspectionId"]
        r = self.client.get("/api/diff", params={"old": self.old["inspectionId"], "new": new})
        self.assertEqual(r.json()["changed"][0]["changes"][0]["field"], "attributes.id")
        self.assertEqual(self.client.get("/api/diff", params={"old": "x", "new": new}).status_code, 404)

    def test_approve_changes_only_the_locator_entry(self):
        repair = self.repair_for(self.rescan(RENAMED), "el-1")
        r = self.client.post(f"/api/repairs/{repair['repairId']}/approve")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["status"], r.json()["appliedCodeVersion"]), ("applied", 2))
        old_source = CODE["source"]
        new = storage.get_version("code", "code-sample", 2)["payload"]
        self.assertEqual(new["source"], old_source.replace('{"strategy": "css", "value": "#email"}',
                                                           '{"strategy": "css", "value": "#user-email"}'))
        self.assertIn('expect(page.get_by_text("Welcome")).to_be_visible()', new["source"])
        self.assertEqual((new["status"], new["version"]), ("approved", 2))
        self.assertEqual(len(self.code_versions()), 2)

    def test_second_approval_is_refused(self):
        repair = self.repair_for(self.rescan(RENAMED), "el-1")
        self.client.post(f"/api/repairs/{repair['repairId']}/approve")
        r = self.client.post(f"/api/repairs/{repair['repairId']}/approve")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(self.code_versions()), 2)

    def test_rejected_repair_never_changes_code(self):
        repair = self.repair_for(self.rescan(RENAMED), "el-1")
        self.assertEqual(self.client.post(f"/api/repairs/{repair['repairId']}/reject").json()["status"], "rejected")
        self.assertEqual(self.client.post(f"/api/repairs/{repair['repairId']}/approve").status_code, 409)
        self.assertEqual(len(self.code_versions()), 1)

    def test_removed_element_has_no_repair_to_approve(self):
        repair = self.repair_for(self.rescan(REMOVED), "el-2")
        self.assertEqual(repair["status"], "no_candidate")
        self.assertEqual(self.client.post(f"/api/repairs/{repair['repairId']}/approve").status_code, 409)
        self.assertEqual(len(self.code_versions()), 1)

    def test_ambiguous_repair_needs_an_answer_before_approval(self):
        repair = self.repair_for(self.rescan(AMBIGUOUS), "el-2")
        rid = repair["repairId"]
        self.assertEqual(repair["status"], "needs_clarification")
        self.assertEqual(self.client.post(f"/api/repairs/{rid}/approve").status_code, 409)
        self.assertEqual(self.client.post(f"/api/repairs/{rid}/answer", json={"chosenElementId": "el-1"}).status_code, 422)
        answered = self.client.post(f"/api/repairs/{rid}/answer", json={"chosenElementId": "el-6"})
        self.assertEqual((answered.json()["status"], len(answered.json()["candidates"])), ("proposed", 1))
        approved = self.client.post(f"/api/repairs/{rid}/approve")
        self.assertEqual(approved.status_code, 200, approved.text)
        source = storage.get_version("code", "code-sample", 2)["payload"]["source"]
        self.assertIn('"name": "Sign on"', source)
        self.assertIn('"value": "#email"', source)  # the other entry is untouched

    def test_missing_table_entry_is_refused_and_repair_stays_proposed(self):
        broken = CODE["source"].replace('    "el-1": {"strategy": "css", "value": "#email"},\n', "")
        self.assertNotEqual(broken, CODE["source"])
        storage.save_version("code", "code-broken", {**CODE, "codeId": "code-broken", "source": broken})
        repair = self.repair_for(self.rescan(RENAMED, code_id="code-broken"), "el-1")
        r = self.client.post(f"/api/repairs/{repair['repairId']}/approve")
        self.assertEqual(r.status_code, 409)
        self.assertIn("no entry", r.json()["error"])
        self.assertEqual(self.client.get(f"/api/repairs/{repair['repairId']}").json()["status"], "proposed")
        self.assertEqual(len(storage.list_versions("code", "code-broken")), 1)

    def test_stale_code_version_is_refused(self):
        repair = self.repair_for(self.rescan(RENAMED), "el-1")
        storage.save_version("code", "code-sample", {**CODE, "version": 2})
        r = self.client.post(f"/api/repairs/{repair['repairId']}/approve")
        self.assertEqual(r.status_code, 409)
        self.assertIn("rescan", r.json()["error"])

    def test_list_and_unknown_repair(self):
        self.rescan(RENAMED)
        self.assertEqual(len(self.client.get("/api/repairs", params={"codeId": "code-sample"}).json()), 1)
        self.assertEqual(self.client.get("/api/repairs/not-a-uuid").status_code, 404)


class ApplyLocatorRepairTests(unittest.TestCase):
    BEFORE = Locator(strategy="css", value="#email")
    AFTER = Locator(strategy="css", value="#user-email")

    def test_only_the_entry_changes(self):
        source = CODE["source"]
        updated = apply_locator_repair(source, "el-1", self.BEFORE, self.AFTER)
        self.assertEqual(updated, source.replace('"#email"', '"#user-email"'))

    def test_non_ascii_text_before_the_table_does_not_shift_the_edit(self):
        source = "# تعليق عربي ✓\n" + CODE["source"]
        updated = apply_locator_repair(source, "el-1", self.BEFORE, self.AFTER)
        self.assertEqual(updated, source.replace('"#email"', '"#user-email"'))

    def test_refuses_when_entry_was_edited_by_hand(self):
        with self.assertRaises(RepairApplyError):
            apply_locator_repair(CODE["source"], "el-1", Locator(strategy="css", value="#other"), self.AFTER)

    def test_refuses_missing_table_entry_or_syntax_error(self):
        with self.assertRaises(RepairApplyError):
            apply_locator_repair(CODE["source"], "el-9", self.BEFORE, self.AFTER)
        with self.assertRaises(RepairApplyError):
            apply_locator_repair("x = 1\n", "el-1", self.BEFORE, self.AFTER)
        with self.assertRaises(RepairApplyError):
            apply_locator_repair("def (:\n", "el-1", self.BEFORE, self.AFTER)


if __name__ == "__main__":
    unittest.main()
