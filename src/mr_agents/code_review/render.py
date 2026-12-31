"""What the code review shows: places and fixed texts, never code or model text."""

from __future__ import annotations

from ..comment import code
from ..models import Outcome
from ..publish import Thread
from ..report import Card, State
from .agent import Issue, ReviewReport
from .rules import RULES

_WORDS = {
    ("swallowed-error", "nothing"): "an ignored error, harmless here",
    ("sensitive-log", "ordinary"): "a log line without sensitive values",
    ("sql-text", "fixed"): "SQL built from fixed parts only",
    ("hardcoded-secret", "placeholder"): "a placeholder, not a real secret",
    ("hardcoded-secret", "other"): "the name sounds like a secret, the value is none",
}


def card(report: ReviewReport) -> Card:
    if report.outcome is Outcome.DIFF_TOO_LARGE and not report.cleared:
        return Card(State.UNCLEAR, "The change is too large for this agent.", "Review it as usual.")
    if report.outcome is Outcome.NOTHING_TO_REVIEW:
        return Card(
            State.NOT_RELEVANT,
            "No added line is about errors, logging, SQL or secrets, the four things it checks.",
        )
    count = len(report.issues) + len(report.cleared)
    checked = f"Checked {count} risky-looking place(s): {len(report.issues)} worth a look."
    if report.unchecked:
        checked += f" {report.unchecked} more could not be checked."
    details = tuple(
        [f"{_place(issue)}: **{issue.rule}**, see its thread" for issue in report.issues]
        + [f"{_place(i)}: fine, {_WORDS[i.rule, i.answer]}" for i in report.cleared]
    )
    if report.issues:
        return Card(
            State.FINDINGS,
            checked,
            "Answer or resolve the thread at each line.",
            details,
            body(report),
        )
    if report.unchecked:
        return Card(State.UNCLEAR, checked, "Look at the unchecked lines yourself.", details)
    return Card(State.CLEAN, checked, details=details)


def body(report: ReviewReport) -> str:
    return "\n".join(
        f"- **{_place(issue)}** ({issue.rule}): {RULES[issue.rule].comment}"
        for issue in report.issues
    )


def threads(report: ReviewReport) -> list[Thread]:
    return [
        Thread(
            key=issue.key,
            path=issue.path,
            line=issue.line,
            old_line=issue.old_line,
            body=f"nit (**{issue.rule}**): {RULES[issue.rule].comment}\n\n"
            "If this is fine as it is, just resolve the thread. "
            "I resolve it myself once the code changes.",
        )
        for issue in report.issues
    ]


def _place(issue: Issue) -> str:
    return f"{code(issue.path)} line {int(issue.line)}"
