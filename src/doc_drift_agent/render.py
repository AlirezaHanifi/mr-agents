"""The comment, built from a fixed template. Everything interpolated is hostile text."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

from .models import Change, ChangeKind, Finding, Report, Verdict

MARKER = "<!-- doc-drift-agent"
MAX_COMMENT = 8000
_MAX_INLINE = 120
_MAX_DIFF_LINE = 500
_RECHECK_HEADING = (
    "Please re-check these (they describe the old setup, so a person has to confirm):"
)

_MARKER_LINE = re.compile(rf"\A{re.escape(MARKER)} sha=([\w.\-]{{1,64}}) -->")


def read_marker(body: str) -> str | None:
    """The head sha of our own comment. Only the first line counts: the rest quotes the MR."""
    match = _MARKER_LINE.match(body)
    return match[1] if match else None


def _marker(head_sha: str) -> str:
    return f"{MARKER} sha={re.sub(r'[^0-9A-Za-z_.-]', '', head_sha)[:64] or 'unknown'} -->"


def _flat(text: str, limit: int) -> str:
    """One line without control or direction characters."""
    text = "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") else ch for ch in text
    )
    return text if len(text) <= limit else text[:limit] + "..."


def _backticks(text: str) -> int:
    return max((len(run) for run in re.findall(r"`+", text)), default=0)


def _code(text: str) -> str:
    text = _flat(text, _MAX_INLINE)
    if not text.strip():
        return "(blank)"
    ticks = "`" * (_backticks(text) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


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
    return f"{_code(finding.doc.path)} line {int(finding.doc.line)}"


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


def render_comment(report: Report, head_sha: str) -> str:
    shown = [f for f in report.findings if f.verdict != Verdict.HISTORICAL]
    parts = [
        _marker(head_sha),
        "nit: this change may leave some docs out of date. Nothing here blocks the merge.",
    ]
    size = sum(map(len, parts)) + len(_RECHECK_HEADING) + 200  # room for the closing note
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


def render_resolved(head_sha: str) -> str:
    return (
        f"{_marker(head_sha)}\n\n"
        "nit: resolved. I no longer see out-of-date docs for this change. Thanks!\n"
    )
