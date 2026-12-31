"""Command line: python -m doc_drift_agent run|once|eval."""

from __future__ import annotations

import sys

from .config import ConfigError

USAGE = "usage: python -m doc_drift_agent run|once|eval [eval options]"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    command, rest = (args[0], args[1:]) if args else ("", [])
    try:
        if command == "eval":
            from .evaluate import main as evaluate

            return evaluate(rest) or 0
        if command in ("run", "once") and not rest:
            from .service import run

            return run(once=command == "once")
    except ConfigError as error:
        print(f"configuration error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
