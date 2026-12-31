"""In-memory view of the MR's markdown files, and the search for lines a change affects."""

from __future__ import annotations

import re
from collections.abc import Mapping
from fnmatch import fnmatchcase

from ..models import Change, ChangeKind, DocLine, Hit

MAX_HITS = 40

# Documents that are history by convention: never searched for hits, never commented.
# Matched case-insensitively; "**/name/**" means any directory with that name.
DEFAULT_HISTORY_PATTERNS = (
    "CHANGELOG*",
    "HISTORY*",
    "RELEASE*NOTES*",
    "**/decisions/**",
    "**/adr/**",
    "**/postmortems/**",
)

GENERIC_VALUES = frozenset(
    "true false yes no on off null none ~ info debug warn error latest main master "
    "default local prod dev auto".split()
)
# Keys that are ordinary English words: a mention counts only when written as code.
GENERIC_KEYS = frozenset(
    "name version image tag default enabled value type id path port host url key size "
    "mode env level from".split()
)
UNIT_WORDS = frozenset(
    "s sec secs seconds ms m min mins minutes h hours d days b kb mb gb bytes count num "
    "number version tag".split()
)
_STOP_WORDS = frozenset(
    "about after before current default document should which where their there these "
    "value values version setting settings every other".split()
)
# Time units a key can end in: the ways docs write them, and the next larger unit.
_TIME_UNITS = {
    "seconds": (("seconds", "second", "secs", "sec", "s"), "a minute", 60),
    "minutes": (("minutes", "minute", "mins", "min", "m"), "an hour", 60),
    "hours": (("hours", "hour", "h"), "a day", 24),
    "days": (("days", "day", "d"), None, 0),
}
_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_HEADING = re.compile(r"^ {0,3}#{1,6}\s")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")


def is_history(path: str) -> bool:
    *directories, name = path.lower().split("/")
    for pattern in DEFAULT_HISTORY_PATTERNS:
        if pattern.startswith("**/"):
            if pattern[3:-3] in directories:
                return True
        elif fnmatchcase(name, pattern.lower()):
            return True
    return False


def value_pattern(value: str) -> re.Pattern[str]:
    """The value as a whole token: 1.13.0 matches v1.13.0 but not 11.13.0 or 1.13.01."""
    before = r"(?<![A-Za-z0-9_])"
    if value[:1].isdigit():
        before = r"(?:(?<![A-Za-z0-9_])|(?<=\bv))(?<!\d[.,])"
    elif not re.match(r"\w", value):
        before = ""
    after = ""
    if re.search(r"\w$", value):
        after = r"(?![A-Za-z0-9_])"
        if value[-1].isdigit():
            after += r"(?![.,]\d)"
    return re.compile(before + re.escape(value) + after)


def key_pattern(key: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9_]){re.escape(key)}(?![A-Za-z0-9_])", re.IGNORECASE)


def literal_key_pattern(key: str) -> re.Pattern[str]:
    """The key as written in a doc. An ordinary word such as "port" must look like code."""
    if key.lower() not in GENERIC_KEYS:
        return key_pattern(key)
    escaped = re.escape(key)
    return re.compile(rf"(?<=`){escaped}(?=`)|(?<![\w.]){escaped}(?=[:=]\s*\S)")


def _unit(key: str) -> tuple[tuple[str, ...], str | None, int] | None:
    words = _words(key)
    last = {"secs": "seconds", "sec": "seconds", "mins": "minutes"}.get(
        words[-1] if words else "", words[-1] if words else ""
    )
    return _TIME_UNITS.get(last)


def change_value_pattern(change: Change) -> re.Pattern[str]:
    """The old value, also when glued to the key's unit: 30s for a key in seconds."""
    pattern = value_pattern(change.old_value)
    unit = _unit(change.key)
    if not unit or not change.old_value.isdecimal():
        return pattern
    glued = rf"(?<![\w.,]){change.old_value}(?=(?:{'|'.join(unit[0])})(?![A-Za-z0-9_]))"
    return re.compile(f"{pattern.pattern}|{glued}")


