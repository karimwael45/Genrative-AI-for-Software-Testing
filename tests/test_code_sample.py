"""The code fixture follows the locator-table format in contracts/api.md."""
import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CodeSampleTests(unittest.TestCase):
    def test_locators_table_matches_locators_used(self):
        sample = json.loads((ROOT / "contracts" / "sample-code.json").read_text())
        tree = ast.parse(sample["source"])
        table = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                     and n.targets[0].id == "LOCATORS")
        locators = ast.literal_eval(table)
        self.assertEqual(sorted(locators), sorted(sample["locatorsUsed"]))
        for entry in locators.values():
            self.assertIn("strategy", entry)
            self.assertIn("value", entry)

    def test_no_raw_locator_strings_outside_the_table(self):
        sample = json.loads((ROOT / "contracts" / "sample-code.json").read_text())
        body = sample["source"].split("LOCATORS = {")[1].split("}\n\n\n", 1)[1]
        self.assertNotIn("#email", body)


if __name__ == "__main__":
    unittest.main()
