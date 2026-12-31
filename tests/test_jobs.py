import contextlib
import io
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from mr_agents import checkout, jobs, registry, report
from mr_agents.code_review.agent import Issue, ReviewReport
from mr_agents.config import ConfigError, GitLabSettings, LLMSettings, MergeRequestSettings
from mr_agents.gitlab import GitLabError
from mr_agents.joblog import LoggedClient
from mr_agents.llm import AssistantMessage, LLMError, ToolCall
from mr_agents.models import (
    Change,
    ChangeKind,
    DocLine,
    FileDiff,
    Finding,
    Outcome,
    Report,
    Verdict,
)

BOT, STRANGER = 42, 7
ROOT = Path(__file__).resolve().parents[1]
SQL_ISSUE = Issue("app/a.py", 3, "sql-text", "outside", key="k1")


def drift() -> Report:
    change = Change(ChangeKind.VALUE_CHANGED, "hosts.yml", "longhorn_version", "1.13.0", "1.14.2")
    line = DocLine("docs/facts.md", 3, "| Longhorn | 1.13.0 |")
    finding = Finding(change, line, Verdict.STALE, "| Longhorn | 1.14.2 |", "model says so")
    return Report(Outcome.COMMENTED, findings=[finding], changes=[change], steps=2)


def review(*issues) -> ReviewReport:
    return ReviewReport(Outcome.COMMENTED if issues else Outcome.NO_ISSUES, list(issues))


class FakeGitLab:
    def __init__(self) -> None:
        self.sha = "a" * 40
        self.comments: list[dict] = []
        self.current: list[str] = []
        self.opened: list[dict] = []
        self.denied = False

    def current_user(self):
        return {"id": BOT}

    def merge_request(self, iid):
        refs = {"base_sha": "b", "start_sha": "b", "head_sha": self.sha}
        url = f"http://gitlab/mr/{iid}"
        labels = list(self.current)
        return {"iid": iid, "sha": self.sha, "diff_refs": refs, "web_url": url, "labels": labels}

    def pipeline_jobs(self, pipeline_id):
        return [{"name": "doc-drift", "web_url": "http://gitlab/jobs/1"}]

    def notes(self, iid):
        return self.comments

    def add(self, author, body):
        note = {"id": 100 + len(self.comments), "author": {"id": author}, "body": body}
        self.comments.append(note)
        return note

    def create_note(self, iid, body):
        return self.add(BOT, body)

    def update_note(self, iid, note_id, body):
        next(n for n in self.comments if n["id"] == note_id)["body"] = body

    def set_labels(self, iid, add, remove):
        if self.denied:
            raise GitLabError("HTTP 403", 403)
        self.current = [name for name in self.current if name not in remove] + add

    def discussions(self, iid):
        return self.opened

    def create_thread(self, iid, body, refs, path, line, old_line):
        note = {"body": body, "author": {"id": BOT}, "resolved": False}
        self.opened.append({"id": f"d{len(self.opened)}", "notes": [note], "at": (path, line)})

    def resolve_thread(self, iid, discussion_id):
        next(d for d in self.opened if d["id"] == discussion_id)["notes"][0]["resolved"] = True


