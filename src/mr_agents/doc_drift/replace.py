"""Literal substitution of a change in a doc line. Code, not the model, writes these edits."""

from __future__ import annotations

import re

from ..models import Change, ChangeKind
from .docs import change_value_pattern, is_generic_value, literal_key_pattern


def _rule(change: Change) -> tuple[re.Pattern[str], str] | None:
    """What to look for and what to write instead; None when nothing can replace it."""
    if change.kind == ChangeKind.VALUE_CHANGED and change.new_value is not None:
        return change_value_pattern(change), change.new_value
    if change.kind == ChangeKind.KEY_RENAMED and change.new_key is not None:
        return literal_key_pattern(change.key), change.new_key
    return None


def is_literal(line: str, change: Change) -> bool:
    rule = _rule(change)
    return rule is not None and rule[0].search(line) is not None


def changes_in_line(line: str, change: Change, changes: list[Change]) -> list[Change]:
    """The change itself, then the others whose old text is also in the line."""
    return [change] + [
        c
        for c in changes
        if c != change
        and is_literal(line, c)
        and (c.kind == ChangeKind.KEY_RENAMED or not is_generic_value(c.old_value))
    ]


def substitute(line: str, changes: list[Change]) -> str:
    # All spans are found in the original line, so one edit cannot feed the next.
    spans: list[tuple[int, int, str]] = []
    for change in changes:
        rule = _rule(change)
        if rule is None:
            continue
        pattern, new = rule
        for match in pattern.finditer(line):
            start, end = match.span()
            if all(end <= s or start >= e for s, e, _ in spans):
                spans.append((start, end, new))
    for start, end, new in sorted(spans, reverse=True):
        line = line[:start] + new + line[end:]
    return line


def literal_replacement(line: str, change: Change, changes: list[Change]) -> str | None:
    """The corrected line, or None when the old text is not literally in it."""
    if not is_literal(line, change):
        return None
    return substitute(line, changes_in_line(line, change, changes))
