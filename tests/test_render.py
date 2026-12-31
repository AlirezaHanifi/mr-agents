import re
import unittest
from pathlib import Path

from mr_agents import comment, report
from mr_agents.doc_drift.render import MAX_COMMENT, card
from mr_agents.models import (
    Change,
    ChangeKind,
    DocLine,
    Finding,
    Hit,
    Outcome,
    Report,
    Verdict,
)
from mr_agents.report import Card, State


def finding(
    old="chart 1.13.0",
    new="chart 1.14.2",
    key="chart",
    value="1.13.0",
    verdict=Verdict.STALE,
    path="d.md",
    line=3,
):
    change = Change(ChangeKind.VALUE_CHANGED, "v.yml", key, value, "1.14.2")
    return Finding(change, DocLine(path, line, old), verdict, new, reason="SECRET REASON")


def whole(filled, sha="abc123"):
    return report.render({"doc-drift": filled}, {"doc-drift": "docs"}, sha, "test-model", {})


def render(*findings, sha="abc123"):
    changes = [found.change for found in findings]
    return whole(card(Report(Outcome.COMMENTED, list(findings), changes=changes)), sha)


def outside_code(body):
    """What GitLab would still interpret: drop fenced blocks, then inline code."""
    kept, fence = [], ""
    for line in body.split("\n"):
        run = re.match(r"`{3,}", line)
        if fence:
            if run and len(run[0]) >= len(fence):
                fence = ""
        elif run and "`" not in line[run.end() :]:
            fence = run[0]
        else:
            kept.append(line)
    assert not fence, "unclosed fence"
    return re.sub(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", "", "\n".join(kept))


class RenderTest(unittest.TestCase):
    def test_template(self):
        body = render(finding(), finding(verdict=Verdict.REVERIFY, new=None, line=9))
        self.assertTrue(body.startswith(report.MARKER))
        self.assertIn("```diff\n-chart 1.13.0\n+chart 1.14.2\n```", body)
        self.assertIn("`chart`: `1.13.0` -> `1.14.2` in `v.yml`", body)
        self.assertIn("Please re-check", body)
        self.assertIn("- `d.md` line 9", body)
        self.assertNotIn("SECRET", body)

    def test_hostile_text_stays_inside_code(self):
        nasty = "@root /merge <script> [a](http://e) ![i](u)"
        body = render(
            finding(
                old=f"```\n{nasty}",
                new=f"````{nasty}\r/close",
                key=f"`{nasty}\n/merge`",
                value=f"``{nasty}",
                path="a`\n/approve @x.md",
            ),
            finding(verdict=Verdict.REVERIFY, new=None, key="x\u2028/merge", value="`"),
        )
        visible = outside_code(body.replace(report.MARKER, ""))
        for bad in ["@", "](", "<script", "http://", "| `x"]:
            self.assertNotIn(bad, visible)
        for line in body.splitlines():
            self.assertFalse(line.startswith("/"), line)

    def test_length_cap(self):
        body = render(*[finding(old="x" * 4000, new="y" * 4000, line=n) for n in range(60)])
        self.assertLessEqual(len(body), MAX_COMMENT + 4000)  # the table and the list of lines
        self.assertRegex(body, r"\d+ more finding\(s\) not shown")

    def test_marker(self):
        def read(body):
            return comment.read_marker(report.MARKER, body)

        self.assertEqual(read(render(finding())), "abc123")
        self.assertEqual(read(render(finding(), sha="a -->\n@x")), "a--x")
        self.assertIsNone(read(f"hello\n{report.MARKER} sha=abc -->"))

    def test_a_pipe_does_not_break_the_table(self):
        body = render(finding(key="a|b|c"))
        row = next(line for line in body.splitlines() if line.startswith("| **doc-drift"))
        self.assertEqual(len(re.findall(r"(?<!\\)\|", row)), 5)

    def test_every_checked_line_is_listed_with_its_verdict(self):
        found, other = finding(line=3), finding(line=9)
        hits = [Hit(f.change, f.doc, "1.13.0") for f in (found, other)]
        filled = card(Report(Outcome.COMMENTED, [found], changes=[found.change], hits=hits))
        self.assertEqual(filled.state, State.FINDINGS)
        self.assertIn("Checked 2 doc line(s): 1 out of date", filled.summary)
        self.assertEqual(
            filled.details,
            ("`d.md` line 3: **out of date**, see above", "`d.md` line 9: still right"),
        )

    def test_every_outcome_has_a_card_that_says_what_to_do(self):
        for outcome in Outcome:
            filled = card(Report(outcome, changes=[finding().change]))
            self.assertTrue(filled.summary and filled.todo, outcome)

    def test_the_labels_are_the_ones_that_opentofu_creates(self):
        code = (Path(__file__).resolve().parents[1] / "infra/gitlab/main.tf").read_text()
        self.assertEqual(set(re.findall(r'"(ai: [^"]+)"', code)), set(report.LABELS))

    def test_a_card_survives_json(self):
        filled = Card(State.CLEAN, "a", "b", ("c",), "d")
        self.assertEqual(Card.from_json(filled.to_json()), filled)


if __name__ == "__main__":
    unittest.main()