class PipelineTest(unittest.TestCase):
    """Both agent jobs and the report job of one pipeline, with scripted agents."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.gitlab = FakeGitLab()
        self.docs = mock.Mock(return_value=drift())
        self.code = mock.Mock(return_value=review())
        self.agents = (
            replace(registry.AGENTS["doc-drift"], analyze=self.docs),
            replace(registry.AGENTS["code-review"], analyze=self.code),
        )
        for name, value in (("diffs", (FileDiff("hosts.yml", "@@"),)), ("markdown_files", {})):
            patch = mock.patch.object(checkout, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        quiet = contextlib.redirect_stdout(io.StringIO())
        self.output = quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def settings(self, sha: str) -> MergeRequestSettings:
        return MergeRequestSettings(1, "bump", "", sha * 40, "0" * 40, 5)

    def agent_jobs(self, sha: str = "a") -> list[int]:
        llm = LLMSettings("http://llm", "test-model", "", 1, 8)
        mr = self.settings(sha)
        return [jobs.run_agent(a, mr, llm, self.root, mock.Mock()) for a in self.agents]

    def report_job(self, sha: str = "a") -> None:
        code = jobs.run_report(self.agents, self.settings(sha), self.gitlab, self.root, "m")
        self.assertEqual(code, 0)

    def push(self, sha: str) -> None:
        self.gitlab.sha = sha * 40
        self.agent_jobs(sha)
        self.report_job(sha)

    def report(self) -> str:
        (note,) = [n for n in self.gitlab.comments if n["author"]["id"] == BOT]
        return note["body"]

    def test_the_report_shows_every_agent_and_links_its_log(self) -> None:
        self.push("a")
        body = self.report()
        self.assertIn("| **doc-drift**<br>docs that a config change makes wrong | 💬", body)
        self.assertIn("[job log](http://gitlab/jobs/1)", body)
        self.assertIn("✅ nothing found", body)
        self.assertIn("longhorn_version", body)
        self.assertNotIn("model says so", body)
        self.assertEqual(self.gitlab.current, ["ai: please look"])

    def test_an_mr_without_any_finding_still_says_so(self) -> None:
        self.docs.return_value = Report(Outcome.NO_CONFIG_CHANGE)
        self.code.return_value = ReviewReport(Outcome.NOTHING_TO_REVIEW)
        self.push("a")
        self.assertIn("### AI agents: nothing to do", self.report())
        self.assertEqual(self.report().count("➖ not relevant"), 2)
        self.assertEqual(self.gitlab.current, ["ai: nothing to do"])

    def test_a_new_commit_updates_the_same_report_and_label(self) -> None:
        self.push("a")
        self.docs.return_value = Report(Outcome.NO_DRIFT)
        self.push("b")
        self.assertIn("`bbbbbbbb`", self.report())
        self.assertEqual(self.gitlab.current, ["ai: nothing to do"])

    def test_an_old_pipeline_does_not_overwrite_a_newer_report(self) -> None:
        self.agent_jobs("a")
        self.gitlab.sha = "b" * 40
        self.report_job("a")
        self.assertEqual(self.gitlab.comments, [])

    def test_a_report_posted_by_someone_else_is_ignored(self) -> None:
        fake = f"{report.MARKER} sha=abc -->"
        self.gitlab.add(STRANGER, fake)
        self.push("a")
        self.assertEqual(self.gitlab.comments[0]["body"], fake)
        self.assertIn("doc-drift", self.report())

    def test_threads_open_once_and_resolve_when_the_problem_is_gone(self) -> None:
        self.code.return_value = review(SQL_ISSUE)
        self.push("a")
        self.push("b")
        self.assertEqual([d["at"] for d in self.gitlab.opened], [("app/a.py", 3)])
        self.assertFalse(self.gitlab.opened[0]["notes"][0]["resolved"])
        self.code.return_value = ReviewReport(Outcome.MODEL_ERROR)
        self.push("c")
        self.assertFalse(self.gitlab.opened[0]["notes"][0]["resolved"], "a failure proves nothing")
        self.code.return_value = review()
        self.push("d")
        self.assertTrue(self.gitlab.opened[0]["notes"][0]["resolved"])

    def test_a_thread_that_a_person_resolved_stays_resolved(self) -> None:
        self.code.return_value = review(SQL_ISSUE)
        self.push("a")
        self.gitlab.opened[0]["notes"][0]["resolved"] = True
        self.push("b")
        self.assertEqual(len(self.gitlab.opened), 1)

    def test_a_failed_agent_is_visible_and_fails_only_its_own_job(self) -> None:
        self.docs.side_effect = RuntimeError("boom")
        self.code.return_value = ReviewReport(Outcome.MODEL_ERROR, error="server detail")
        self.assertEqual(self.agent_jobs(), [1, 1])
        self.code.return_value = review()
        self.assertEqual(self.agent_jobs(), [1, 0])
        self.report_job()
        self.assertIn("❌ did not run", self.report())
        self.assertIn("✅ nothing found", self.report())
        self.assertNotIn("boom", self.report())
        self.assertIn("server detail", self.output.getvalue())
        self.assertEqual(self.gitlab.current, ["ai: failed"])

    def test_a_missing_or_broken_result_does_not_look_like_a_good_one(self) -> None:
        self.agent_jobs()
        (self.root / "ai-result/doc-drift.json").unlink()
        (self.root / "ai-result/code-review.json").write_text('{"sha": "a"}')
        self.report_job()
        self.assertEqual(self.report().count("❌"), 2)

    def test_a_reporter_token_still_gives_the_report(self) -> None:
        self.gitlab.denied = True
        self.push("a")
        self.assertIn("💬", self.report())
        self.assertIn("needs the Developer role", self.output.getvalue())


class LogTest(unittest.TestCase):
    def test_the_log_shows_each_message_once_and_no_forged_section(self) -> None:
        reply = AssistantMessage("", (ToolCall("1", "answer", '{"answer": "fixed"}'),))
        client = LoggedClient(mock.Mock(chat=mock.Mock(side_effect=[reply, LLMError("down")])))
        first = {"role": "user", "content": "evil \x1b[0Ksection_end:1:ask_1\r"}
        with contextlib.redirect_stdout(io.StringIO()) as output:
            client.chat([first], [])
            with self.assertRaises(LLMError):
                client.chat([first, {"role": "user", "content": "second"}], [])
        text = output.getvalue()
        self.assertEqual(text.count("evil"), 1)
        self.assertEqual(text.count("\x1b[0Ksection_end"), 2)
        self.assertIn('answer({"answer": "fixed"})', text)
        self.assertIn("down", text)


class SettingsTest(unittest.TestCase):
    def test_what_gitlab_sets(self) -> None:
        env = {
            "CI_MERGE_REQUEST_IID": "3",
            "CI_MERGE_REQUEST_DIFF_BASE_SHA": "b",
            "CI_COMMIT_SHA": "h",
            "CI_PIPELINE_ID": "9",
        }
        self.assertEqual(MergeRequestSettings.from_env(env).pipeline_id, 9)
        with self.assertRaisesRegex(ConfigError, "AI_AGENTS_TOKEN"):
            GitLabSettings.from_env({"CI_SERVER_URL": "http://a", "CI_PROJECT_PATH": "a/b"})

    def test_the_pipeline_has_one_job_per_agent(self) -> None:
        text = (ROOT / "ci/merge-request-agents.yml").read_text("utf-8")
        self.assertEqual(re.findall(r"script: mr-agents agent (\S+)", text), list(registry.AGENTS))
        names = " ".join(registry.AGENTS)
        self.assertIn(f"script: mr-agents report {names}\n", text)
        self.assertIn(f"needs: [{', '.join(registry.AGENTS)}]", text)

    def test_unknown_agent(self) -> None:
        with self.assertRaises(ConfigError):
            registry.select(["nope"])

    def test_labels_are_the_ones_in_the_gitlab_setup(self) -> None:
        text = (ROOT / "infra/gitlab/main.tf").read_text("utf-8")
        self.assertEqual(set(re.findall(r'"(ai: [^"]+)"\s+= \{', text)), set(report.LABELS))


if __name__ == "__main__":
    unittest.main()
