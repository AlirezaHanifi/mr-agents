"""What the doc agent shows, from fixed templates. Everything interpolated is hostile text."""

from __future__ import annotations

from collections.abc import Callable

from ..comment import code as _code
from ..comment import flat as _flat
from ..comment import longest_backticks as _backticks
from ..models import Change, ChangeKind, DocLine, Finding, Outcome, Report, Verdict
from ..report import Card, State

MAX_COMMENT = 8000
_MAX_DIFF_LINE = 500
_MAX_KEYS = 5
_RECHECK_HEADING = (
    "Please re-check these (they describe the old setup, so a person has to confirm):"
)


def _what_changed(change: Change) -> str:
    if change.kind == ChangeKind.KEY_RENAMED:
        summary = f"{_code(change.key)} renamed to {_code(change.new_key or '')}"
    elif change.kind == ChangeKind.KEY_REMOVED:
        summary = f"{_code(change.key)} removed (was {_code(change.old_value)})"
    else:
        new = _code(change.new_value or "")
        summary = f"{_code(change.key)}: {_code(change.old_value)} -> {new}"
    return f"{summary} in {_code(change.path)}"


def _location(finding: Finding) -> str:
    return _doc_place(finding.doc)


def _doc_place(doc: DocLine) -> str:
    return f"{_code(doc.path)} line {int(doc.line)}"


def _suggestion(finding: Finding) -> str:
    old = _flat(finding.doc.text, _MAX_DIFF_LINE)
    new = _flat(finding.replacement or "", _MAX_DIFF_LINE)
    fence = "`" * max(3, _backticks(old) + 1, _backticks(new) + 1)
    return (
        f"**{_location(finding)}**: {_what_changed(finding.change)}\n\n"
        f"{fence}diff\n-{old}\n+{new}\n{fence}"
    )


def _recheck(finding: Finding) -> str:
    return f"- {_location(finding)}: {_what_changed(finding.change)}"


def _is_suggestion(finding: Finding) -> bool:
    return finding.verdict == Verdict.STALE and finding.replacement is not None


def card(report: Report) -> Card:
    outcome = report.outcome
    if outcome is Outcome.DIFF_TOO_LARGE:
        return Card(
            State.UNCLEAR, "The change is too large for this agent.", "Check the docs yourself."
        )
    if outcome is Outcome.NO_CONFIG_CHANGE:
        return Card(State.NOT_RELEVANT, "No setting was changed, renamed or removed.")
    keys = list(dict.fromkeys(_code(change.full_key) for change in report.changes))
    changed = f"Changed settings: {', '.join(keys[:_MAX_KEYS])}"
    changed += f" and {len(keys) - _MAX_KEYS} more. " if len(keys) > _MAX_KEYS else ". "
    if outcome is Outcome.NO_DOC_MENTIONS:
        return Card(State.CLEAN, changed + "No current document mentions them or the old value.")
    reported = {(f.doc.path, f.doc.line) for f in report.findings}
    rejected = {(r.finding.doc.path, r.finding.doc.line) for r in report.rejected} - reported
    places = {(hit.doc.path, hit.doc.line): hit.doc for hit in report.hits}
    places |= {(f.doc.path, f.doc.line): f.doc for f in report.findings}
    places |= {(r.finding.doc.path, r.finding.doc.line): r.finding.doc for r in report.rejected}
    details = tuple(
        f"{_doc_place(doc)}: "
        + (
            "**out of date**, see above"
            if key in reported
            else "not sure, please read it"
            if key in rejected
            else "still right"
        )
        for key, doc in sorted(places.items())
    )
    checked = f"{changed}Checked {len(places)} doc line(s): {len(reported)} out of date."
    if report.findings:
        todo = "Update the lines below in this merge request, or ignore them if they are right."
        return Card(State.FINDINGS, checked, todo, details, render_findings(report))
    if rejected:
        return Card(State.UNCLEAR, checked, "Read the lines marked not sure.", details)
    return Card(State.CLEAN, checked, details=details)


def render_findings(report: Report) -> str:
    shown = [f for f in report.findings if f.verdict != Verdict.HISTORICAL]
    parts: list[str] = []
    size = len(_RECHECK_HEADING) + 200  # room for the closing note
    omitted = 0

    def fitting(findings: list[Finding], block: Callable[[Finding], str]) -> list[str]:
        nonlocal size, omitted
        blocks = []
        for finding in findings:
            text = block(finding)
            if size + len(text) + 2 > MAX_COMMENT:
                omitted += 1
                continue
            size += len(text) + 2
            blocks.append(text)
        return blocks

    parts += fitting([f for f in shown if _is_suggestion(f)], _suggestion)
    rechecks = fitting([f for f in shown if not _is_suggestion(f)], _recheck)
    if rechecks:
        parts += [_RECHECK_HEADING, "\n".join(rechecks)]
    if omitted:
        parts.append(f"{omitted} more finding(s) not shown to keep this comment short.")
    return "\n\n".join(parts) + "\n"
