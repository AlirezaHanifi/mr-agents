"""Measure the code review agent against its scenarios and against a review without a model."""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..config import LLMSettings
from ..llm import OpenAIClient
from ..models import MergeRequest, Outcome
from ..scenarios import load_base
from .agent import ReviewReport, review, review_with
from .candidates import Candidate
from .rules import RULES
from .scenarios import ReviewCase, expected_places, load_cases, merge_request

# Set before the first run.
MIN_PRECISION = 0.80
MIN_RECALL = 0.70
MAX_FALSE_ALARMS = 0.20  # share of quiet cases with a comment

_SENSITIVE_WORD = re.compile(
    r"password|passwd|secret|token|api_?key|card|email|phone|address", re.IGNORECASE
)


def baseline(mr: MergeRequest) -> ReviewReport:
    """What a linter would do: report every match; for logs, look for a sensitive word."""

    def judge(candidate: Candidate) -> str:
        rule = RULES[candidate.rule]
        fires = rule.id != "sensitive-log" or _SENSITIVE_WORD.search(candidate.statement)
        return next(a for a in rule.answers if (a in rule.report) == bool(fires))

    return review_with(mr, judge)


@dataclass(frozen=True)
class Result:
    case: ReviewCase
    report: ReviewReport
    right: int
    wrong: int
    missed: int


def run_case(
    base: dict[str, str], case: ReviewCase, reviewer: Callable[[MergeRequest], ReviewReport]
) -> Result:
    report = reviewer(merge_request(base, case))
    expected = expected_places(base, case)
    reported = {(i.path, i.line, i.rule) for i in report.issues}
    return Result(
        case, report, len(reported & expected), len(reported - expected), len(expected - reported)
    )


@dataclass(frozen=True)
class Metrics:
    right: int
    reported: int
    expected: int
    quiet: int
    false_alarms: int
    failed: int
    median_seconds: float
    max_seconds: float

    def passes(self) -> bool:
        return (
            self.failed == 0
            and self.right >= MIN_PRECISION * self.reported
            and self.right >= MIN_RECALL * self.expected
            and self.false_alarms <= MAX_FALSE_ALARMS * self.quiet
        )


def summarize(results: list[Result]) -> Metrics:
    seconds = sorted(r.report.seconds for r in results)
    quiet = [r for r in results if not r.right + r.missed]
    return Metrics(
        right=sum(r.right for r in results),
        reported=sum(r.right + r.wrong for r in results),
        expected=sum(r.right + r.missed for r in results),
        quiet=len(quiet),
        false_alarms=sum(r.wrong > 0 for r in quiet),
        failed=sum(r.report.outcome is Outcome.MODEL_ERROR for r in results),
        median_seconds=seconds[len(seconds) // 2],
        max_seconds=seconds[-1],
    )


def _row(name: str, m: Metrics) -> str:
    return (
        f"| {name} | {m.right}/{m.reported} | {m.right}/{m.expected} "
        f"| {m.false_alarms}/{m.quiet} | {m.failed} "
        f"| {m.median_seconds:.1f}s / {m.max_seconds:.1f}s |"
    )


def _case_line(result: Result) -> str:
    verdict = "ok" if not result.wrong and not result.missed else "DIFFERS"
    return (
        f"{result.case.name:<30} {verdict:<8} {result.right} right, {result.wrong} wrong, "
        f"{result.missed} missed, {result.report.seconds:.1f}s"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="eval --agent code-review")
    parser.add_argument("--baseline-only", action="store_true")
    parser.add_argument("--holdout", action="store_true", help="for a final number, never to tune")
    parser.add_argument("--case", help="run one case")
    parser.add_argument("--details", action="store_true", help="show every reported place")
    parser.add_argument("--scenarios", type=Path, default=Path(__file__).parents[3] / "scenarios")
    parser.add_argument("--out", type=Path, default=Path(".run/eval/code-review"))
    args = parser.parse_args(argv)

    base = load_base(args.scenarios)
    cases = [c for c in load_cases(args.scenarios, args.holdout) if args.case in (None, c.name)]
    if not cases:
        parser.error(f"no case named {args.case!r}")

    def run(name: str, reviewer: Callable[[MergeRequest], ReviewReport]) -> list[Result]:
        print(f"\n{name}")
        results = []
        for case in cases:
            result = run_case(base, case, reviewer)
            results.append(result)
            print(_case_line(result), flush=True)
            if args.details:
                for issue in result.report.issues + result.report.cleared:
                    print(f"    {issue.rule} {issue.path}:{issue.line} -> {issue.answer}")
        return results

    rows = [
        "| | right/reported | right/expected | false alarms/quiet | failed | median / longest |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    everything = {"baseline": run("baseline (no model)", baseline)}
    passed = True
    if not args.baseline_only:
        client = OpenAIClient(LLMSettings.from_env())
        everything["agent"] = run("agent", lambda mr: review(mr, client))
        metrics = summarize(everything["agent"])
        passed = metrics.passes()
        rows.append(_row("agent", metrics))
    rows.append(_row("baseline", summarize(everything["baseline"])))
    table = "\n".join(rows)
    print(f"\n{table}")
    if not args.baseline_only:
        print("\nPASS" if passed else "\nFAIL: a threshold is not met")
    if args.case is None:
        out = args.out / "holdout" if args.holdout else args.out
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.md").write_text(table + "\n", encoding="utf-8")
        (out / "results.json").write_text(
            json.dumps(
                {
                    name: [
                        {
                            "case": r.case.name,
                            "right": r.right,
                            "wrong": r.wrong,
                            "missed": r.missed,
                            "issues": [vars(i) for i in r.report.issues],
                            "cleared": [vars(i) for i in r.report.cleared],
                        }
                        for r in results
                    ]
                    for name, results in everything.items()
                },
                indent=1,
            ),
            encoding="utf-8",
        )
    return 0 if passed else 1
