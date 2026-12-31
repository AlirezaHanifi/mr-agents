"""Comment parts shared by every agent. Everything interpolated is hostile text."""

from __future__ import annotations

import re
import unicodedata

MAX_INLINE = 120


def marker(prefix: str, head_sha: str) -> str:
    """The hidden first line that lets an agent find its own comment again."""
    return f"{prefix} sha={re.sub(r'[^0-9A-Za-z_.-]', '', head_sha)[:64] or 'unknown'} -->"


def read_marker(prefix: str, body: str) -> str | None:
    """The head sha of our own comment. Only the first line counts: the rest quotes the MR."""
    match = re.match(rf"\A{re.escape(prefix)} sha=([\w.\-]{{1,64}}) -->", body)
    return match[1] if match else None


def flat(text: str, limit: int) -> str:
    """One line without control or direction characters."""
    text = "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") else ch for ch in text
    )
    return text if len(text) <= limit else text[:limit] + "..."


def longest_backticks(text: str) -> int:
    return max((len(run) for run in re.findall(r"`+", text)), default=0)


def code(text: str) -> str:
    text = flat(text, MAX_INLINE)
    if not text.strip():
        return "(blank)"
    ticks = "`" * (longest_backticks(text) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"
