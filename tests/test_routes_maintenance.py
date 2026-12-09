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
from app.maintenance import RepairApplyError, apply_locator_repair, rename_element_ids, rename_in_spec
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
SIGN_IN = ("button", "Sign in", {"type": "submit"}, {"strategy": "role", "value": "button", "name": "Sign in"})
NEW_EMAIL = ("textbox", "Email", {"id": "user-email"}, {"strategy": "css", "value": "#user-email"})
# The button moved above the email field, so the runner numbers them the other way round.
RENUMBERED = {"sourceUrl": URL, "elements": [element("el-1", *SIGN_IN), element("el-2", *NEW_EMAIL)]}
RENAMED_NO_BUTTON = {"sourceUrl": URL, "elements": [element("el-1", *NEW_EMAIL)]}
BOTH_CHANGED = {"sourceUrl": URL, "elements": [
    element("el-1", "button", "Log in", {"type": "submit"}, {"strategy": "role", "value": "button", "name": "Log in"}),
    element("el-2", *NEW_EMAIL),
]}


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

    def test_rescan_malformed_inspection_id_is_404_not_raw_error(self):
        r = self.client.post("/api/rescan", json={"inspectionId": "not-a-uuid"})
        self.assertEqual((r.status_code, r.json()), (404, {"error": "Inspection not found"}))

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

    def test_rescan_from_old_baseline_after_repair_proposes_nothing_new(self):
        repair = self.repair_for(self.rescan(RENAMED), "el-1")
        self.client.post(f"/api/repairs/{repair['repairId']}/approve")
        again = self.rescan(RENAMED)  # same old baseline, but the code already holds #user-email
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["repairs"], [])

    def test_rescan_after_hand_edit_uses_the_real_code_locator(self):
        hand_edited = {**CODE, "source": CODE["source"].replace('"#email"', '"#old-email"')}
        storage.save_version("code", "code-hand", {**hand_edited, "codeId": "code-hand"})
        repair = self.repair_for(self.rescan(RENAMED, code_id="code-hand"), "el-1")
        self.assertEqual(repair["locatorBefore"]["value"], "#old-email")
        self.assertEqual(self.client.post(f"/api/repairs/{repair['repairId']}/approve").status_code, 200)
        source = storage.get_version("code", "code-hand", 2)["payload"]["source"]
        self.assertIn('"value": "#user-email"', source)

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

    # ---- the repaired version follows the NEW inspection (element IDs are renumbered per scan) ----

    def approve(self, repair):
        return self.client.post(f"/api/repairs/{repair['repairId']}/approve")

    def test_repair_moves_code_to_the_new_inspection_and_renumbers_ids(self):
        r = self.rescan(RENUMBERED)
        repair = self.repair_for(r, "el-1")
        self.assertEqual(self.approve(repair).status_code, 200)
        new = storage.get_version("code", "code-sample", 2)["payload"]
        self.assertEqual(new["inspectionId"], r.json()["newInspectionId"])
        self.assertEqual(new["idMap"], {"el-1": "el-2", "el-2": "el-1"})
        self.assertEqual(new["repairOf"], {"oldInspectionId": self.old["inspectionId"],
                                           "newInspectionId": r.json()["newInspectionId"]})
        self.assertIn('"el-2": {"strategy": "css", "value": "#user-email"}', new["source"])
        self.assertIn('"el-1": {"strategy": "role", "value": "button", "name": "Sign in"}', new["source"])
        self.assertIn('self.email = find(page, "el-2")', new["source"])
        self.assertIn('self.sign_in = find(page, "el-1")', new["source"])
        self.assertEqual(new["locatorsUsed"], ["el-2", "el-1"])
        self.assertTrue(new["validation"]["ok"], new["validation"])
        self.assertEqual((new["status"], new["createdBy"]), ("approved", "repair"))

    def test_repaired_code_passes_gate_g2_again(self):
        """Mohamed's report: approving the repaired version validated against the old scan and failed."""
        self.approve(self.repair_for(self.rescan(RENUMBERED), "el-1"))
        r = self.client.post("/api/code/code-sample/approve", params={"version": 2})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["validation"]["ok"])

    def test_element_gone_from_new_scan_becomes_stale_and_version_is_draft(self):
        repair = self.repair_for(self.rescan(RENAMED_NO_BUTTON), "el-1")
        self.assertEqual(self.approve(repair).status_code, 200)
        new = storage.get_version("code", "code-sample", 2)["payload"]
        self.assertIn('"stale-el-2"', new["source"])
        self.assertIn('find(page, "stale-el-2")', new["source"])
        self.assertFalse(new["validation"]["ok"])
        self.assertEqual((new["status"], new["approvedAt"]), ("draft", None))

    def test_every_repair_of_one_rescan_can_be_applied(self):
        r = self.rescan(BOTH_CHANGED)
        email, button = self.repair_for(r, "el-1"), self.repair_for(r, "el-2")
        self.assertEqual((email["status"], button["status"]), ("proposed", "proposed"))
        self.assertEqual(self.approve(email).status_code, 200)
        self.assertEqual(storage.get_version("code", "code-sample", 2)["payload"]["status"], "draft")
        second = self.approve(button)
        self.assertEqual(second.status_code, 200, second.text)
        new = storage.get_version("code", "code-sample", 3)["payload"]
        self.assertIn('"el-2": {"strategy": "css", "value": "#user-email"}', new["source"])
        self.assertIn('"el-1": {"strategy": "role", "value": "button", "name": "Log in"}', new["source"])
        self.assertNotIn("stale-", new["source"])
        self.assertEqual(new["idMap"], {"el-1": "el-2", "el-2": "el-1"})
        self.assertEqual(new["status"], "approved")

    def test_rescan_uses_the_code_inspection_and_says_so(self):
        r = self.rescan(RENUMBERED)
        self.approve(self.repair_for(r, "el-1"))
        code_scan = r.json()["newInspectionId"]
        other = storage.save_inspection(OLD)  # a later live inspection the tester might type
        body = {"inspectionId": other["inspectionId"], "codeId": "code-sample"}
        with mock.patch("app.routes_maintenance.run_inspection", return_value=json.loads(json.dumps(RENUMBERED))):
            again = self.client.post("/api/rescan", json=body)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["baselineInspectionId"], code_scan)
        self.assertIn(code_scan, again.json()["note"])
        self.assertEqual(again.json()["repairs"], [])  # same page as the code's scan: nothing to repair

    def test_rescan_with_matching_inspection_has_no_note(self):
        r = self.rescan(RENAMED)
        self.assertIsNone(r.json()["note"])
        self.assertEqual(r.json()["baselineInspectionId"], self.old["inspectionId"])

    def test_rescan_skips_stale_entries_and_unknown_code_is_404(self):
        self.approve(self.repair_for(self.rescan(RENAMED_NO_BUTTON), "el-1"))
        again = self.rescan(RENAMED_NO_BUTTON)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["repairs"], [])
        self.assertEqual(self.rescan(RENAMED, code_id="no-such-code").status_code, 404)

    def test_applied_repair_reports_the_code_status(self):
        r = self.rescan(BOTH_CHANGED)
        self.assertEqual(self.approve(self.repair_for(r, "el-1")).json()["appliedCodeStatus"], "draft")
        self.assertEqual(self.approve(self.repair_for(r, "el-2")).json()["appliedCodeStatus"], "approved")

    def test_tester_edit_between_repairs_of_one_rescan_is_refused(self):
        r = self.rescan(BOTH_CHANGED)
        self.approve(self.repair_for(r, "el-1"))
        latest = storage.get_version("code", "code-sample", 2)["payload"]
        storage.save_version("code", "code-sample", {**latest, "version": 3, "createdBy": "tester"})
        second = self.approve(self.repair_for(r, "el-2"))
        self.assertEqual(second.status_code, 409)
        self.assertIn("rescan", second.json()["error"])


