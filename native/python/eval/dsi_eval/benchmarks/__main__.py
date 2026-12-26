"""python3 -m dsi_eval.benchmarks feasibility | plan | trial FILE.json | report | stress | throughput

`python3 -m dsi_eval.benchmarks.measure` measures commands.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, loads, pretty
from ..core.errors import DsiError
from .scaling import load_scenario, report, throughput
from .sheets import load_candidates, load_hosts
from .stress import KINDS, simulate
from .trials import feasibility, gate, plan, run_trial, table

USAGE = "usage: python3 -m dsi_eval.benchmarks feasibility | plan | trial FILE.json | report | stress | throughput\n"


def _stress() -> list[dict[str, Any]]:
    return [simulate(kind=kind, **load_scenario()["stress"]) for kind in KINDS]


def _throughput() -> dict[str, Any]:
    stress = load_scenario()["stress"]
    return throughput(stress["params"], stress["seed"])


ACTIONS: dict[str, Callable[[], str]] = {
    "feasibility": feasibility,
    "plan": lambda: pretty(table("proposed", plan(load_candidates()["candidates"], load_hosts()["hosts"]))["rows"]),
    "report": lambda: pretty(report()),
    "stress": lambda: pretty(_stress()),
    "throughput": lambda: pretty(_throughput()),
}


def trial(file: str) -> int:
    """No runtime is connected here (#120), so a trial that passes the gate gives an unrun row and exit code 6."""
    try:
        spec = loads(Path(file).read_bytes())
        why = gate(spec)
    except (OSError, CanonicalError, KeyError, AttributeError):
        sys.stderr.write("bad_trial_file\n")
        return 2
    if why:
        sys.stderr.write(f"refused: {', '.join(why)}\n")
        return 3
    keys = ("host", "context_tokens", "requests", "synthetic")
    row = run_trial(None, target=spec.get("target") or {}, **{k: spec[k] for k in keys if k in spec})
    sys.stdout.write(pretty(row))
    return 6


def main(argv: Sequence[str]) -> int:
    try:
        if len(argv) == 1 and argv[0] in ACTIONS:
            sys.stdout.write(ACTIONS[argv[0]]())
            return 0
        if len(argv) == 2 and argv[0] == "trial":
            return trial(argv[1])
    except DsiError as error:
        sys.stderr.write(f"{error}\n")
        return error.exit
    sys.stderr.write(USAGE)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
