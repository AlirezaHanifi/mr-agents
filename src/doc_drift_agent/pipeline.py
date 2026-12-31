"""One merge request in, one report out. No I/O except model calls."""

from __future__ import annotations

import logging
import time
from typing import Any

from .agent import AgentError, run_agent
from .changes import changed_line_count, extract_changes
from .docs import DocStore, find_hits
from .llm import AssistantMessage, ChatClient, LLMError
from .models import MergeRequest, Outcome, Report
from .validate import validate

# The team's limit for a merge request is 400 lines; beyond this we do not even try.
MAX_CHANGED_LINES = 2000

log = logging.getLogger(__name__)


class _Counting:
    """Counts model calls, also for runs that end in an error."""

    def __init__(self, client: ChatClient) -> None:
        self._client = client
        self.calls = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] | None = None,
    ) -> AssistantMessage:
        self.calls += 1
        return self._client.chat(messages, tools, tool_choice=tool_choice)


def analyze(
    mr: MergeRequest,
    client: ChatClient,
    max_steps: int,
    max_changed_lines: int = MAX_CHANGED_LINES,
) -> Report:
    started = time.monotonic()
    report = _analyze(mr, _Counting(client), max_steps, max_changed_lines)
    report.seconds = time.monotonic() - started
    return report


def _analyze(mr: MergeRequest, client: _Counting, max_steps: int, max_changed_lines: int) -> Report:
    if changed_line_count(mr.diffs) > max_changed_lines:
        return Report(Outcome.DIFF_TOO_LARGE)
    changes = extract_changes(mr.diffs)
    if not changes:
        return Report(Outcome.NO_CONFIG_CHANGE)
    store = DocStore(mr.docs)
    hits = find_hits(changes, store)
    if not hits:
        return Report(Outcome.NO_DOC_MENTIONS, changes=changes)
    if hits.omitted:
        log.warning("%d doc hits over the cap were not checked", hits.omitted)
    report = Report(Outcome.NO_DRIFT, changes=changes, hits=list(hits))
    try:
        result = run_agent(mr, changes, report.hits, store, client, max_steps)
    except (LLMError, AgentError) as error:
        report.outcome, report.error = Outcome.MODEL_ERROR, str(error)
        report.steps = client.calls
        return report
    report.steps = result.steps
    if result.undecided:
        report.error = f"no verdict for {result.undecided} doc lines"
        log.warning("%s", report.error)
    report.findings, report.rejected = validate(result.findings, changes, store)
    if report.findings:
        report.outcome = Outcome.COMMENTED
    elif result.undecided:
        report.outcome = Outcome.MODEL_ERROR  # not checked is not the same as no drift
    elif report.rejected:
        report.outcome = Outcome.VALIDATION_FAILED
    return report
