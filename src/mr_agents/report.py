"""The one report comment that every merge request gets, also when there is nothing to say.

Each agent fills in a card: what it looked at, what came out and what the reader should do.
Cards hold finished Markdown. Text from a merge request must pass `comment.code` first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from . import comment

MARKER = "<!-- ai-agents-report"
MAX_DETAILS = 40


class State(StrEnum):
    FINDINGS = "findings"
    CLEAN = "clean"
    NOT_RELEVANT = "not_relevant"  # nothing in this merge request concerns the agent
    UNCLEAR = "unclear"  # it looked, but a person has to decide
    FAILED = "failed"


ICONS = {
    State.FINDINGS: "💬 needs a look",
    State.CLEAN: "✅ nothing found",
    State.NOT_RELEVANT: "➖ not relevant",
    State.UNCLEAR: "⚠️ not fully checked",
    State.FAILED: "❌ did not run",
}
TODO = (State.FINDINGS, State.UNCLEAR)
NOTHING = "Nothing."


@dataclass(frozen=True)
class Card:
    state: State
    summary: str = ""  # one plain sentence: what was checked and what came out
    todo: str = NOTHING
    details: tuple[str, ...] = ()  # one line per thing that was looked at
    body: str = ""  # findings in full

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Card:
        return cls(
            state=State(data["state"]),
            summary=data["summary"],
            todo=data["todo"],
            details=tuple(data["details"]),
            body=data["body"],
        )


def render(
    cards: Mapping[str, Card],
    purposes: Mapping[str, str],
    sha: str,
    model: str,
    logs: Mapping[str, str],
) -> str:
    rows = [
        f"| **{name}**<br>{purposes[name]} | {ICONS[card.state]}{_log(logs.get(name))} "
        f"| {_cell(card.summary)} | {_cell(card.todo)} |"
        for name, card in cards.items()
    ]
    parts = [
        comment.marker(MARKER, sha),
        f"### {_headline(cards)}",
        "\n".join(
            [
                "| Agent | Result | What it did | What you should do |",
                "| --- | --- | --- | --- |",
                *rows,
            ]
        ),
    ]
    for name, card in cards.items():
        if card.body:
            parts += [f"#### {name}", card.body.strip()]
    for name, card in cards.items():
        if card.details:
            parts.append(_details(name, card.details))
    parts.append(
        f"<sub>Commit {comment.code(sha[:8])}, model {comment.code(model)}. This comment is "
        "updated after every commit. The agents only advise: they never approve, push or "
        "merge.</sub>"
    )
    return "\n\n".join(parts) + "\n"


def _log(url: str | None) -> str:
    return f"<br>[job log]({url})" if url else ""


def _cell(text: str) -> str:
    """A bar ends a table cell, even inside inline code."""
    return text.replace("|", "\\|")


def _headline(cards: Mapping[str, Card]) -> str:
    states = [card.state for card in cards.values()]
    if any(state in TODO for state in states):
        return "AI agents: please have a look"
    if State.FAILED in states:
        return "AI agents: not everything could be checked"
    return "AI agents: nothing to do"


def _details(name: str, lines: tuple[str, ...]) -> str:
    shown = [f"- {line}" for line in lines[:MAX_DETAILS]]
    if len(lines) > MAX_DETAILS:
        shown.append(f"- and {len(lines) - MAX_DETAILS} more")
    listing = "\n".join(shown)
    return (
        f"<details><summary>Everything {name} looked at ({len(lines)})</summary>\n\n"
        f"{listing}\n\n</details>"
    )


# Colours and descriptions are in infra/gitlab/main.tf.
LABELS = ("ai: please look", "ai: nothing to do", "ai: failed")


def label(cards: Mapping[str, Card]) -> str:
    """One label for the merge request list."""
    states = [card.state for card in cards.values()]
    if any(state in TODO for state in states):
        return "ai: please look"
    return "ai: failed" if State.FAILED in states else "ai: nothing to do"
