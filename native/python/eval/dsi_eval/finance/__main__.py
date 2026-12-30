"""Commands of the financial evaluation. See `finance/README.md` for the line format."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..core.canonical import indented
from ..core.errors import EXIT, DsiError
from .judge import judge
from .vectors import write

_JUDGED = {"agrees": "ok", "differs": "failed", "incomplete": "abstained"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m dsi_eval.finance")
    commands = parser.add_subparsers(dest="command", required=True)
    vectors = commands.add_parser("vectors", help="write cases.jsonl and expected.jsonl")
    vectors.add_argument("--seed", required=True)
    vectors.add_argument("--count", type=int, required=True)
    vectors.add_argument("--suite", choices=("all", "seizure-releases"), default="all")
    vectors.add_argument("--out", type=Path, required=True, help="a folder without these two files")
    judged = commands.add_parser("judge", help="compare the results of an engine with the oracle")
    judged.add_argument("--cases", type=Path, required=True)
    judged.add_argument("--results", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "vectors":
            print(indented(write(args.out, args.seed, args.count, suite=args.suite)))
            return EXIT["ok"]
        report = judge(args.cases, args.results)
        print(indented(report))
        return EXIT[_JUDGED[report["status"]]]
    except DsiError as e:
        print(f"{e.kind}: {e}", file=sys.stderr)
        return e.exit
    except OSError:
        print("usage: file_not_readable", file=sys.stderr)
        return EXIT["usage"]


if __name__ == "__main__":
    sys.exit(main())
