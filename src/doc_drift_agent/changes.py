"""Turns the unified diffs of config files into changed, renamed and removed keys."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from .models import Change, ChangeKind, FileDiff

_CONFIG_SUFFIXES = (
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".json",
    ".properties",
    ".tf",
    ".env",
)
_RENAME_DISTANCE = 5

_PAIR = re.compile(
    r"""^(?:(?P<quote>["'])(?P<quoted>[^"']+)(?P=quote)\s*[:=]
          |(?P<key>[A-Za-z_][\w.\-/]*)(?:\s*=|\s*:(?=\s|$)))
        \s*(?P<value>.*)$""",
    re.VERBOSE,
)
_PY_CONSTANT = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)\s*(?::[^=]+)?=(?!=)\s*(?P<value>.*)$")
_DOCKER_PAIR = re.compile(r"""([A-Za-z_]\w*)=("[^"]*"|'[^']*'|\S*)""")
_LITERAL = r"""(?:"[^"]*"|'[^']*'|True|False|-?\d[\d_.\s*+/-]*)"""
_OPENERS = frozenset({"{", "[", "(", "|", ">", "|-", ">-", "{}", "[]", '"""', "'''"})


@dataclass(frozen=True)
class _Entry:
    position: int  # order inside the file's diff, to judge closeness
    hunk: int
    indent: int
    key: str
    value: str
    section: str


_Fits = Callable[[_Entry, _Entry], bool]
_Make = Callable[[_Entry, _Entry], Change]


def _basename(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _is_dockerfile(name: str) -> bool:
    return name.startswith("Dockerfile") or name.endswith(".dockerfile")


def _is_config(path: str) -> bool:
    name = _basename(path)
    if name.lower().endswith(".md"):
        return False
    return (
        name.lower().endswith((*_CONFIG_SUFFIXES, ".py"))
        or name.startswith(".env")
        or _is_dockerfile(name)
    )


def _strip_comment(value: str, markers: tuple[str, ...]) -> str:
    quote = ""
    for index, char in enumerate(value):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'" and (index == 0 or value[index - 1] in " [{(=:,"):
            quote = char
        elif (index == 0 or value[index - 1].isspace()) and value.startswith(markers, index):
            return value[:index]
    return value


def _clean(value: str, name: str) -> str | None:
    """The bare value, or None when the line only opens a block."""
    markers: tuple[str, ...] = ("#",)
    if name.endswith((".ini", ".cfg", ".conf")):
        markers = ("#", ";")
    elif name.endswith((".tf", ".json")):
        markers = ("#", "//")
    value = _strip_comment(value.strip(), markers).strip().rstrip(",").strip()
    if name.endswith((".conf", ".tf")):
        value = value.rstrip(";").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return None if not value or value in _OPENERS else value


def _split_image(value: str) -> tuple[str, str] | None:
    repo, colon, tag = value.partition("@")[0].rpartition(":")
    if colon and repo and tag and "/" not in tag and "$" not in value:
        return repo, tag
    return None


def _python_literal(key: str, value: str) -> str | None:
    """A literal, or the literal default of a lookup such as get("KEY", "10")."""
    value = _strip_comment(value, ("#",)).strip().rstrip(",")
    if re.fullmatch(_LITERAL, value):
        return value
    default = re.search(rf"""\(\s*["']{key}["']\s*,\s*({_LITERAL})\s*\)""", value)
    return default[1] if default else None


def _parse(line: str, name: str) -> list[tuple[str, str]]:
    text = line.strip()
    if not text or text.startswith(("#", "//", ";")):
        return []
    if name.endswith(".py"):
        match = _PY_CONSTANT.match(text)
        literal = _python_literal(match["key"], match["value"]) if match else None
        raw = [(match["key"], literal)] if match and literal is not None else []
    elif _is_dockerfile(name):
        raw = _parse_dockerfile(text)
    else:
        match = _PAIR.match(re.sub(r"^(?:-\s+|export\s+)+", "", text))
        raw = [(match["key"] or match["quoted"], match["value"])] if match else []
    cleaned = ((key, _clean(value, name)) for key, value in raw)
    return [(key, value) for key, value in cleaned if value is not None]


def _parse_dockerfile(text: str) -> list[tuple[str, str]]:
    instruction, _, rest = text.partition(" ")
    instruction, rest = instruction.upper(), rest.strip()
    if instruction == "FROM":
        words = [word for word in rest.split() if not word.startswith("--")]
        return [("image", words[0])] if words else []
    if instruction not in {"ENV", "ARG"}:
        return []
    words = rest.split(maxsplit=1)
    if words and "=" in words[0]:
        return _DOCKER_PAIR.findall(rest)
    if instruction == "ENV" and len(words) == 2:
        return [(words[0], words[1])]
    return []


def _hunk_lines(diff: str) -> Iterator[tuple[int, str, str]]:
    """(hunk number, marker, content) for every line inside a hunk."""
    hunk = 0
    for line in diff.split("\n"):
        if line.startswith("@@"):
            hunk += 1
        elif hunk and line[:1] in ("+", "-", " "):
            yield hunk, line[0], line[1:].removesuffix("\r")


def changed_line_count(diffs: Iterable[FileDiff]) -> int:
    return sum(marker != " " for d in diffs for _, marker, _ in _hunk_lines(d.diff))


class _Sections:
    """Tracks which block a line is in, from the lines a hunk happens to show."""

    def __init__(self) -> None:
        self._open: list[tuple[int, str]] = []

    def at(self, content: str) -> str:
        """The section of this line; a line that opens a block is remembered."""
        text = content.strip()
        indent = len(content) - len(content.lstrip())
        if not text or text.startswith(("#", "//", ";")):
            return ""
        table = re.fullmatch(r"\[+([\w.\-]+)\]+", text)
        if table:
            self._open = [(-1, table[1])]
            return ""
        while self._open and self._open[-1][0] >= indent:
            self._open.pop()
        section = ".".join(key for _, key in self._open)
        match = _PAIR.match(text)
        if match and _clean(match["value"], "") is None:
            self._open.append((indent, match["key"] or match["quoted"]))
        return section


def _entries(file: FileDiff) -> tuple[list[_Entry], list[_Entry]]:
    name = _basename(file.path)
    removed: list[_Entry] = []
    added: list[_Entry] = []
    # Removed and added lines are numbered separately from shared context, so that the
    # n-th removed line of a block sits next to the n-th added one.
    old_position = new_position = current = 0
    sections = {"-": _Sections(), "+": _Sections()}
    for hunk, marker, content in _hunk_lines(file.diff):
        if hunk != current:
            current, sections = hunk, {"-": _Sections(), "+": _Sections()}
        if marker == " ":
            for side in sections.values():
                side.at(content)
            old_position = new_position = max(old_position, new_position) + 1
            continue
        if marker == "-":
            old_position += 1
            target, position = removed, old_position
        else:
            new_position += 1
            target, position = added, new_position
        indent = len(content) - len(content.lstrip())
        section = sections[marker].at(content)
        if name.endswith(".py") or _is_dockerfile(name):
            section = ""
        target += [_Entry(position, hunk, indent, k, v, section) for k, v in _parse(content, name)]
    return removed, added


def _pair(removed: list[_Entry], added: list[_Entry], fits: _Fits) -> list[tuple[_Entry, _Entry]]:
    """Take matching pairs out of both lists, preferring the closest added line."""
    pairs = []
    for old in list(removed):
        candidates = [new for new in added if fits(old, new)]
        if not candidates:
            continue
        new = min(
            candidates,
            key=lambda n: (
                n.hunk != old.hunk,
                n.indent != old.indent,
                abs(n.position - old.position),
            ),
        )
        removed.remove(old)
        added.remove(new)
        pairs.append((old, new))
    return pairs


def _same(a: _Entry, b: _Entry) -> bool:
    return a.key == b.key and a.value == b.value


def _same_key(a: _Entry, b: _Entry) -> bool:
    return a.key == b.key


def _renamed(a: _Entry, b: _Entry) -> bool:
    return (
        a.hunk == b.hunk
        and a.indent == b.indent
        and a.value == b.value
        and abs(a.position - b.position) <= _RENAME_DISTANCE
    )


def _value_change(path: str, old: _Entry, new: _Entry) -> Change:
    key, before, after = old.key, old.value, new.value
    if key == "image":
        # Same repository, new tag: report the tag, so docs naming only the tag are found.
        first, second = _split_image(before), _split_image(after)
        if first and second and first[0] == second[0]:
            key, before, after = first[0], first[1], second[1]
            return Change(ChangeKind.VALUE_CHANGED, path, key, before, after)
    return Change(ChangeKind.VALUE_CHANGED, path, key, before, after, section=old.section)


def _file_changes(file: FileDiff) -> list[Change]:
    removed, added = _entries(file)
    path = file.path
    _pair(removed, added, lambda a, b: a.hunk == b.hunk and _same(a, b))  # only reformatted
    changes = [
        _value_change(path, old, new)
        for old, new in _pair(removed, added, lambda a, b: a.hunk == b.hunk and _same_key(a, b))
    ]
    _pair(removed, added, _same)  # moved
    changes += [
        Change(ChangeKind.KEY_RENAMED, path, old.key, old.value, new.value, new.key, old.section)
        for old, new in _pair(removed, added, _renamed)
    ]
    changes += [_value_change(path, old, new) for old, new in _pair(removed, added, _same_key)]
    changes += [
        Change(ChangeKind.KEY_REMOVED, path, e.key, e.value, section=e.section) for e in removed
    ]
    return changes


def extract_changes(diffs: Iterable[FileDiff]) -> list[Change]:
    changes = [c for file in diffs if _is_config(file.path) for c in _file_changes(file)]
    return list(dict.fromkeys(changes))
