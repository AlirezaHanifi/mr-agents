import re
import unittest

from doc_drift_agent.models import Change, ChangeKind, DocLine, Finding, Outcome, Report, Verdict
from doc_drift_agent.render import MARKER, MAX_COMMENT, read_marker, render_comment, render_resolved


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


def render(*findings, sha="abc123"):
    return render_comment(Report(Outcome.COMMENTED, list(findings)), sha)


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
        self.assertTrue(body.startswith(MARKER))
        self.assertIn("\nnit: ", body)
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
        visible = outside_code(body.replace(MARKER, ""))
        for bad in ["@", "](", "<script", "http://"]:
            self.assertNotIn(bad, visible)
        for line in body.splitlines():
            self.assertFalse(line.startswith("/"), line)

    def test_length_cap(self):
        body = render(*[finding(old="x" * 4000, new="y" * 4000, line=n) for n in range(60)])
        self.assertLessEqual(len(body), MAX_COMMENT)
        self.assertRegex(body, r"\d+ more finding\(s\) not shown")

    def test_marker(self):
        self.assertEqual(read_marker(render(finding())), "abc123")
        self.assertEqual(read_marker(render_resolved("f00")), "f00")
        self.assertEqual(read_marker(render(finding(), sha="a -->\n@x")), "a--x")
        self.assertIsNone(read_marker("hello\n<!-- doc-drift-agent sha=abc -->"))


if __name__ == "__main__":
    unittest.main()
