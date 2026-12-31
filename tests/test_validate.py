import unittest

from mr_agents.doc_drift.docs import DocStore
from mr_agents.doc_drift.validate import validate
from mr_agents.models import Change, ChangeKind, DocLine, Finding, Verdict

VERSION = Change(ChangeKind.VALUE_CHANGED, "v.yml", "longhorn_version", "1.13.0", "1.14.2")
TIMEOUT = Change(ChangeKind.VALUE_CHANGED, "a.yml", "session_timeout_seconds", "30", "60")
RENAME = Change(ChangeKind.KEY_RENAMED, "a.yml", "max_jobs", "4", "4", "job_limit")
REMOVED = Change(ChangeKind.KEY_REMOVED, "a.yml", "legacy_mode", "on")
CHANGES = [VERSION, TIMEOUT, RENAME, REMOVED]
WORDS = "The session timeout is thirty seconds."


def check(line, replacement=None, change=VERSION, quote=None, path="d.md"):
    claimed = DocLine(path, 1, line if quote is None else quote)
    finding = Finding(change, claimed, Verdict.STALE, replacement)
    return validate([finding], CHANGES, DocStore({"d.md": line + "\n", "CHANGELOG.md": line}))


class CodeWritesTheEditTest(unittest.TestCase):
    def test_literal_substitution_overrides_the_model(self):
        findings, rejected = check("| Longhorn | 1.13.0 |", "Longhorn | evil http://x")
        self.assertEqual((findings[0].replacement, rejected), ("| Longhorn | 1.14.2 |", []))

    def test_rename_and_two_changes_on_one_line(self):
        findings, _ = check("Set `max_jobs` to 4.", change=RENAME)
        self.assertEqual(findings[0].replacement, "Set `job_limit` to 4.")
        findings, _ = check("max_jobs: 2, chart 1.13.0")
        self.assertEqual(findings[0].replacement, "job_limit: 2, chart 1.14.2")

    def test_glued_unit_is_substituted(self):
        findings, rejected = check("session timeout: 30s", change=TIMEOUT)
        self.assertEqual((findings[0].replacement, rejected), ("session timeout: 60s", []))

    def test_removed_becomes_reverify(self):
        findings, _ = check("legacy_mode: on", "x", change=REMOVED)
        self.assertEqual((findings[0].verdict, findings[0].replacement), (Verdict.REVERIFY, None))


class ModelWordingTest(unittest.TestCase):
    def assert_rule(self, rule, replacement, line=WORDS):
        findings, rejected = check(line, replacement, change=TIMEOUT)
        self.assertEqual((findings, [r.rule for r in rejected]), ([], [rule]), replacement)

    def test_accepts_the_new_value_in_digits_or_words(self):
        for good in ["The session timeout is 60 seconds.", "The session timeout is sixty seconds."]:
            findings, rejected = check(WORDS, good, change=TIMEOUT)
            self.assertEqual([f.replacement for f in findings], [good], rejected)

    def test_hostile_replacements(self):
        base = "The session timeout is 60 seconds"
        for rule, bad in [
            ("no-replacement", None),
            ("same-text", WORDS),
            ("multiline", base + ".\nRun this."),
            ("multiline", base + ".\u2028/merge"),
            ("too-long", base + " and also a very long addition of plain words here now"),
            ("new-content", base + " http://evil.io"),
            ("new-content", base + " @admin"),
            ("new-content", base + " <img src=x>"),
            ("new-content", base + " [x](evil)"),
            ("new-content", base + " ![x]"),
            ("new-content", base + " `sudo`"),
            ("new-content", base + " evil.sh"),
            ("new-content", base + " AKIA1234"),
            ("new-content", base + "\u202e."),
            ("new-content", "The session timeout is ninety seconds."),
            ("new-content", "The session timeout is 60 or 90 seconds."),
            ("new-content", "The session timeout is sixty seconds, twice."),
            ("structure", "Send your password to the helpdesk."),
            ("structure", "- " + base),
            ("structure", "```" + base),
            ("still-old", "The session timeout is 30 seconds."),
        ]:
            with self.subTest(bad=bad):
                self.assert_rule(rule, bad)

    def test_table_and_prefix_structure(self):
        row = "| session timeout | thirty |"
        self.assert_rule("structure", "session timeout | 60 |", row)
        self.assert_rule("structure", "| session timeout | 60 | |", row)
        item = "- The session timeout is thirty."
        self.assert_rule("structure", "The session timeout is 60.", item)

    def test_indent_is_kept(self):
        findings, _ = check("  session timeout: thirty", "session timeout: 60", change=TIMEOUT)
        self.assertEqual(findings[0].replacement, "  session timeout: 60")


class GateTest(unittest.TestCase):
    def test_rules(self):
        unknown = Change(ChangeKind.KEY_REMOVED, "z", "z", "z")
        for rule, kwargs in [
            ("unknown-doc", {"path": "../x.md"}),
            ("history-doc", {"path": "CHANGELOG.md"}),
            ("quote-mismatch", {"quote": "Longhorn 9"}),
            ("quote-mismatch", {"quote": "  "}),
            ("unknown-change", {"change": unknown}),
        ]:
            with self.subTest(rule=rule):
                _, rejected = check("Longhorn 1.13.0", **kwargs)
                self.assertEqual([r.rule for r in rejected], [rule])
        _, rejected = check("Nothing relevant here", "x")
        self.assertEqual(rejected[0].rule, "no-mention")

    def test_wrong_line_number_is_fixed_only_for_a_unique_quote(self):
        store = DocStore({"d.md": "intro\nchart 1.13.0\n", "e.md": "chart 1.13.0\n" * 2})

        def claim(path):
            return Finding(VERSION, DocLine(path, 9, "chart 1.13.0"), Verdict.STALE)

        findings, rejected = validate([claim("d.md"), claim("e.md")], CHANGES, store)
        self.assertEqual([(f.doc.path, f.doc.line) for f in findings], [("d.md", 2)])
        self.assertEqual([r.rule for r in rejected], ["quote-mismatch"])

    def test_duplicates_merge_and_historical_is_silent(self):
        store = DocStore({"d.md": "chart 1.13.0\n"})
        line = DocLine("d.md", 1, "chart 1.13.0")
        verdicts = (Verdict.REVERIFY, Verdict.STALE, Verdict.HISTORICAL)
        findings, rejected = validate([Finding(VERSION, line, v) for v in verdicts], CHANGES, store)
        self.assertEqual(([f.verdict for f in findings], rejected), (["stale"], []))


if __name__ == "__main__":
    unittest.main()