class EvidenceTests(unittest.TestCase):
    def test_unchanged_empty_or_false_attributes_are_not_listed(self):
        from app.maintenance import propose_repairs
        from app.schemas import Inspection
        def button(label, **attrs):
            return {"id": "el-1", "role": "button", "label": label,
                    "attributes": {"type": "submit", "disabled": False, "required": False, **attrs},
                    "candidateLocators": [{"strategy": "role", "value": "button", "name": label, "matchCount": 1}]}
        old = Inspection(inspectionId="o", sourceUrl=URL, elements=[button("Sign in")])
        new = Inspection(inspectionId="n", sourceUrl=URL, elements=[{**button("Sign on"), "id": "el-2"}])
        [repair] = propose_repairs("c", 1, ["el-1"], old, new)
        evidence = repair.candidates[0].evidence
        self.assertIn("type=submit unchanged", evidence)
        self.assertFalse(any("False" in line for line in evidence))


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

    def test_rename_swaps_ids_in_table_and_find_calls_only(self):
        source = CODE["source"] + '\nNOTE = "el-1 stays in plain text"\n'
        renamed = rename_element_ids(source, {"el-1": "el-2", "el-2": "el-1"})
        self.assertIn('"el-2": {"strategy": "css", "value": "#email"}', renamed)
        self.assertIn('"el-1": {"strategy": "role", "value": "button", "name": "Sign in"}', renamed)
        self.assertIn('self.email = find(page, "el-2")', renamed)
        self.assertIn('NOTE = "el-1 stays in plain text"', renamed)
        self.assertEqual(rename_element_ids(source, {}), source)

    def test_rename_refuses_two_entries_with_one_id(self):
        with self.assertRaises(RepairApplyError):
            rename_element_ids(CODE["source"], {"el-1": "el-2"})

    def test_rename_in_spec(self):
        spec = {"tests": [{"steps": [{"action": "click", "elementId": "el-1"}],
                           "assertions": [{"kind": "visible", "elementId": "el-2"}, {"kind": "url_contains"}]}]}
        out = rename_in_spec(spec, {"el-1": "el-9"})
        self.assertEqual(out["tests"][0]["steps"][0]["elementId"], "el-9")
        self.assertEqual(out["tests"][0]["assertions"][0]["elementId"], "el-2")
        self.assertEqual(spec["tests"][0]["steps"][0]["elementId"], "el-1")  # input not changed
        self.assertIsNone(rename_in_spec(None, {"el-1": "el-9"}))

    def test_refuses_missing_table_entry_or_syntax_error(self):
        with self.assertRaises(RepairApplyError):
            apply_locator_repair(CODE["source"], "el-9", self.BEFORE, self.AFTER)
        with self.assertRaises(RepairApplyError):
            apply_locator_repair("x = 1\n", "el-1", self.BEFORE, self.AFTER)
        with self.assertRaises(RepairApplyError):
            apply_locator_repair("def (:\n", "el-1", self.BEFORE, self.AFTER)


if __name__ == "__main__":
    unittest.main()
