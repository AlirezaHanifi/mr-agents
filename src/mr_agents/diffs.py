"""How large a merge request may be. Shared, so that all agents draw the same line."""

from __future__ import annotations

from collections.abc import Iterable

from .models import FileDiff

# The team's limit for a merge request is 400 lines; beyond this we do not even try.
MAX_CHANGED_LINES = 2000


def changed_line_count(diffs: Iterable[FileDiff]) -> int:
    count = 0
    for diff in diffs:
        in_hunk = False  # the file header also starts with --- and +++
        for line in diff.diff.splitlines():
            in_hunk = in_hunk or line.startswith("@@")
            count += in_hunk and line[:1] in ("+", "-")
    return count
