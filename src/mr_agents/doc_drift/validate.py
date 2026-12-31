"""The gate between the model and the comment. Pure code: assume the model is hostile."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from difflib import SequenceMatcher

from ..models import Change, ChangeKind, DocLine, Finding, Rejection, Verdict
from .docs import (
    DocStore,
    change_value_pattern,
    is_history,
    key_pattern,
    mentions,
    names_other_key,
    value_pattern,
)
from .replace import changes_in_line, is_literal, literal_replacement, substitute

MIN_SIMILARITY = 0.6
MAX_NEW_WORDS = 4
MAX_REPLACEMENT = 1000
_EXTRA_LENGTH = 40

_PREFIX = re.compile(r"^\s*(?:(?:#{1,6}|[-*+]|\d+[.)]|>)\s+(?:\[[ xX]\]\s+)?)*")
_TOKEN = re.compile(r"""[^\s`|*()\[\]{},;"'!?]+""")
_IDENTIFIER = re.compile(r"\d|[_./\\:=@$<>&#%~^+\-]|(?<=\w)[A-Z]")
_NUMBER = re.compile(r"\d+(?:[.,_]\d+)*")
_CODE_SPAN = re.compile(r"`([^`]*)`")
# Constructs that may only be reused from the old line or the new value.
_ACTIVE = (
    re.compile(r"(?:[a-z][a-z0-9+.\-]*://|www\.|mailto:|data:|javascript:)\S*", re.IGNORECASE),
    re.compile(r"@[\w.\-/]+"),
    re.compile(r"<[^>]*>?|&#?\w+;"),
    re.compile(r"!\["),
    re.compile(r"\]\([^)]*\)?|\]\[[^\]]*\]"),
)
_SMALL = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {
    word: value * 10
    for value, word in enumerate(
        "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2
    )
}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 10**6, "billion": 10**9}
_NUMBER_WORD = "|".join((*_SMALL, *_TENS, *_SCALES))
_SPELLED = re.compile(
    rf"\b(?:{_NUMBER_WORD})(?:(?:[\s\-]+(?:and[\s\-]+)?)(?:{_NUMBER_WORD}))*\b", re.IGNORECASE
)
_QUANTITY_WORDS = re.compile(
    r"\b(?:half|quarter|twice|thrice|double|triple|dozen|unlimited|infinite)\b", re.IGNORECASE
)


def validate(
    findings: list[Finding], changes: list[Change], store: DocStore
) -> tuple[list[Finding], list[Rejection]]:
    accepted: dict[tuple[str, int], Finding] = {}
    rejected: list[Rejection] = []
    for finding in findings:
        if finding.verdict == Verdict.HISTORICAL:
            continue
        checked, rule = _check(finding, changes, store)
        if rule:
            rejected.append(Rejection(checked, rule))
            continue
        where = (checked.doc.path, checked.doc.line)
        kept = accepted.get(where)
        if kept is None or (kept.verdict != Verdict.STALE and checked.verdict == Verdict.STALE):
            accepted[where] = checked
    return [accepted[where] for where in sorted(accepted)], rejected


def _check(finding: Finding, changes: list[Change], store: DocStore) -> tuple[Finding, str]:
    """The finding with its real doc line, and the id of the first rule it breaks."""
    if finding.change not in changes:
        return finding, "unknown-change"
    if finding.doc.path not in store.paths:
        return finding, "unknown-doc"
    if is_history(finding.doc.path):
        return finding, "history-doc"
    doc = _locate(finding.doc, store)
    if doc is None:
        return finding, "quote-mismatch"
    finding = replace(finding, doc=doc)
    if not mentions(finding.change, store.passage(doc.path, doc.line)):
        return finding, "no-mention"
    if finding.change.kind == ChangeKind.KEY_REMOVED:
        return replace(finding, verdict=Verdict.REVERIFY, replacement=None), ""
    if names_other_key(finding.change, doc.text):
        return finding, "other-key"
    if finding.verdict != Verdict.STALE:
        if finding.change.kind == ChangeKind.VALUE_CHANGED and not is_literal(
            doc.text, finding.change
        ):
            return finding, "no-old-value"  # nothing to re-check: the line claims no value
        return replace(finding, replacement=None), ""
    return _check_stale(finding, changes)


def _check_stale(finding: Finding, changes: list[Change]) -> tuple[Finding, str]:
    old = finding.doc.text
    new = literal_replacement(old, finding.change, changes)
    if new is None:  # the model's own wording, only when nothing can be substituted
        proposed = (finding.replacement or "").strip()
        if not proposed:
            return finding, "no-replacement"
        if len(proposed.splitlines()) > 1:
            return finding, "multiline"
        lead = old[: len(old) - len(old.lstrip())]
        new = lead + proposed + old[len(old.rstrip()) :]
    finding = replace(finding, replacement=new)
    return finding, _check_replacement(old, new, finding.change, changes)


def _locate(claimed: DocLine, store: DocStore) -> DocLine | None:
    quote = claimed.text.strip()
    if not quote:
        return None
    real = store.line(claimed.path, claimed.line)
    if real is not None and real.text.strip() == quote:
        return real
    same = [d for d in store.lines(claimed.path) if d.text.strip() == quote]
    return same[0] if len(same) == 1 else None


def _check_replacement(old: str, new: str, change: Change, changes: list[Change]) -> str:
    if new.strip() == old.strip():
        return "same-text"
    if len(new.splitlines()) > 1:
        return "multiline"
    # A line can state several changed values, and one replacement must fix all of them.
    present = changes_in_line(old, change, changes)
    added = [text for c in present for text in (c.new_value, c.new_key) if text]
    updated = substitute(old, present)
    extra = sum(map(len, added))
    if len(new) > min(len(old) + extra + _EXTRA_LENGTH, max(MAX_REPLACEMENT, len(old) + extra)):
        return "too-long"
    if any(unicodedata.category(ch) in ("Cc", "Cf") and ch != "\t" and ch not in old for ch in new):
        return "new-content"
    if not _same_structure(old, new):
        return "structure"
    similarity = max(
        SequenceMatcher(None, base, new, autojunk=False).ratio() for base in (old, updated)
    )
    if similarity < MIN_SIMILARITY:
        return "structure"
    if _still_old(new, present):
        return "still-old"
    if _introduces_content(old, new, updated, added):
        return "new-content"
    return ""


def _same_structure(old: str, new: str) -> bool:
    before, after = _PREFIX.match(old), _PREFIX.match(new)
    assert before and after  # the pattern also matches the empty string
    if before.group() != after.group():
        return False
    for marker in ("```", "~~~", "|"):
        if new.lstrip().startswith(marker) != old.lstrip().startswith(marker):
            return False
    if old.lstrip().startswith("|"):
        cells = re.compile(r"(?<!\\)\|")
        return len(cells.findall(old)) == len(cells.findall(new))
    return True


def _tokens(text: str) -> set[str]:
    return {token.strip(".:") for token in _TOKEN.findall(text)} - {""}


def _numbers(text: str) -> set[str]:
    return {number.replace(",", "").replace("_", "") for number in _NUMBER.findall(text)}


def _spelled_value(phrase: str) -> int:
    total = current = 0
    for word in re.split(r"[\s\-]+", phrase.lower()):
        if word in _SMALL or word in _TENS:
            current += _SMALL.get(word, _TENS.get(word, 0))
        elif word == "hundred":
            current = max(current, 1) * 100
        elif word in _SCALES:
            total += max(current, 1) * _SCALES[word]
            current = 0
    return total + current


def _spelled(text: str) -> set[str]:
    return {str(_spelled_value(match)) for match in _SPELLED.findall(text)}


def _introduces_content(old: str, new: str, updated: str, added: list[str]) -> bool:
    sources = [old, updated, *added]
    for pattern in _ACTIVE:
        allowed = {m for source in sources for m in pattern.findall(source)}
        if any(match not in allowed for match in pattern.findall(new)):
            return True
    known_numbers = set().union(*(_numbers(s) | _spelled(s) for s in (old, *added)))
    if (_numbers(new) | _spelled(new)) - known_numbers:
        return True
    quantities = {w.lower() for s in sources for w in _QUANTITY_WORDS.findall(s)}
    if any(w.lower() not in quantities for w in _QUANTITY_WORDS.findall(new)):
        return True
    known = set().union(*map(_tokens, sources))
    lowered = {token.lower() for token in known}
    plain_words = 0
    for token in _tokens(new) - known:
        if _SPELLED.fullmatch(token):
            continue
        if _IDENTIFIER.search(token):
            return True
        plain_words += token.lower() not in lowered
    if plain_words > MAX_NEW_WORDS:
        return True
    # A new code span reads as something to type, so it may hold nothing new at all.
    return any(not _tokens(span) <= known for span in _CODE_SPAN.findall(new))


def _still_old(new: str, changes: list[Change]) -> bool:
    # Cut the new texts out first: "1.0" is legitimately inside "1.0-alpine".
    remainder = new
    added = [t for c in changes for t in (c.new_value, c.new_key) if t]
    for text in sorted(added, key=len, reverse=True):
        remainder = value_pattern(text).sub(" ", remainder)
    for change in changes:
        if change.kind == ChangeKind.KEY_RENAMED:
            if key_pattern(change.key).search(remainder):
                return True
        elif change_value_pattern(change).search(remainder):
            return True
    return False
