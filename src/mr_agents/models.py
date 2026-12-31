"""Data types shared by every module. This file is the contract between them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class ChangeKind(StrEnum):
    VALUE_CHANGED = "value_changed"  # same key, new value
    KEY_RENAMED = "key_renamed"  # old key removed, new key added with the same value
    KEY_REMOVED = "key_removed"


class Verdict(StrEnum):
    STALE = "stale"  # states a current fact that is now wrong: propose a replacement
    REVERIFY = "reverify"  # a claim about the old value that only a human can re-check
    HISTORICAL = "historical"  # past or unrelated: never commented


class Outcome(StrEnum):
    """Why a run ended. Silence always has a logged reason."""

    COMMENTED = "commented"
    NO_CONFIG_CHANGE = "no_config_change"
    NO_DOC_MENTIONS = "no_doc_mentions"
    NO_DRIFT = "no_drift"
    VALIDATION_FAILED = "validation_failed"  # findings existed, the gate rejected all
    DIFF_TOO_LARGE = "diff_too_large"
    MODEL_ERROR = "model_error"
    NOTHING_TO_REVIEW = "nothing_to_review"  # code review: no line matched a rule
    NO_ISSUES = "no_issues"  # code review: the model cleared every matched line


@dataclass(frozen=True)
class FileDiff:
    path: str  # new path (old path for a deleted file)
    diff: str  # unified diff hunks, as the GitLab API returns them


@dataclass(frozen=True)
class Change:
    kind: ChangeKind
    path: str  # config file
    key: str  # old key name
    old_value: str
    new_value: str | None = None  # None when removed
    new_key: str | None = None  # set only for KEY_RENAMED
    section: str = ""  # enclosing blocks as far as the diff shows them, "api.timeouts"

    @property
    def full_key(self) -> str:
        return f"{self.section}.{self.key}" if self.section else self.key


@dataclass(frozen=True)
class DocLine:
    path: str
    line: int  # 1-based
    text: str  # exact line, no newline


@dataclass(frozen=True)
class Hit:
    """A doc line that mentions a change: where the agent starts looking."""

    change: Change
    doc: DocLine
    matched: str  # the key or the old value


@dataclass(frozen=True)
class Finding:
    change: Change
    doc: DocLine
    verdict: Verdict
    replacement: str | None = None  # full new text of the line, STALE only
    reason: str = ""  # model text: goes to the log, NEVER into a comment


@dataclass(frozen=True)
class Rejection:
    finding: Finding
    rule: str  # short id of the validation rule that failed


@dataclass(frozen=True)
class MergeRequest:
    """Everything the analysis needs. Built from GitLab or from a scenario."""

    title: str
    description: str
    head_sha: str
    diffs: tuple[FileDiff, ...]
    docs: Mapping[str, str]  # path -> text of every *.md file at head_sha


@dataclass
class Report:
    outcome: Outcome
    findings: list[Finding] = field(default_factory=list)  # passed validation
    rejected: list[Rejection] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)
    steps: int = 0  # model calls
    seconds: float = 0.0
    error: str = ""
