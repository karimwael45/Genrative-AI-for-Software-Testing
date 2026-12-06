"""Diff tests: stable-key matching, changes, added and removed elements."""
import json
import unittest
from pathlib import Path

from app.maintenance import diff_inspections, propose_repairs
from app.schemas import Diff, Inspection

ROOT = Path(__file__).resolve().parents[1]


def element(element_id, role="textbox", label="Email", attributes=None, match_count=1, **extra):
    return {"id": element_id, "role": role, "label": label, "attributes": attributes or {},
            "candidateLocators": [{"strategy": "label", "value": label, "matchCount": match_count}], **extra}


def inspection(inspection_id, *elements):
    return Inspection(inspectionId=inspection_id, sourceUrl="http://localhost:8000/login",
                      elements=list(elements))


class DiffTests(unittest.TestCase):
    def test_identical_inspections_have_no_changes(self):
        old = inspection("old", element("el-1", attributes={"id": "email"}))
        new = inspection("new", element("el-1", attributes={"id": "email"}))
        diff = diff_inspections(old, new)
        self.assertEqual((diff.added, diff.removed, diff.changed), ([], [], []))
        self.assertEqual(diff.unchangedCount, 1)
        self.assertEqual((diff.oldInspectionId, diff.newInspectionId), ("old", "new"))

    def test_renamed_id_is_detected_as_changed(self):
        old = inspection("old", element("el-1", attributes={"id": "email"}))
        new = inspection("new", element("el-1", attributes={"id": "user-email"}))
        diff = diff_inspections(old, new)
        self.assertEqual(len(diff.changed), 1)
        self.assertEqual(diff.changed[0].matchedBy, "role+name")
        change = diff.changed[0].changes[0]
        self.assertEqual((change.field, change.before, change.after),
                         ("attributes.id", "email", "user-email"))

    def test_matches_by_stable_key_not_element_id(self):
        old = inspection("old", element("el-1", attributes={"id": "email"}),
                         element("el-2", "button", "Sign in", {"id": "go"}))
        new = inspection("new", element("el-9", "button", "Sign in", {"id": "go"}),
                         element("el-8", attributes={"id": "email"}))
        diff = diff_inspections(old, new)
        self.assertEqual((diff.added, diff.removed, diff.changed), ([], [], []))
        self.assertEqual(diff.unchangedCount, 2)

    def test_id_match_survives_label_change(self):
        old = inspection("old", element("el-1", "button", "Sign in", {"id": "go"}))
        new = inspection("new", element("el-1", "button", "Log in", {"id": "go"}))
        diff = diff_inspections(old, new)
        self.assertEqual(diff.changed[0].matchedBy, "id")
        self.assertEqual(diff.changed[0].changes[0].field, "label")

    def test_test_id_match(self):
        old = inspection("old", element("el-1", "button", "Sign in", {"data-testid": "login"}))
        new = inspection("new", element("el-2", "button", "Go", {"data-testid": "login"}))
        self.assertEqual(diff_inspections(old, new).changed[0].matchedBy, "test id")

    def test_removed_and_added_elements(self):
        old = inspection("old", element("el-1"), element("el-2", "button", "Sign in"))
        new = inspection("new", element("el-1"), element("el-3", "link", "Help"))
        diff = diff_inspections(old, new)
        self.assertEqual([e.id for e in diff.removed], ["el-2"])
        self.assertEqual([e.id for e in diff.added], ["el-3"])
        self.assertEqual(diff.unchangedCount, 1)

    def test_duplicate_keys_are_not_guessed(self):
        old = inspection("old", element("el-1", "button", "Delete"), element("el-2", "button", "Delete"))
        new = inspection("new", element("el-1", "button", "Delete"), element("el-2", "button", "Delete"))
        diff = diff_inspections(old, new)
        self.assertEqual(len(diff.removed), 2)
        self.assertEqual(len(diff.added), 2)
        self.assertEqual(diff.changed, [])

    def test_locator_match_count_change_is_reported(self):
        old = inspection("old", element("el-1", match_count=1))
        new = inspection("new", element("el-1", match_count=2))
        change = diff_inspections(old, new).changed[0].changes[0]
        self.assertEqual((change.field, change.before, change.after),
                         ("locator.label:Email.matchCount", 1, 2))

    def test_attribute_added_and_removed(self):
        old = inspection("old", element("el-1", attributes={"id": "email", "type": "email"}))
        new = inspection("new", element("el-1", attributes={"id": "email", "required": True}))
        fields = {c.field: (c.before, c.after) for c in diff_inspections(old, new).changed[0].changes}
        self.assertEqual(fields, {"attributes.type": ("email", None),
                                  "attributes.required": (None, True)})

    def test_sample_fixture_matches_diff_model(self):
        sample = json.loads((ROOT / "contracts" / "sample-diff.json").read_text())
        Diff(**sample["diff"])


