"""Find added lines that a rule may apply to. Regular expressions only, nothing is executed."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from ..models import FileDiff

MAX_CANDIDATES = 12  # one model call each
_CONTEXT = 8  # lines shown before and after
_PLACEHOLDERS = re.compile(r"""["'](?:\?|%s)["'].*""")
_STRINGS = re.compile(r"""[bru]?(?:"[^"]*"|'[^']*')""")
_MAX_ORIGIN_LINES = 4
_MAX_STATEMENT = 10  # lines of one call that is spread over several lines

_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_CONFIG = (".yml", ".yaml", ".toml", ".ini", ".cfg", ".env", ".json", ".properties")

_EXCEPT = re.compile(r"^\s*except\b.*:\s*(?:#.*)?$")
_EXCEPT_ONE_LINE = re.compile(r"^\s*except\b.*:\s*(?:pass|continue|\.\.\.)\s*(?:#.*)?$")
_DROPPED = re.compile(r"^\s*(?:pass|continue|\.\.\.|return(?:\s+(?:None|False))?)\s*(?:#.*)?$")
_SUPPRESS = re.compile(r"^\s*with\s+(?:contextlib\.)?suppress\(")
_LOG = re.compile(
    r"\b(?:\w*log(?:ger|ging)?)\.(?:debug|info|warning|error|exception|critical)\(|\bprint\(",
    re.IGNORECASE,
)
_SQL = re.compile(r"\b(?:select|insert\s+into|update|delete\s+from)\b", re.IGNORECASE)
_SQL_BUILT = re.compile(r"""\b[rR]?[fF][rR]?["'].*\{|["']\s*%\s*[\w(]|["']\s*\+\s*\w|\.format\(""")
_NAME = r"[\w.\-]*(?:password|passwd|secret|token|api_?key|private_?key|credential)\w*"
_SECRET_QUOTED = re.compile(
    rf"""{_NAME}["']?\]?\s*(?::\s*\w+\s*)?(?:=|:)\s*[bru]?["']([^"'\s]{{6,}})["']""", re.IGNORECASE
)
_SECRET_PLAIN = re.compile(
    rf"^\s*(?:-\s*|export\s+)?{_NAME}\s*[:=]\s*([^\s\"'#]{{6,}})", re.IGNORECASE
)
_SECRET_URL = re.compile(r"://[^\s:/@\"']+:([^\s/@\"']{4,})@")
# The usual way to say "make sure it is gone" or "make sure it is there": nothing to report.
_IDEMPOTENT = re.compile(
    r"^\s*try\s*:\s*\n\s*[^\n]*(?:\b(?:unlink|remove|rmdir)\([^\n]*\n\s*except\s+FileNotFoundError"
    r"|\bmkdir\([^\n]*\n\s*except\s+FileExistsError)\b[^\n]*$"
)
_REFERENCE = re.compile(r"^\$|\{\{|\$\{|^(?:true|false|null)$", re.IGNORECASE)


@dataclass(frozen=True)
class Line:
    number: int  # in the new file
    text: str
    added: bool
    old: int | None = None  # number in the old file, for an unchanged line


@dataclass(frozen=True)
class Candidate:
    path: str
    line: int
    rule: str
    statement: str  # the matched code, for the baseline; never logged or posted
    context: tuple[Line, ...]
    old_line: int | None = None
    origins: tuple[str, ...] = ()  # sql-text: where each inserted name gets its value


def thread_key(candidate: Candidate, seen: Counter[str]) -> str:
    """The same for the same problem after later commits, also when its line moves.

    Texts and values are left out: the key must not carry anything of a secret.
    """
    code = _STRINGS.sub("", candidate.statement)
    if candidate.rule == "hardcoded-secret":
        code = re.split(r"[:=]", code, maxsplit=1)[0]
    base = "\0".join((candidate.rule, candidate.path, " ".join(code.split())))
    seen[base] += 1
    return hashlib.sha256(f"{base}\0{seen[base]}".encode()).hexdigest()[:16]


def new_side(diff: str) -> Iterator[list[Line]]:
    """The hunks of a unified diff as they read after the change."""
    hunk: list[Line] = []
    number = old = 0
    for raw in diff.splitlines():
        header = _HUNK.match(raw)
        if header:
            if hunk:
                yield hunk
            hunk, old, number = [], int(header[1]), int(header[2])
        elif number and raw[:1] in ("+", " ", ""):
            added = raw.startswith("+")
            hunk.append(Line(number, raw[1:], added, None if added else old))
            number += 1
            old += not added
        elif number and raw.startswith("-"):
            old += 1
    if hunk:
        yield hunk


def find_candidates(diffs: Iterable[FileDiff]) -> tuple[list[Candidate], int]:
    """At most MAX_CANDIDATES, and how many more there were."""
    found: list[Candidate] = []
    for diff in diffs:
        for hunk in new_side(diff.diff):
            for index in range(len(hunk)):
                for rule, statement in _matches(diff.path, hunk, index):
                    context = tuple(hunk[max(0, index - _CONTEXT) : index + _CONTEXT + 1])
                    origins = _origins(hunk, index, statement) if rule == "sql-text" else ()
                    found.append(
                        Candidate(
                            diff.path,
                            hunk[index].number,
                            rule,
                            statement,
                            context,
                            hunk[index].old,
                            origins,
                        )
                    )
    return found[:MAX_CANDIDATES], max(0, len(found) - MAX_CANDIDATES)


def _matches(path: str, hunk: list[Line], index: int) -> Iterator[tuple[str, str]]:
    line = hunk[index]
    lower = path.lower()
    if lower.endswith(".py"):
        if _swallows(hunk, index):
            block = _try_block(hunk, index)
            if not _IDEMPOTENT.match(block):
                yield "swallowed-error", block
        if not line.added or line.text.lstrip().startswith("#"):
            return
        statement = _statement(hunk, index)
        if _LOG.search(line.text) and _has_values(statement):
            yield "sensitive-log", statement
        if _SQL.search(line.text) and _SQL_BUILT.search(statement):
            yield "sql-text", statement
        if _secret(line.text, plain=False):
            yield "hardcoded-secret", line.text
    elif line.added and (lower.endswith(_CONFIG) or lower.rpartition("/")[2].startswith(".env")):
        if _secret(line.text, plain=True):
            yield "hardcoded-secret", line.text


def _swallows(hunk: list[Line], index: int) -> bool:
    line = hunk[index]
    if _EXCEPT_ONE_LINE.match(line.text) or _SUPPRESS.match(line.text):
        return line.added
    if not _EXCEPT.match(line.text):
        return False
    for body in hunk[index + 1 :]:
        if body.text.strip() and not body.text.lstrip().startswith("#"):
            return (line.added or body.added) and bool(_DROPPED.match(body.text))
    return False


def _try_block(hunk: list[Line], index: int) -> str:
    """What was tried, down to the except line. Only the except line if the diff hides it."""
    text = hunk[index].text
    indent = len(text) - len(text.lstrip())
    for start in range(index - 1, -1, -1):
        if re.match(rf"\s{{{indent}}}try\s*:", hunk[start].text):
            return "\n".join(line.text for line in hunk[start : index + 1])
    return text


def _origins(hunk: list[Line], index: int, statement: str) -> tuple[str, ...]:
    """For each inserted name, the lines that define it, and what those lines use in turn."""
    origins = []
    for name in inserted_names(statement):
        lines: list[str] = []
        todo = re.findall(r"[A-Za-z_]\w*", name)[:1]
        for wanted in todo:  # grows while it is read
            line = _definition(hunk, index, wanted)
            if _PLACEHOLDERS.search(line):
                lines.append('only "?" placeholders, the values are passed separately')
                break
            if line and line not in lines and len(lines) < _MAX_ORIGIN_LINES:
                lines.append(line)
                if not line.startswith("def "):
                    value = re.split(r"=| in ", line, maxsplit=1)[1]
                    value = _STRINGS.sub("", value)  # words in a text are not names
                    # TABLE[key] gives a listed value, whatever the key is.
                    value = re.sub(r"\b([A-Z][A-Z0-9_]*)\[[^\]]*\]", r"\1", value)
                    todo += re.findall(r"[A-Za-z_]\w*", value)
        origins.append(f"{name}: {' <- '.join(lines) or 'not shown'}")
    return tuple(origins)


def _definition(hunk: list[Line], index: int, name: str) -> str:
    word = re.escape(name)
    pattern = re.compile(
        rf"^\s*(?:{word}\s*(?::[^=]+)?=[^=]|for\b.*\b{word}\b.*\bin\b"
        rf"|(?:async\s+)?def\s+\w+\(.*\b{word}\b)"
    )
    for line in reversed(hunk[:index]):
        if pattern.match(line.text):
            return line.text.strip().removeprefix("async ")
    return ""


def inserted_names(statement: str) -> list[str]:
    """The names that an SQL text is built from: {name}, % name, + name, .format(name)."""
    if re.search(r"""\b[rR]?[fF][rR]?["']""", statement):
        found = re.findall(r"\{([^{}]+)\}", statement)
    else:
        found = re.findall(r"""["']\s*[%+]\s*\(?([\w.]+)|\.format\(([^()]*)""", statement)
        found = [first or second for first, second in found]
    return list(dict.fromkeys(name.strip() for name in found if name.strip()))


def _statement(hunk: list[Line], index: int) -> str:
    """The line plus the following ones until its brackets are closed."""
    text = ""
    for line in hunk[index : index + _MAX_STATEMENT]:
        text += line.text.strip() + " "
        if text.count("(") <= text.count(")"):
            break
    return text


def _has_values(statement: str) -> bool:
    """False for a call that only writes a fixed text."""
    inside = statement[statement.index("(") + 1 :]
    if re.search(r"""\b[rR]?[fF][rR]?["'].*\{""", inside):
        return True
    without_text = _STRINGS.sub("", inside)
    return bool(re.search(r"[A-Za-z_]\w*", without_text))


def _secret(text: str, plain: bool) -> bool:
    patterns = [_SECRET_QUOTED, _SECRET_URL] + ([_SECRET_PLAIN] if plain else [])
    return any(
        not _REFERENCE.search(match[1])
        for pattern in patterns
        if (match := pattern.search(text)) is not None
    )