def duration_pattern(change: Change) -> re.Pattern[str] | None:
    """A time span equal to the old value: "14 days", "thirty seconds", "half a minute"."""
    unit = _unit(change.key)
    value = change.old_value
    if not unit or not value.isdecimal() or len(value) > 6:
        return None
    names, larger, size = unit
    number = int(value)
    amounts = [value]
    if number < 20:
        amounts.append(_ONES[number])
    elif number < 100:
        tens = _TENS[number // 10 - 2]
        amounts.append(tens if number % 10 == 0 else f"{tens}[ -]{_ONES[number % 10]}")
    spans = [rf"(?:{'|'.join(amounts)})[\s-]?(?:{'|'.join(names)})"]
    if larger and number * 2 == size:
        spans.append(f"half {larger}")
    return re.compile(rf"(?<![\w.,])(?:{'|'.join(spans)})(?![A-Za-z0-9_])", re.IGNORECASE)


def is_generic_value(value: str) -> bool:
    return (
        len(value) <= 1
        or value.lower() in GENERIC_VALUES
        or re.fullmatch(r"-?\d{1,3}|\d\.\d", value) is not None
    )


def _words(key: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key)
    return [word.lower() for word in re.split(r"[\s_\-./]+", spaced) if word]


def _phrase(words: list[str]) -> re.Pattern[str]:
    body = r"[\s_\-]*".join(map(re.escape, words))
    return re.compile(rf"(?<![A-Za-z0-9]){body}s?(?![A-Za-z0-9])", re.IGNORECASE)


def key_forms(key: str, *, loose: bool) -> list[re.Pattern[str]]:
    """Ways a document may name the key.

    Strict forms are enough to start looking at a line. Loose forms also accept a single
    word (longhorn_version -> "longhorn"), which only makes sense as supporting context.
    """
    names = dict.fromkeys((key, key.rsplit("/", 1)[-1]))
    forms = [key_pattern(n) if loose else literal_key_pattern(n) for n in names]
    words = _words(key)
    trimmed = list(words)
    while trimmed and trimmed[-1] in UNIT_WORDS:
        trimmed.pop()
    for candidate in (words, trimmed):
        if len(candidate) >= 2:
            forms.append(_phrase(candidate))
    if loose and len(trimmed) == 1 and len(trimmed[0]) >= 3 and trimmed[0] not in GENERIC_KEYS:
        forms.append(_phrase(trimmed))
    return forms


def mentions_key(change: Change, text: str) -> bool:
    return any(form.search(text) for form in key_forms(change.key, loose=True))


def names_other_key(change: Change, text: str) -> bool:
    """The line spells out the same key of another block: logging.days for tracing.days."""
    if not change.section:
        return False
    dotted = rf"(?<![\w.\-])((?:[\w\-]+\.)+){re.escape(change.key)}(?![\w\-])"
    paths = [path.rstrip(".").lower() for path in re.findall(dotted, text, re.IGNORECASE)]
    section = "." + change.section.lower()
    return bool(paths) and not any(
        section.endswith("." + path) or path.endswith(section[1:]) for path in paths
    )


def is_up_to_date(change: Change, text: str) -> bool:
    """The line already gives the new value, for example after the author fixed it."""
    if change.kind != ChangeKind.VALUE_CHANGED or not change.new_value:
        return False
    return bool(value_pattern(change.new_value).search(text)) and not (
        change_value_pattern(change).search(text)
    )


def mentions(change: Change, text: str) -> bool:
    duration = duration_pattern(change)
    return (
        mentions_key(change, text)
        or bool(change_value_pattern(change).search(text))
        or bool(duration and duration.search(text))
    )


class DocStore:
    def __init__(self, docs: Mapping[str, str]) -> None:
        self._lines: dict[str, list[str]] = {}
        self._headings: dict[str, list[str]] = {}
        for path, text in sorted(docs.items()):
            lines = [line.removesuffix("\r") for line in text.split("\n")]
            if lines and not lines[-1]:
                lines.pop()
            self._lines[path] = lines
            self._headings[path] = _nearest_headings(lines)

    @property
    def paths(self) -> list[str]:
        return list(self._lines)

    def lines(self, path: str) -> list[DocLine]:
        return [DocLine(path, n, t) for n, t in enumerate(self._lines.get(path, []), 1)]

    def line(self, path: str, n: int) -> DocLine | None:
        lines = self._lines.get(path, [])
        return DocLine(path, n, lines[n - 1]) if 1 <= n <= len(lines) else None

    def window(self, path: str, start_line: int, size: int) -> list[DocLine]:
        start = max(start_line, 1)
        return self.lines(path)[start - 1 : start - 1 + max(size, 0)]

    def search(self, query: str, limit: int) -> list[DocLine]:
        """Lines containing the query; failing that, lines with its distinctive words."""
        needle = query.casefold().strip()
        if not needle:
            return []
        every = [doc for path in self._lines for doc in self.lines(path)]
        found = [doc for doc in every if needle in doc.text.casefold()]
        if not found:
            tokens = _distinctive(needle)
            scored = [(sum(t in doc.text.casefold() for t in tokens), doc) for doc in every]
            found = [doc for score, doc in sorted(scored, key=lambda s: -s[0]) if score]
        return found[: max(limit, 0)]

    def heading(self, path: str, n: int) -> str:
        headings = self._headings.get(path, [])
        return headings[n - 1] if 1 <= n <= len(headings) else ""

    def passage(self, path: str, n: int) -> str:
        """The table row, list item or paragraph around a line, plus its nearest heading."""
        lines = self._lines.get(path, [])
        if not 1 <= n <= len(lines):
            return ""
        first = last = n - 1
        if not _is_row(lines[first]):
            while first > 0 and not _starts_block(lines[first]) and _joins(lines[first - 1]):
                first -= 1
            while (
                last + 1 < len(lines)
                and _joins(lines[last + 1])
                and not _starts_block(lines[last + 1])
            ):
                last += 1
        return "\n".join([self.heading(path, n), *lines[first : last + 1]])


def _distinctive(query: str) -> list[str]:
    words = (word.strip(".,:;!?()'\"`|*") for word in query.split())
    return [
        w
        for w in words
        if (len(w) >= 2 and re.search(r"[\d_.\-/]", w)) or (len(w) >= 5 and w not in _STOP_WORDS)
    ]


def _is_row(line: str) -> bool:
    return line.lstrip().startswith("|")


def _joins(line: str) -> bool:
    return bool(line.strip()) and not _is_row(line) and not _HEADING.match(line)


def _starts_block(line: str) -> bool:
    return bool(_LIST_ITEM.match(line) or _HEADING.match(line))


def _nearest_headings(lines: list[str]) -> list[str]:
    headings, current, fenced = [], "", False
    for line in lines:
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced and _HEADING.match(line):
            current = line.strip()
        headings.append(current)
    return headings


class Hits(list[Hit]):
    """A list of hits that says how many were left out by the cap."""

    omitted: int = 0


def _match(change: Change, store: DocStore, doc: DocLine) -> str | None:
    # A renamed key keeps its value, so lines that only state the value are still right.
    if change.kind != ChangeKind.KEY_RENAMED:
        # A generic number with the right unit is worth a look on its own.
        duration = duration_pattern(change)
        if duration and duration.search(doc.text):
            return change.old_value
        if change_value_pattern(change).search(doc.text):
            context = f"{store.passage(doc.path, doc.line)}\n{store.heading(doc.path, doc.line)}"
            if not is_generic_value(change.old_value) or mentions_key(change, context):
                return change.old_value
    for form in key_forms(change.key, loose=False):
        found = form.search(doc.text)
        if found:
            return found.group()
    return None


def find_hits(changes: list[Change], store: DocStore) -> Hits:
    per_change = []
    for change in changes:
        found = []
        for path in store.paths:
            if is_history(path):
                continue
            for doc in store.lines(path):
                matched = _match(change, store, doc)
                if matched is None or names_other_key(change, doc.text):
                    continue
                if not is_up_to_date(change, doc.text):
                    found.append(Hit(change, doc, matched))
        found.sort(key=lambda h: h.matched != h.change.old_value)  # value matches first
        per_change.append(found)

    # Round-robin so one noisy change cannot push the others out of the cap.
    total = sum(map(len, per_change))
    picked: list[tuple[int, int, Hit]] = []
    rank = 0
    while len(picked) < min(total, MAX_HITS):
        for index, found in enumerate(per_change):
            if rank < len(found) and len(picked) < MAX_HITS:
                picked.append((index, rank, found[rank]))
        rank += 1
    hits = Hits(hit for _, _, hit in sorted(picked, key=lambda p: (p[0], p[1])))
    hits.omitted = total - len(hits)
    return hits