def loc(strategy, value, name=None, count=1):
    return {"strategy": strategy, "value": value, "name": name, "matchCount": count}


def el(element_id, role, label, attributes, *locators):
    return {"id": element_id, "role": role, "label": label, "attributes": attributes,
            "candidateLocators": list(locators)}


class RepairTests(unittest.TestCase):
    def repairs(self, old, new, used):
        return propose_repairs("code-1", 1, used, old, new)

    def test_renamed_id_gets_one_proposed_repair(self):
        old = inspection("old", el("el-1", "textbox", "Email", {"id": "email"}, loc("css", "#email")))
        new = inspection("new", el("el-1", "textbox", "Email", {"id": "user-email"}, loc("css", "#user-email")))
        [repair] = self.repairs(old, new, ["el-1"])
        self.assertEqual(repair.status, "proposed")
        self.assertEqual(repair.locatorBefore.value, "#email")
        self.assertEqual(repair.candidates[0].locator.value, "#user-email")
        self.assertTrue(any("id changed email -> user-email" in e for e in repair.candidates[0].evidence))

    def test_unchanged_locator_needs_no_repair(self):
        old = inspection("old", el("el-1", "textbox", "Email", {"id": "email"}, loc("css", "#email")))
        new = inspection("new", el("el-5", "textbox", "Email", {"id": "email"}, loc("css", "#email")))
        self.assertEqual(self.repairs(old, new, ["el-1"]), [])

    def test_locator_no_longer_unique_is_repaired(self):
        old = inspection("old", el("el-1", "button", "Go", {"id": "go"}, loc("role", "button", "Go")))
        new = inspection("new", el("el-1", "button", "Go", {"id": "go"},
                                   loc("role", "button", "Go", count=2), loc("css", "#go")))
        [repair] = self.repairs(old, new, ["el-1"])
        self.assertEqual(repair.candidates[0].locator.value, "#go")

    def test_removed_element_gets_no_fake_repair(self):
        old = inspection("old", el("el-1", "button", "Sign in", {"type": "submit"}, loc("role", "button", "Sign in")))
        new = inspection("new", el("el-2", "link", "Help", {}, loc("role", "link", "Help")))
        [repair] = self.repairs(old, new, ["el-1"])
        self.assertEqual((repair.status, repair.candidates, repair.question), ("no_candidate", [], None))

    def test_two_close_candidates_trigger_a_question(self):
        old = inspection("old", el("el-1", "button", "Sign in", {"type": "submit"}, loc("role", "button", "Sign in")))
        new = inspection("new",
                         el("el-2", "button", "Log in", {"type": "submit"}, loc("role", "button", "Log in")),
                         el("el-3", "button", "Sign on", {"type": "submit"}, loc("role", "button", "Sign on")))
        [repair] = self.repairs(old, new, ["el-1"])
        self.assertEqual(repair.status, "needs_clarification")
        self.assertEqual(len(repair.candidates), 2)
        self.assertIn("Log in", repair.question)
        self.assertIsNone(repair.chosenElementId)

    def test_one_clearly_best_candidate_among_added(self):
        old = inspection("old", el("el-1", "button", "Sign in", {"type": "submit"}, loc("role", "button", "Sign in")))
        new = inspection("new",
                         el("el-2", "button", "Sign in now", {"type": "submit"}, loc("role", "button", "Sign in now")),
                         el("el-3", "link", "Help", {}, loc("role", "link", "Help")))
        [repair] = self.repairs(old, new, ["el-1"])
        self.assertEqual(repair.status, "proposed")
        self.assertEqual([c.newElementId for c in repair.candidates], ["el-2"])

    def test_candidate_without_unique_locator_is_dropped(self):
        old = inspection("old", el("el-1", "textbox", "Email", {"id": "email"}, loc("css", "#email")))
        new = inspection("new", el("el-1", "textbox", "Email", {"id": "mail"}, loc("css", ".f", count=3)))
        [repair] = self.repairs(old, new, ["el-1"])
        self.assertEqual(repair.status, "no_candidate")

    def test_unknown_used_element_is_rejected(self):
        old = inspection("old", el("el-1", "textbox", "Email", {}, loc("css", "#e")))
        with self.assertRaises(ValueError):
            self.repairs(old, old, ["el-9"])

    def test_output_is_deterministic(self):
        old = inspection("old", el("el-1", "button", "Sign in", {"type": "submit"}, loc("role", "button", "Sign in")))
        new = inspection("new",
                         el("el-2", "button", "Log in", {"type": "submit"}, loc("role", "button", "Log in")),
                         el("el-3", "button", "Sign on", {"type": "submit"}, loc("role", "button", "Sign on")))
        self.assertEqual(self.repairs(old, new, ["el-1"]), self.repairs(old, new, ["el-1"]))


if __name__ == "__main__":
    unittest.main()
