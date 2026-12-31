"""Everything the agents write to GitLab: the report, a label and threads in the code."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import report
from .comment import marker, read_marker
from .gitlab import GitLabClient, GitLabError
from .joblog import say
from .report import Card

THREAD_MARKER = "<!-- ai-agents-thread"


@dataclass(frozen=True)
class Thread:
    """A question at one line of the diff. The author answers it or resolves it."""

    key: str  # stays the same while the problem does
    path: str
    line: int
    old_line: int | None  # set for a line that the merge request did not change
    body: str


@dataclass
class Publisher:
    gitlab: GitLabClient
    bot_id: int
    model: str
    purposes: Mapping[str, str]  # agent name -> what it is for
    logs: Mapping[str, str]  # agent name -> address of its job log

    def show(self, info: Mapping[str, Any], cards: Mapping[str, Card]) -> str:
        """Create or update the report. Returns what was done."""
        iid = info["iid"]
        body = report.render(cards, self.purposes, info["sha"], self.model, self.logs)
        for note in self.gitlab.notes(iid):
            # The marker alone is not enough: anyone can paste it into their own comment.
            if note["author"]["id"] == self.bot_id and read_marker(report.MARKER, note["body"]):
                self.gitlab.update_note(iid, note["id"], body)
                return "updated"
        self.gitlab.create_note(iid, body)
        return "created"

    def label(self, info: Mapping[str, Any], cards: Mapping[str, Card]) -> None:
        wanted = report.label(cards)
        current = set(info.get("labels", []))
        remove = [name for name in report.LABELS if name in current and name != wanted]
        if wanted not in current or remove:
            self._optional(
                "label", lambda: self.gitlab.set_labels(info["iid"], add=[wanted], remove=remove)
            )

    def threads(
        self, info: Mapping[str, Any], wanted: Sequence[Thread], resolve: bool = True
    ) -> None:
        """Open a thread for each new problem and resolve those whose problem is gone.

        A thread that a person resolved is left alone, also when the code is still there.
        """
        iid = info["iid"]
        mine: dict[str, Mapping[str, Any]] = {}
        for discussion in self.gitlab.discussions(iid):
            first = discussion["notes"][0]
            key = read_marker(THREAD_MARKER, first["body"])
            if key and first["author"]["id"] == self.bot_id:
                mine[key] = discussion
        new = [thread for thread in wanted if thread.key not in mine]
        if new:
            refs = info["diff_refs"]
            for thread in new:
                body = f"{marker(THREAD_MARKER, thread.key)}\n{thread.body}"
                try:
                    self.gitlab.create_thread(
                        iid, body, refs, thread.path, thread.line, thread.old_line
                    )
                except GitLabError as error:
                    if error.status != 400:
                        raise
                    say(f" GitLab refused a thread at {thread.path!r}:{thread.line}")
        kept = {thread.key for thread in wanted}
        for key, discussion in mine.items():
            if resolve and key not in kept and not discussion["notes"][0].get("resolved"):
                self._optional(
                    "resolving threads",
                    lambda found=discussion: self.gitlab.resolve_thread(iid, found["id"]),
                )

    def _optional(self, what: str, call: Callable[[], Any]) -> None:
        """The report carries everything; with a Reporter token the rest is left out."""
        try:
            call()
        except GitLabError as error:
            if error.status not in (400, 403):
                raise
            hint = ": the token needs the Developer role" if error.status == 403 else ""
            say(f"no {what} ({error}){hint}")
