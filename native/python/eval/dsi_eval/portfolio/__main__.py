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
from . import conduct_cases
from .capabilities import load, register_problems
from .conduct import converse, load_register
from .conduct import register_problems as conduct_problems
from .conduct import report as conduct_report
from .engine import check_engine
from .freshness import case_seed, commit_secret, ledger_problems
from .matrix import current_sets, ledger, matrix
from .retrieval_cases import make, score, served
from .study import study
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
    behaviour = commands.add_parser("conduct", help="watch the form, the tool calls, planted instructions and secrets of a system that reads JSON on stdin")
    for name in ("--seed", "--candidate", "--at"):
        behaviour.add_argument(name, required=True)
    behaviour.add_argument("--evidence", required=True, choices=("measured", "test-double"), help="measured only for a real model")
    behaviour.add_argument("argv", nargs="+", metavar="COMMAND")
    judged = commands.add_parser("judge", help="judge runs against a registered plan")
    judged.add_argument("--plan", type=Path, required=True)
    judged.add_argument("--now", required=True)
    judged.add_argument("--extra", type=Path, help="JSON object with scan, development_digest, reproduction, conduct and profiles")
    judged.add_argument("runs", nargs="+", type=Path)
    compared = commands.add_parser("study", help="report aggregate measurements against the plan's fixed control")
    compared.add_argument("--plan", type=Path, required=True)
    compared.add_argument("--now", required=True)
    compared.add_argument("--confidence", type=Path, help="JSON object of evaluator confidence records keyed by arm")
    compared.add_argument("--scan", type=Path)
    compared.add_argument("--development-digest")
    compared.add_argument("--review-evidence", type=Path, help="evaluator-kept ledger, reproduction and conduct evidence")
    compared.add_argument("--prior-plan", type=Path)
    compared.add_argument("--prior-run", action="append", default=[], type=Path)
    compared.add_argument("runs", nargs="*", type=Path)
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


def _ask(argv: list[str], request: Any) -> Any:
    try:
        return call_json(argv, request, timeout_s=600, env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")})
    except ProcessFailure as failure:
        fail("unavailable" if failure.code == "tool_unavailable" else "failed", failure.code)


def _run(args: argparse.Namespace) -> tuple[Json, str]:
    if args.command == "check":
        problems = [*register_problems(load()), *conduct_problems(load_register()), *ledger_problems(ledger(), current_sets())]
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
        return {k: v for k, v in score(made, _ask(args.argv, served(made))).items() if k != "rows"}, "ok"
    if args.command == "conduct":
        tasks = conduct_cases.make(args.seed)
        seen = converse(tasks, lambda request: _ask(args.argv, request))
        found = conduct_report(tasks, seen, load_register(), candidate=args.candidate, evidence=args.evidence, measured_at=args.at)
        return found, "ok" if all(g["status"] == "pass" for g in found["gates"]) else "failed"
    if args.command == "study":
        if bool(args.prior_plan) != bool(args.prior_run):
            fail("usage", "study_prior")
        prior = (loads(args.prior_plan.read_bytes()), [loads(p.read_bytes()) for p in args.prior_run]) if args.prior_plan else None
        report = study(
            loads(args.plan.read_bytes()),
            [loads(p.read_bytes()) for p in args.runs],
            load(),
            now=args.now,
            prior=prior,
            confidences=loads(args.confidence.read_bytes()) if args.confidence else None,
            scan=loads(args.scan.read_bytes()) if args.scan else None,
            development_digest=args.development_digest,
            review=loads(args.review_evidence.read_bytes()) if args.review_evidence else None,
        )
        return report, "ok"
    extra = loads(args.extra.read_bytes()) if args.extra else {}
    runs = [loads(p.read_bytes()) for p in args.runs]
    given = {k: v for k in ("scan", "development_digest", "reproduction", "conduct", "profiles") if (v := own(extra, k))}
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
