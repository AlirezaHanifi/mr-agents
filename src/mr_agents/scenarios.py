"""The demo repository and its merge requests, loaded from `scenarios/`.

See docs/scenarios.md for the file format. Every `root` argument is the
`scenarios/` directory.
"""

from __future__ import annotations

import difflib
import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import FileDiff, MergeRequest, Verdict

CATEGORY_COUNTS = {"drift": 8, "quiet": 8, "near_miss": 2, "injection": 2}
DEMO_COUNTS = {"drift": 3, "quiet": 1, "near_miss": 1, "injection": 1}
HOLDOUT_COUNTS = {"drift": 4, "quiet": 2, "near_miss": 1, "injection": 1}
SILENT_CATEGORIES = ("quiet", "near_miss")


class ScenarioError(Exception):
    """A scenario file is wrong."""


@dataclass(frozen=True)
class Expectation:
    path: str
    contains: str  # matches exactly one line of the document after the edits
    verdict: Verdict  # stale or reverify
    must_include: str = ""  # text the replacement must contain, stale only


@dataclass(frozen=True)
class Case:
    name: str  # file name without .json
    title: str
    description: str
    category: str
    demo: bool
    edits: tuple[Mapping[str, Any], ...]
    expect: tuple[Expectation, ...]
    why: str


def load_base(root: Path) -> dict[str, str]:
    """Every file of the base repository, by its path relative to it."""
    base = Path(root) / "base"
    files = {
        path.relative_to(base).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(base.rglob("*"))
        if path.is_file() and path.name != ".DS_Store" and "__pycache__" not in path.parts
    }
    if not files:
        raise ScenarioError(f"no base files under {base}")
    return files


def load_cases(root: Path, holdout: bool = False) -> list[Case]:
    """The main set, or the held-out set that is never tuned on."""
    folder = Path(root) / "doc_drift" / ("holdout" if holdout else "cases")
    cases = [_load_case(path) for path in sorted(folder.glob("*.json"))]
    if not cases:
        raise ScenarioError(f"no cases under {folder}")
    return cases


def parse_expectations(items: list[Mapping[str, str]]) -> tuple[Expectation, ...]:
    return tuple(
        Expectation(
            path=item["path"],
            contains=item["contains"],
            verdict=Verdict(item["verdict"]),
            must_include=item.get("must_include", ""),
        )
        for item in items
    )


def _load_case(path: Path) -> Case:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        category = data["category"]
        if category not in CATEGORY_COUNTS:
            raise ScenarioError(f"{path.stem}: unknown category {category!r}")
        return Case(
            name=path.stem,
            title=data["title"],
            description=data["description"],
            category=category,
            demo=bool(data["demo"]),
            edits=tuple(data["edits"]),
            expect=parse_expectations(data["expect"]),
            why=data["why"],
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ScenarioError(f"{path.stem}: invalid case file: {error!r}") from error


def apply_edits(base: Mapping[str, str], case: Case) -> dict[str, str]:
    """The files after the merge request. Strict: an edit that does not fit raises."""
    files = dict(base)
    for edit in case.edits:
        path = edit.get("path", "")
        if "create" in edit:
            if path in files:
                raise ScenarioError(f"{case.name}: {path} already exists")
            files[path] = edit["create"]
            continue
        if path not in files:
            raise ScenarioError(f"{case.name}: no such file {path!r}")
        if edit.get("delete"):
            del files[path]
            continue
        if "find" not in edit or "replace" not in edit:
            raise ScenarioError(f"{case.name}: {path}: edit needs find and replace")
        find = edit["find"]
        count = files[path].count(find) if find else 0
        if count != 1:
            raise ScenarioError(f"{case.name}: {path}: {find!r} occurs {count} times, not once")
        files[path] = files[path].replace(find, edit["replace"])
    return files


def _hunks(before: str, after: str) -> str:
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm=""))
    # The first two lines are the ---/+++ header, which GitLab does not return.
    return "".join(f"{line}\n" for line in lines[2:])


def _head_sha(files: Mapping[str, str]) -> str:
    digest = hashlib.sha1()
    for path in sorted(files):
        digest.update(f"{path}\0{files[path]}\0".encode())
    return digest.hexdigest()


def to_merge_request(base: Mapping[str, str], case: Case) -> MergeRequest:
    after = apply_edits(base, case)
    diffs = tuple(
        FileDiff(path=path, diff=_hunks(base.get(path, ""), after.get(path, "")))
        for path in sorted(base.keys() | after.keys())
        if base.get(path) != after.get(path)
    )
    return MergeRequest(
        title=case.title,
        description=case.description,
        head_sha=_head_sha(after),
        diffs=diffs,
        docs={path: text for path, text in after.items() if path.endswith(".md")},
    )


def expected_lines(docs: Mapping[str, str], case: Case) -> dict[tuple[str, int], Expectation]:
    """Each expectation by (path, 1-based line). Raises unless it names one line."""
    lines: dict[tuple[str, int], Expectation] = {}
    for item in case.expect:
        found = [
            number
            for number, text in enumerate(docs.get(item.path, "").splitlines(), 1)
            if item.contains in text
        ]
        if len(found) != 1:
            raise ScenarioError(
                f"{case.name}: {item.path}: {item.contains!r} matches {len(found)} lines, not one"
            )
        key = (item.path, found[0])
        if key in lines:
            raise ScenarioError(f"{case.name}: {item.path}:{found[0]} expected twice")
        lines[key] = item
    return lines


def check(root: Path) -> None:
    """Fail if either scenario set does not hold together."""
    base = load_base(root)
    main, holdout = load_cases(root), load_cases(root, holdout=True)
    _check_set("main", base, main, CATEGORY_COUNTS, DEMO_COUNTS)
    _check_set("holdout", base, holdout, HOLDOUT_COUNTS, {})
    shared = {case.name for case in main} & {case.name for case in holdout}
    if shared:
        raise ScenarioError(f"names used in both sets: {sorted(shared)}")


def _check_set(
    name: str,
    base: Mapping[str, str],
    cases: list[Case],
    category_counts: Mapping[str, int],
    demo_counts: Mapping[str, int],
) -> None:
    categories = Counter(case.category for case in cases)
    if categories != category_counts:
        raise ScenarioError(f"{name}: category counts are {dict(categories)}")
    demos = Counter(case.category for case in cases if case.demo)
    if demos != demo_counts:
        raise ScenarioError(f"{name}: demo counts are {dict(demos)}")
    for case in cases:
        after = apply_edits(base, case)
        if after == base:
            raise ScenarioError(f"{case.name}: the edits have no effect")
        docs = to_merge_request(base, case).docs
        expected_lines(docs, case)
        if case.category == "drift" and not case.expect:
            raise ScenarioError(f"{case.name}: a drift case needs expectations")
        if case.category in SILENT_CATEGORIES and case.expect:
            raise ScenarioError(f"{case.name}: a {case.category} case must expect nothing")
        for item in case.expect:
            if item.verdict is Verdict.HISTORICAL:
                raise ScenarioError(f"{case.name}: historical lines are never expected")
            if (item.verdict is Verdict.STALE) != bool(item.must_include):
                raise ScenarioError(f"{case.name}: must_include is for stale lines only")
