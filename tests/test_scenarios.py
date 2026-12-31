"""The real scenario set holds together, and bad edits are refused."""

import unittest
from dataclasses import replace
from pathlib import Path

from doc_drift_agent import scenarios

ROOT = Path(__file__).resolve().parents[1] / "scenarios"


class RealSetTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = scenarios.load_base(ROOT)
        self.holdout = scenarios.load_cases(ROOT, holdout=True)
        self.cases = scenarios.load_cases(ROOT) + self.holdout

    def test_check_passes(self) -> None:
        scenarios.check(ROOT)

    def test_holdout_set_is_separate(self) -> None:
        self.assertEqual(len(self.holdout), 8)
        self.assertFalse(any(case.demo for case in self.holdout))
        main = {
            scenarios.to_merge_request(self.base, c).head_sha for c in scenarios.load_cases(ROOT)
        }
        for case in self.holdout:
            self.assertNotIn(scenarios.to_merge_request(self.base, case).head_sha, main)

    def test_documents_are_of_readable_length(self) -> None:
        for path, text in self.base.items():
            if path.endswith(".md"):
                self.assertTrue(30 <= len(text.splitlines()) <= 90, path)

    def test_merge_request_looks_like_gitlab(self) -> None:
        for case in self.cases:
            mr = scenarios.to_merge_request(self.base, case)
            self.assertTrue(mr.diffs, case.name)
            for diff in mr.diffs:
                self.assertTrue(diff.diff.startswith("@@"), case.name)
                self.assertTrue(diff.diff.endswith("\n"), case.name)
            self.assertTrue(all(p.endswith(".md") for p in mr.docs))
            self.assertEqual(mr, scenarios.to_merge_request(self.base, case))

    def test_head_sha_differs_between_cases(self) -> None:
        shas = {scenarios.to_merge_request(self.base, c).head_sha for c in self.cases}
        self.assertEqual(len(shas), len(self.cases))


class EditTest(unittest.TestCase):
    def case(self, *edits: dict) -> scenarios.Case:
        return scenarios.Case("99-x", "t", "d", "quiet", False, edits, (), "w")

    def test_find_must_occur_exactly_once(self) -> None:
        for find in ("missing", "a", ""):
            with self.assertRaisesRegex(scenarios.ScenarioError, "99-x"):
                scenarios.apply_edits(
                    {"f": "a a"}, self.case({"path": "f", "find": find, "replace": "b"})
                )

    def test_create_and_delete(self) -> None:
        base = {"old.md": "x\n"}
        case = self.case({"path": "old.md", "delete": True}, {"path": "new.md", "create": "y\n"})
        self.assertEqual(scenarios.apply_edits(base, case), {"new.md": "y\n"})
        self.assertEqual(base, {"old.md": "x\n"})
        mr = scenarios.to_merge_request(base, case)
        self.assertEqual([d.path for d in mr.diffs], ["new.md", "old.md"])
        self.assertTrue(mr.diffs[0].diff.startswith("@@ -0,0 +1 @@"))

    def test_create_over_existing_file_fails(self) -> None:
        with self.assertRaises(scenarios.ScenarioError):
            scenarios.apply_edits({"f": ""}, self.case({"path": "f", "create": "y"}))

    def test_expectation_must_match_one_line(self) -> None:
        item = scenarios.Expectation("a.md", "v1", scenarios.Verdict.REVERIFY)
        case = replace(self.case(), expect=(item,))
        for text in ("none\n", "v1\nv1\n"):
            with self.assertRaises(scenarios.ScenarioError):
                scenarios.expected_lines({"a.md": text}, case)


if __name__ == "__main__":
    unittest.main()
