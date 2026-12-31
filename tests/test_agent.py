import json
import unittest

from fakes import ANSWERS, FakeClient, call, submit

from doc_drift_agent.agent import BATCH_SIZE, AgentError, _verdict, run_agent
from doc_drift_agent.docs import DocStore, find_hits
from doc_drift_agent.llm import AssistantMessage
from doc_drift_agent.models import Change, ChangeKind, Hit, MergeRequest, Verdict

CHANGE = Change(ChangeKind.VALUE_CHANGED, "v.yml", "chart_version", "1.13.0", "1.14.2")
STALE = {"hit": 1, "reason": "now", "verdict": "stale"}
TWO = {"d.md": "a 1.13.0\n\nb 1.13.0\n"}


def run(client, docs=None, max_steps=4, title="t"):
    docs = docs or {"d.md": "# V\n\nChart is 1.13.0\n"}
    mr = MergeRequest(title, "d" * 5000, "sha", (), docs)
    store = DocStore(docs)
    return run_agent(mr, [CHANGE], find_hits([CHANGE], store), store, client, max_steps)


class AgentTest(unittest.TestCase):
    def test_hit_finding_takes_path_and_quote_from_code(self):
        result = run(FakeClient(submit(STALE)))
        finding = result.findings[0]
        self.assertEqual((finding.doc.line, finding.doc.text), (3, "Chart is 1.13.0"))
        self.assertEqual((finding.verdict, result.steps, result.undecided), (Verdict.STALE, 1, 0))

    def test_prompt_is_delimited_and_truncated(self):
        client = FakeClient(submit(STALE))
        run(client, title="x" * 9000)
        task = client.requests[0][0][1]["content"]
        self.assertTrue(task.startswith("<<DATA-"))
        self.assertIn("> 3: Chart is 1.13.0", task)
        self.assertLess(len(task), 1500)

    def test_tools_and_errors_are_returned_to_the_model(self):
        client = FakeClient(
            call("search_docs", {"query": "Chart"}),
            call("read_file", {"path": "d.md", "start_line": 1}),
            call("read_file", {"path": "/etc/passwd", "start_line": 1}),
            call("rm", {}),
            call("submit", "{not json"),
            AssistantMessage("I think it is fine"),
            submit(STALE),
        )
        result = run(client, max_steps=8)
        self.assertEqual(result.steps, 7)
        seen = [request[0][-1]["content"] for request in client.requests[1:]]
        for text, expected in zip(
            seen,
            [
                "d.md:3: Chart is 1.13.0",
                "1: # V",
                "no such document",
                "unknown tool",
                "not valid JSON",
                "tool call",
            ],
            strict=True,
        ):
            self.assertIn(expected, text)

    def test_missing_decisions_are_asked_for(self):
        second = {"hit": 2, "reason": "r", "verdict": "historical"}
        client = FakeClient(submit(STALE), submit(second))
        result = run(client, TWO)
        self.assertIn("hit ids [2]", client.last_message())
        self.assertEqual([f.verdict for f in result.findings], ["stale", "historical"])

    def test_last_step_forces_submit_and_reports_undecided(self):
        client = FakeClient(submit(STALE, "junk"), submit())
        result = run(client, TWO, max_steps=2)
        self.assertEqual(client.requests[-1][1]["function"]["name"], "submit")
        self.assertEqual((len(result.findings), result.undecided), (1, 1))

    def test_out_of_steps(self):
        with self.assertRaises(AgentError):
            run(FakeClient(*[AssistantMessage("no")] * 2), max_steps=2)
        with self.assertRaises(AgentError):
            run(FakeClient(call("submit", "{")), max_steps=1)

    def test_extra_line_and_findings_as_a_string(self):
        extra = {"path": "d.md", "line": "1", "quote": "# V", **ANSWERS["reverify"]}
        client = FakeClient(
            call("submit", {"findings": json.dumps([{"hit": 1, **ANSWERS["stale"]}, extra])})
        )
        self.assertEqual(len(run(client).findings), 2)

    def test_batches(self):
        docs = {"d.md": "v 1.13.0\n\n" * (BATCH_SIZE + 1)}
        full = [{"hit": i, "reason": "r", "verdict": "stale"} for i in range(1, BATCH_SIZE + 1)]
        client = FakeClient(submit(*full), submit(STALE))
        result = run(client, docs)
        self.assertEqual((len(result.findings), result.steps), (BATCH_SIZE + 1, 2))
        self.assertEqual(len(client.requests[1][0]), 2)

    def test_a_shown_line_named_by_path_and_line_counts_as_its_hit(self):
        client = FakeClient(submit({"path": "d.md", "line": 3, "reason": "r", "verdict": "stale"}))
        result = run(client)
        self.assertEqual((result.steps, result.undecided), (1, 0))
        self.assertEqual(result.findings[0].doc.text, "Chart is 1.13.0")

    def test_repeating_the_same_partial_answer_ends_the_loop(self):
        result = run(FakeClient(submit(STALE), submit(STALE)), TWO, max_steps=8)
        self.assertEqual((result.steps, result.undecided), (2, 1))

    def test_replacement_loses_the_neighbour_lines(self):
        docs = {"d.md": "The chart version\nis the old one, and\nnobody minds.\n"}
        store = DocStore(docs)
        hits = [Hit(CHANGE, store.line("d.md", 2), "x")]
        text = "The chart version is 1.14.2, and nobody minds."
        client = FakeClient(submit({**STALE, "replacement": text}))
        mr = MergeRequest("t", "d", "sha", (), docs)
        result = run_agent(mr, [CHANGE], hits, store, client, 4)
        self.assertEqual(result.findings[0].replacement, "is 1.14.2, and")
        self.assertIn("needs replacement", client.requests[0][0][1]["content"])

    def test_answers_become_a_verdict(self):
        removed = Change(ChangeKind.KEY_REMOVED, "v.yml", "chart_version", "1.13.0")
        text = "In May we moved to 1.13.0"
        cases = [
            (CHANGE, {}, Verdict.STALE),
            (CHANGE, {"same_setting": False}, Verdict.HISTORICAL),
            (CHANGE, {"says": "support"}, Verdict.REVERIFY),
            (CHANGE, {"says": "neither"}, Verdict.HISTORICAL),
            (removed, {"says": "neither"}, Verdict.STALE),
            (CHANGE, {"past_words": "in may we moved"}, Verdict.HISTORICAL),
            (CHANGE, {"past_words": "last year"}, Verdict.STALE),  # not in the line
            (CHANGE, {"past_words": "1.13.0"}, Verdict.STALE),  # proves nothing
            (CHANGE, {"says": "perhaps"}, None),
        ]
        for change, answers, verdict in cases:
            with self.subTest(answers=answers):
                self.assertEqual(_verdict({**ANSWERS["stale"], **answers}, change, text), verdict)


if __name__ == "__main__":
    unittest.main()
