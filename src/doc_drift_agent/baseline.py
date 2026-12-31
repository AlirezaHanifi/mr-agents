"""The same job without a model: report every line that contains the old text."""

from __future__ import annotations

import time

from .changes import changed_line_count, extract_changes
from .docs import DocStore, is_history, key_pattern
from .models import (
    Change,
    ChangeKind,
    DocLine,
    Finding,
    Hit,
    MergeRequest,
    Outcome,
    Report,
    Verdict,
)
from .pipeline import MAX_CHANGED_LINES
from .replace import is_literal, substitute


def analyze_baseline(mr: MergeRequest) -> Report:
    started = time.monotonic()
    report = _analyze(mr)
    report.seconds = time.monotonic() - started
    return report


def _contains_old(line: str, change: Change) -> bool:
    if change.kind == ChangeKind.KEY_REMOVED:
        return key_pattern(change.key).search(line) is not None
    return is_literal(line, change)


def _judge(doc: DocLine, found: list[Change]) -> Finding:
    removed = [c for c in found if c.kind == ChangeKind.KEY_REMOVED]
    if removed:
        return Finding(removed[0], doc, Verdict.REVERIFY)
    return Finding(found[0], doc, Verdict.STALE, substitute(doc.text, found))


def _analyze(mr: MergeRequest) -> Report:
    if changed_line_count(mr.diffs) > MAX_CHANGED_LINES:
        return Report(Outcome.DIFF_TOO_LARGE)
    changes = extract_changes(mr.diffs)
    if not changes:
        return Report(Outcome.NO_CONFIG_CHANGE)
    store = DocStore(mr.docs)
    report = Report(Outcome.NO_DOC_MENTIONS, changes=changes)
    for path in store.paths:
        if is_history(path):
            continue
        for doc in store.lines(path):
            found = [c for c in changes if _contains_old(doc.text, c)]
            if found:
                report.hits += [Hit(c, doc, c.old_value) for c in found]
                report.findings.append(_judge(doc, found))
    if report.findings:
        report.outcome = Outcome.COMMENTED
    return report
