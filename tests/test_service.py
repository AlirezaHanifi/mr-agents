import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from doc_drift_agent import service
from doc_drift_agent.gitlab import GitLabError
from doc_drift_agent.models import (
    Change,
    ChangeKind,
    DocLine,
    FileDiff,
    Finding,
    Outcome,
    Rejection,
    Report,
    Verdict,
)
from doc_drift_agent.render import MARKER, render_comment, render_resolved

BOT, STRANGER = 42, 7


def drift(new: str = "1.14.2") -> Report:
    change = Change(ChangeKind.VALUE_CHANGED, "hosts.yml", "longhorn_version", "1.13.0", new)
    line = DocLine("docs/facts.md", 3, "| Longhorn | 1.13.0 |")
    finding = Finding(change, line, Verdict.STALE, f"| Longhorn | {new} |", "model says so")
    return Report(
        Outcome.COMMENTED,
        findings=[finding],
        rejected=[Rejection(finding, "not_in_doc")],
        changes=[change],
        steps=2,
        seconds=1.5,
    )


class FakeGitLab:
    def __init__(self) -> None:
        self.merge_requests = [self.mr(1, "a" * 40)]
        self.comments: dict[int, list[dict]] = {}
        self.writes: list[str] = []
        self.broken: set[int] = set()

    @staticmethod
    def mr(iid: int, sha: str) -> dict:
        return {"iid": iid, "sha": sha, "title": "bump", "description": None}

    def open_merge_requests(self):
        return self.merge_requests

    def mr_diffs(self, iid):
        if iid in self.broken:
            raise GitLabError("GET diffs: HTTP 500", 500)
        return (FileDiff("hosts.yml", "@@"),), []

    def markdown_files(self, sha):
        return {"docs/facts.md": "x"}

    def notes(self, iid):
        return self.comments.get(iid, [])

    def add(self, iid, author, body):
        note = {"id": 100 + len(self.writes), "author": {"id": author}, "body": body}
        self.comments.setdefault(iid, []).append(note)

    def create_note(self, iid, body):
        self.writes.append("create")
        self.add(iid, BOT, body)

    def update_note(self, iid, note_id, body):
        self.writes.append("update")
        next(n for n in self.comments[iid] if n["id"] == note_id)["body"] = body


class ServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.gitlab = FakeGitLab()
        self.analyze = mock.patch.object(service, "analyze", return_value=drift()).start()
        self.addCleanup(mock.patch.stopall)
        quiet = contextlib.redirect_stdout(io.StringIO())
        self.output = quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def service(self) -> service.Service:
        return service.Service(
            gitlab=self.gitlab,
            client=None,
            project="platform/demo-cluster",
            bot_id=BOT,
            data_dir=self.data,
            model="test-model",
            max_steps=8,
        )

    def push(self, sha: str, report: Report) -> None:
        self.gitlab.merge_requests = [self.gitlab.mr(1, sha)]
        self.analyze.return_value = report
        self.service().poll()  # a new Service: the state comes from disk

    def runs(self) -> list[dict]:
        lines = (self.data / "runs.jsonl").read_text().splitlines()
        return [json.loads(line) for line in lines]

    def test_one_comment_and_nothing_on_a_rerun(self) -> None:
        self.service().poll()
        self.service().poll()
        self.assertEqual(self.gitlab.writes, ["create"])
        self.assertEqual(self.analyze.call_count, 1)
        run = self.runs()[0]
        self.assertEqual(
            (run["outcome"], run["model"], run["steps"]), ("commented", "test-model", 2)
        )
        self.assertEqual(run["findings"][0]["reason"], "model says so")
        self.assertEqual(run["rejections"][0]["rule"], "not_in_doc")

    def test_new_commit_updates_the_same_comment_then_resolves_it(self) -> None:
        self.push("a" * 40, drift())
        self.push("b" * 40, drift("1.15.0"))
        self.assertEqual(self.gitlab.writes, ["create", "update"])
        self.assertEqual(
            self.gitlab.comments[1][0]["body"], render_comment(drift("1.15.0"), "b" * 40)
        )
        self.push("c" * 40, Report(Outcome.NO_DOC_MENTIONS))
        self.assertEqual(self.gitlab.comments[1][0]["body"], render_resolved("c" * 40))
        self.push("d" * 40, Report(Outcome.NO_DRIFT))
        self.assertEqual(self.gitlab.writes, ["create", "update", "update"])
        self.push("e" * 40, drift())
        self.assertEqual(len(self.gitlab.comments[1]), 1)

    def test_silence_without_a_comment_and_after_a_rejected_run(self) -> None:
        self.push("a" * 40, Report(Outcome.NO_DRIFT))
        self.assertEqual(self.gitlab.writes, [])
        self.push("b" * 40, drift())
        self.push("c" * 40, Report(Outcome.VALIDATION_FAILED))
        self.assertEqual(self.gitlab.writes, ["create"])

    def test_a_marker_posted_by_someone_else_is_ignored(self) -> None:
        self.gitlab.add(1, STRANGER, f"{MARKER}\nmine now")
        self.service().poll()
        self.assertEqual(self.gitlab.writes, ["create"])
        self.assertEqual(self.gitlab.comments[1][0]["body"], f"{MARKER}\nmine now")

    def test_an_existing_comment_is_reused_when_the_state_is_lost(self) -> None:
        self.service().poll()
        (self.data / "state.json").unlink()
        self.service().poll()
        self.assertEqual(self.gitlab.writes, ["create"])

    def test_model_errors_are_retried_three_times(self) -> None:
        self.analyze.return_value = Report(Outcome.MODEL_ERROR, error="timeout")
        for _ in range(6):
            self.service().poll()
        self.assertEqual(self.analyze.call_count, 1 + service.MAX_RETRIES)
        self.assertEqual([r["final"] for r in self.runs()], [False, False, False, True])
        self.assertEqual(self.gitlab.writes, [])

    def test_one_failing_mr_does_not_stop_the_others(self) -> None:
        self.gitlab.merge_requests = [self.gitlab.mr(1, "a" * 40), self.gitlab.mr(2, "b" * 40)]
        self.gitlab.broken = {1}
        self.assertFalse(self.service().poll())
        self.assertEqual([r["outcome"] for r in self.runs()], ["error", "commented"])
        self.assertIn(2, self.gitlab.comments)

    def test_an_mr_without_a_prepared_diff_waits(self) -> None:
        self.gitlab.merge_requests[0]["prepared_at"] = None
        self.service().poll()
        self.analyze.assert_not_called()


if __name__ == "__main__":
    unittest.main()
