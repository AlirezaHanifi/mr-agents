"""The agents. Adding one means an entry here and a job in ci/merge-request-agents.yml.

The jobs do the shared work: read the merge request, call the model, publish to GitLab. An
agent only turns a merge request into a report, and that report into a card and, if it likes,
threads at lines of the diff.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from .code_review import agent as review_agent
from .code_review import render as review_render
from .config import ConfigError
from .doc_drift import render
from .doc_drift.pipeline import analyze
from .llm import ChatClient
from .models import Finding, MergeRequest, Outcome, Report
from .publish import Thread
from .report import Card


class AnyReport(Protocol):
    outcome: Outcome
    steps: int
    seconds: float
    error: str


@dataclass(frozen=True)
class Agent:
    name: str
    purpose: str  # shown under its name on every merge request
    analyze: Callable[[MergeRequest, ChatClient, int], Any]
    card: Callable[[Any], Card]
    describe: Callable[[Any], dict[str, Any]]  # extra fields for the result file
    explain: Callable[[Any], list[str]]  # lines for the log
    threads: Callable[[Any], list[Thread]] | None = None


def _describe_docs(report: Report) -> dict[str, Any]:
    """Model reasons go here and nowhere else."""
    return {
        "findings": [_finding(finding) for finding in report.findings],
        "rejections": [{"rule": r.rule, **_finding(r.finding)} for r in report.rejected],
    }


def _finding(finding: Finding) -> dict[str, Any]:
    return {
        "path": finding.doc.path,
        "line": finding.doc.line,
        "text": finding.doc.text,
        "key": finding.change.key,
        "verdict": str(finding.verdict),
        "replacement": finding.replacement,
        "reason": finding.reason,
    }


def _explain_docs(report: Report) -> list[str]:
    changes = ", ".join(f"{change.full_key!r}" for change in report.changes) or "none"
    return [
        f"changed settings: {changes}",
        f"doc lines that mention them: {len(report.hits)}, model calls: {report.steps}",
        *(f"{f.verdict}: {f.doc.path!r} line {f.doc.line}" for f in report.findings),
    ]


def _describe_review(report: review_agent.ReviewReport) -> dict[str, Any]:
    """Places and answers only: the matched line may hold a secret."""
    return {
        "findings": [vars(issue) for issue in report.issues],
        "cleared": [vars(issue) for issue in report.cleared],
        "unchecked": report.unchecked,
    }


def _explain_review(report: review_agent.ReviewReport) -> list[str]:
    matched = len(report.issues) + len(report.cleared) + report.unchecked
    return [
        f"lines that match a rule: {matched}, model calls: {report.steps}",
        *(f"{i.rule}: {i.path!r} line {i.line} ({i.answer})" for i in report.issues),
        *(f"fine: {i.path!r} line {i.line}, {i.rule} ({i.answer})" for i in report.cleared),
    ]


AGENTS = {
    agent.name: agent
    for agent in (
        Agent(
            name="doc-drift",
            purpose="docs that a config change makes wrong",
            analyze=analyze,
            card=render.card,
            describe=_describe_docs,
            explain=_explain_docs,
        ),
        Agent(
            name="code-review",
            purpose="lost errors, sensitive logs, unsafe SQL, secrets",
            analyze=review_agent.review,
            card=review_render.card,
            threads=review_render.threads,
            describe=_describe_review,
            explain=_explain_review,
        ),
    )
}


def select(names: Sequence[str]) -> tuple[Agent, ...]:
    unknown = [name for name in names if name not in AGENTS]
    if unknown:
        raise ConfigError(f"unknown agent {unknown[0]!r}: choose from {', '.join(AGENTS)}")
    return tuple(AGENTS[name] for name in names)
