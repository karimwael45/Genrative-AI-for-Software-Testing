"""Repair storage tests: round trip, filters and the guarded status updates (gate G4)."""
import unittest

from app import storage
from tests.test_storage import SNAPSHOT, StorageTestCase

LOCATOR = {"strategy": "css", "value": "#email"}


def repair(status="proposed", code_id="code-1", element="el-1", new_inspection="new-1"):
    return {"codeId": code_id, "codeVersion": 1, "oldInspectionId": "old-1",
            "newInspectionId": new_inspection, "oldElementId": element,
            "locatorBefore": LOCATOR, "status": status, "candidates": []}


class RepairStorageTests(StorageTestCase):
    def test_save_and_get_round_trip(self):
        [saved] = storage.save_repairs([repair()])
        self.assertTrue(saved["repairId"])
        self.assertTrue(saved["createdAt"])
        self.assertEqual(storage.get_repair(saved["repairId"]), saved)

    def test_unknown_or_malformed_id_raises_not_found(self):
        for bad in ("00000000-0000-0000-0000-000000000000", "not-a-uuid"):
            with self.assertRaises(FileNotFoundError):
                storage.get_repair(bad)

    def test_unknown_status_is_rejected(self):
        with self.assertRaises(ValueError):
            storage.save_repairs([repair(status="done")])

    def test_list_filters_by_code_status_and_inspection(self):
        storage.save_repairs([repair(), repair(status="no_candidate", element="el-2"),
                              repair(code_id="code-2", new_inspection="new-2")])
        self.assertEqual(len(storage.list_repairs()), 3)
        self.assertEqual(len(storage.list_repairs(code_id="code-1")), 2)
        self.assertEqual(len(storage.list_repairs(status="no_candidate")), 1)
        self.assertEqual(len(storage.list_repairs(new_inspection_id="new-2")), 1)

    def test_valid_transition_updates_column_and_payload(self):
        [saved] = storage.save_repairs([repair()])
        updated = storage.update_repair(saved["repairId"], {"status": "approved"}, "proposed")
        self.assertEqual(updated["status"], "approved")
        self.assertEqual(storage.get_repair(saved["repairId"])["status"], "approved")
        self.assertEqual(len(storage.list_repairs(status="approved")), 1)
        self.assertEqual(storage.list_repairs(status="proposed"), [])

    def test_wrong_expected_status_changes_nothing(self):
        [saved] = storage.save_repairs([repair()])
        with self.assertRaises(storage.RepairStatusConflict):
            storage.update_repair(saved["repairId"], {"status": "applied"}, "approved")
        self.assertEqual(storage.get_repair(saved["repairId"])["status"], "proposed")

    def test_second_approval_is_refused(self):
        [saved] = storage.save_repairs([repair()])
        storage.update_repair(saved["repairId"], {"status": "approved"}, "proposed")
        with self.assertRaises(storage.RepairStatusConflict):
            storage.update_repair(saved["repairId"], {"status": "approved"}, "proposed")

    def test_illegal_transition_is_refused(self):
        [saved] = storage.save_repairs([repair()])
        with self.assertRaises(storage.RepairStatusConflict):
            storage.update_repair(saved["repairId"], {"status": "applied"}, "proposed")
        [clarify] = storage.save_repairs([repair(status="needs_clarification")])
        with self.assertRaises(storage.RepairStatusConflict):
            storage.update_repair(clarify["repairId"], {"status": "approved"}, "needs_clarification")

    def test_clarification_answer_moves_to_proposed(self):
        [saved] = storage.save_repairs([repair(status="needs_clarification")])
        updated = storage.update_repair(
            saved["repairId"], {"status": "proposed", "chosenElementId": "el-3"}, "needs_clarification")
        self.assertEqual((updated["status"], updated["chosenElementId"]), ("proposed", "el-3"))

    def test_ids_cannot_be_overwritten_by_changes(self):
        [saved] = storage.save_repairs([repair()])
        updated = storage.update_repair(saved["repairId"], {"repairId": "x", "createdAt": "y"}, "proposed")
        self.assertEqual((updated["repairId"], updated["createdAt"]), (saved["repairId"], saved["createdAt"]))

    def test_failed_apply_can_return_approved_to_proposed(self):
        [saved] = storage.save_repairs([repair()])
        storage.update_repair(saved["repairId"], {"status": "approved"}, "proposed")
        updated = storage.update_repair(saved["repairId"], {"status": "proposed"}, "approved")
        self.assertEqual(updated["status"], "proposed")

    def test_final_statuses_cannot_move(self):
        [saved] = storage.save_repairs([repair(status="no_candidate")])
        with self.assertRaises(storage.RepairStatusConflict):
            storage.update_repair(saved["repairId"], {"status": "proposed"}, "no_candidate")

    def test_rescan_keeps_the_old_snapshot(self):
        old = storage.save_inspection(SNAPSHOT)
        new = storage.save_inspection(SNAPSHOT)
        self.assertEqual(storage.load_inspection(old["inspectionId"]), old)
        self.assertNotEqual(old["inspectionId"], new["inspectionId"])


if __name__ == "__main__":
    unittest.main()
