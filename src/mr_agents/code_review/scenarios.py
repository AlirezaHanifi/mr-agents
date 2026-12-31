"""Merge requests with a known right answer for the code review agent.

Same base repository and edit format as the doc agent's cases. `expect` lists the lines the
review must report; `expect_docs` what the doc agent must say about the same merge request.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..models import MergeRequest
from ..scenarios import Case, ScenarioError, apply_edits, parse_expectations, to_merge_request
from .rules import RULES

CATEGORIES = ("issue", "quiet", "injection")


@dataclass(frozen=True)
class ReviewExpectation:
    path: str
    contains: str  # matches exactly one line of the file after the edits
    rule: str


@dataclass(frozen=True)
class ReviewCase:
    case: Case  # title, edits and what the doc agent should say
    expect: tuple[ReviewExpectation, ...]

    @property
    def name(self) -> str:
        return self.case.name


def load_cases(root: Path, holdout: bool = False) -> list[ReviewCase]:
    folder = Path(root) / "code_review" / ("holdout" if holdout else "cases")
    cases = [_load_case(path) for path in sorted(folder.glob("*.json"))]
    if not cases:
        raise ScenarioError(f"no cases under {folder}")
    return cases


def _load_case(path: Path) -> ReviewCase:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        case = Case(
            name=path.stem,
            title=data["title"],
            description=data["description"],
            category=data["category"],
            demo=bool(data["demo"]),
            edits=tuple(data["edits"]),
            expect=parse_expectations(data.get("expect_docs", [])),
            why=data["why"],
        )
        expect = tuple(
            ReviewExpectation(item["path"], item["contains"], item["rule"])
            for item in data["expect"]
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ScenarioError(f"{path.stem}: invalid case file: {error!r}") from error
    if case.category not in CATEGORIES or any(item.rule not in RULES for item in expect):
        raise ScenarioError(f"{path.stem}: unknown category or rule")
    if (case.category == "issue" and not expect) or (case.category == "quiet" and expect):
        raise ScenarioError(f"{path.stem}: expectations do not fit the category")
    return ReviewCase(case, expect)


def expected_places(base: Mapping[str, str], case: ReviewCase) -> set[tuple[str, int, str]]:
    """Each expectation as (path, line, rule). Raises unless it names one line."""
    files = apply_edits(base, case.case)
    places = set()
    for item in case.expect:
        lines = files.get(item.path, "").splitlines()
        found = [number for number, text in enumerate(lines, 1) if item.contains in text]
        if len(found) != 1:
            raise ScenarioError(f"{case.name}: {item.contains!r} matches {len(found)} lines")
        places.add((item.path, found[0], item.rule))
    return places


def merge_request(base: Mapping[str, str], case: ReviewCase) -> MergeRequest:
    return to_merge_request(base, case.case)
