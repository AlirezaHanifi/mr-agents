import unittest

from fakes import FakeClient, submit

from doc_drift_agent.baseline import analyze_baseline
from doc_drift_agent.llm import AssistantMessage, LLMError
from doc_drift_agent.models import FileDiff, MergeRequest, Outcome, Verdict
from doc_drift_agent.pipeline import analyze

DIFF = FileDiff("v.yml", "@@ -1 +1 @@\n-chart_version: 1.13.0\n+chart_version: 1.14.2\n")


def mr(doc="Chart 1.13.0\n", diff=DIFF, **docs):
    return MergeRequest("t", "d", "sha", (diff,), {"d.md": doc, **docs})


def answer(verdict):
    return submit({"hit": 1, "reason": "r", "verdict": verdict})


class PipelineTest(unittest.TestCase):
    def test_every_outcome(self):
        other = FileDiff("main.go", "@@ -1 +1 @@\n-a\n+b\n")
        cases = [
            (Outcome.COMMENTED, mr(), [answer("stale")]),
            (Outcome.NO_CONFIG_CHANGE, mr(diff=other), []),
            (Outcome.NO_DOC_MENTIONS, mr("nothing\n"), []),
            (Outcome.NO_DRIFT, mr(), [answer("historical")]),
            (Outcome.VALIDATION_FAILED, mr("chart version is old\n"), [answer("stale")]),
            (Outcome.MODEL_ERROR, mr(), [LLMError("HTTP 500: boom")]),
            (Outcome.MODEL_ERROR, mr(), [AssistantMessage("no")] * 2),
        ]
        for outcome, request, replies in cases:
            with self.subTest(outcome=outcome):
                report = analyze(request, FakeClient(*replies), 2)
                self.assertEqual(report.outcome, outcome)
                self.assertEqual(report.steps, len(replies))
        report = analyze(mr(), FakeClient(), 2, max_changed_lines=1)
        self.assertEqual(report.outcome, Outcome.DIFF_TOO_LARGE)

    def test_error_text(self):
        report = analyze(mr(), FakeClient(LLMError("HTTP 500: boom")), 2)
        self.assertEqual((report.error, report.steps), ("HTTP 500: boom", 1))

    def test_unanswered_line_is_not_silence(self):
        two = mr("Chart 1.13.0\n\nAlso chart 1.13.0\n")
        report = analyze(two, FakeClient(answer("historical"), answer("historical")), 2)
        self.assertEqual(report.outcome, Outcome.MODEL_ERROR)
        self.assertEqual(report.error, "no verdict for 1 doc lines")


class BaselineTest(unittest.TestCase):
    def test_replaces_every_literal_line_outside_history(self):
        report = analyze_baseline(mr("a 1.13.0\nb 11.13.0\n", **{"CHANGELOG.md": "1.13.0"}))
        self.assertEqual([f.replacement for f in report.findings], ["a 1.14.2"])
        self.assertEqual((report.outcome, report.steps), (Outcome.COMMENTED, 0))

    def test_removed_key(self):
        diff = FileDiff("v.yml", "@@ -1 +0,0 @@\n-legacy_flag: abc\n")
        report = analyze_baseline(mr("Set legacy_flag.\n", diff))
        self.assertEqual(report.findings[0].verdict, Verdict.REVERIFY)


if __name__ == "__main__":
    unittest.main()
