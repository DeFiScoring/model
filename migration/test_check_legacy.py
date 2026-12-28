import unittest

from check_legacy import problems


class MigrationPathTest(unittest.TestCase):
    def setUp(self):
        self.inventory = {"schema": "dsi.migration.inventory.v1", "files": [["src/a.mjs", "blob", 108, "port"]], "pending_candidates": [{"path": "test/existing.js"}]}

    def test_existing_paths_and_ts(self):
        self.assertEqual(problems(["src/a.mjs", "test/existing.js", "native/typescript/src/a.ts"], self.inventory), [])

    def test_added_js_case_and_package(self):
        self.assertEqual(problems(["native/typescript/out/a.JS", "src/b.cjs", "p/Node_Modules/p.txt"], self.inventory),
                         [("tracked_javascript", "native/typescript/out/a.JS"), ("committed_package", "p/Node_Modules/p.txt"), ("tracked_javascript", "src/b.cjs")])

    def test_cutover(self):
        self.assertEqual(problems(["native/typescript/package.json", "native/typescript/src/a.ts"], self.inventory, True), [])
        self.assertEqual(problems(["src/a.mjs", "test/existing.js", "package.json"], self.inventory, True),
                         [("legacy_root_config", "package.json"), ("tracked_javascript", "src/a.mjs"), ("tracked_javascript", "test/existing.js")])

    def test_bad_inventory(self):
        with self.assertRaises(ValueError):
            problems([], {}, False)

if __name__ == "__main__":
    unittest.main()
