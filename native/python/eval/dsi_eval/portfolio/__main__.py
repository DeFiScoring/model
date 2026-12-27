"""Commands of the portfolio evaluation. See README.md."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import Any

from ..core.canonical import indented, loads
from ..core.errors import EXIT, DsiError, fail
from ..protocol.values import own
from ..runner.process import ProcessFailure, call_json
from .capabilities import load, register_problems
from .engine import check_engine
from .freshness import case_seed, commit_secret, ledger_problems
from .matrix import current_sets, ledger, matrix
from .retrieval_cases import make, score, served
from .verdict import judge

Json = dict[str, Any]
_ENGINE = {"agrees": "ok", "differs": "failed", "unavailable": "unavailable"}
_VERDICT = {"go": "ok", "defer": "abstained", "stop": "failed"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m dsi_eval.portfolio")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="check the register and the kept case sets")
    shown = commands.add_parser("matrix", help="one row for each capability")
    shown.add_argument("--result", action="append", default=[], metavar="CAPABILITY=FILE")
    secret = commands.add_parser("commit", help="draw a secret into a new private file and print its public commitment")
    for name in ("--secret-file", "--purpose", "--custodian", "--at"):
        secret.add_argument(name, required=True)
    seed = commands.add_parser("seed", help="print the case seed for a frozen candidate")
    for name in ("--secret-file", "--purpose", "--candidate"):
        seed.add_argument(name, required=True)
    engine = commands.add_parser("engine", help="check an engine that reads finance cases on stdin")
    engine.add_argument("--seed", action="append", required=True)
    engine.add_argument("--count", type=int, default=5000)
    engine.add_argument("argv", nargs="+", metavar="COMMAND")
    asked = commands.add_parser("retrieval", help="put fresh questions before a retriever that reads JSON on stdin")
    asked.add_argument("--seed", required=True)
    asked.add_argument("argv", nargs="+", metavar="COMMAND")
    judged = commands.add_parser("judge", help="judge runs against a registered plan")
    judged.add_argument("--plan", type=Path, required=True)
    judged.add_argument("--now", required=True)
    judged.add_argument("--extra", type=Path, help="JSON object with scan, development_digest and reproduction")
    judged.add_argument("runs", nargs="+", type=Path)
    return parser


def _secret(path: str) -> bytes:
    return bytes.fromhex(Path(path).read_text("ascii").strip())


def _new_secret(path: str) -> bytes:
    made = secrets.token_bytes(32)
    try:
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as file:
            file.write(made.hex())
    except FileExistsError:
        fail("refused", "file_exists")
    return made


def _run(args: argparse.Namespace) -> tuple[Json, str]:
    if args.command == "check":
        problems = [*register_problems(load()), *ledger_problems(ledger(), current_sets())]
        return {"problems": problems}, "failed" if problems else "ok"
    if args.command == "matrix":
        given = dict(x.split("=", 1) for x in args.result)
        return matrix({k: loads(Path(v).read_bytes()) for k, v in given.items()}), "ok"
    if args.command == "commit":
        return commit_secret(_new_secret(args.secret_file), purpose=args.purpose, custodian=args.custodian, at=args.at), "ok"
    if args.command == "seed":
        return {"seed": case_seed(_secret(args.secret_file), purpose=args.purpose, candidate_digest=args.candidate)}, "ok"
    if args.command == "engine":
        report = check_engine(args.argv, args.seed, args.count)
        return report, _ENGINE.get(report["status"], "abstained")
    if args.command == "retrieval":
        made = make(args.seed)
        try:
            answers = call_json(args.argv, served(made), timeout_s=600, env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")})
        except ProcessFailure as failure:
            fail("unavailable" if failure.code == "tool_unavailable" else "failed", failure.code)
        return {k: v for k, v in score(made, answers).items() if k != "rows"}, "ok"
    extra = loads(args.extra.read_bytes()) if args.extra else {}
    runs = [loads(p.read_bytes()) for p in args.runs]
    given = {k: v for k in ("scan", "development_digest", "reproduction") if (v := own(extra, k))}
    verdict = judge(loads(args.plan.read_bytes()), runs, load(), ledger=ledger(), now=args.now, **given)
    if verdict["status"] == "refused":
        return verdict, "refused"
    return verdict, _VERDICT[next(v for v in ("go", "defer", "stop") if v in [a["verdict"] for a in verdict["arms"]])]


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        document, kind = _run(args)
    except DsiError as e:
        print(f"{e.kind}: {e}", file=sys.stderr)
        return e.exit
    except (OSError, ValueError, TypeError):
        print("usage: input_not_usable", file=sys.stderr)
        return EXIT["usage"]
    print(indented(document))
    return EXIT[kind]


if __name__ == "__main__":
    sys.exit(main())
