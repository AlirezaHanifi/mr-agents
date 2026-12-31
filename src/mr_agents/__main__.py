"""Command line: mr-agents agent|report|eval. The first two run in GitLab CI jobs."""

from __future__ import annotations

import sys

from .config import ConfigError

USAGE = "usage: mr-agents agent NAME | report NAME... | eval [--agent NAME] [eval options]"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    command, rest = (args[0], args[1:]) if args else ("", [])
    try:
        if command == "eval" and rest[:2] == ["--agent", "code-review"]:
            from .code_review.evaluate import main as evaluate_review

            return evaluate_review(rest[2:])
        if command == "eval":
            if rest[:2] == ["--agent", "doc-drift"]:
                rest = rest[2:]
            from .doc_drift.evaluate import main as evaluate

            return evaluate(rest) or 0
        if (command == "agent" and len(rest) == 1) or (command == "report" and rest):
            from .jobs import agent_job, report_job
            from .registry import select

            agents = select(rest)
            return agent_job(agents[0]) if command == "agent" else report_job(agents)
    except ConfigError as error:
        print(f"configuration error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
