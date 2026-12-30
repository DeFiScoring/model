"""python3 -m dsi_eval.benchmarks ACTION. See USAGE.

`python3 -m dsi_eval.benchmarks.measure` measures commands.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, loads, pretty
from ..core.errors import DsiError, fail
from . import mixed, native, rates, runtime, search, specialists
from .inventory import inventory
from .reliability import reliability
from .scaling import load_scenario, report, throughput
from .sheets import load_candidates, load_hosts
from .stress import KINDS, simulate
from .trials import feasibility, gate, plan, run_trial, table

USAGE = """usage: python3 -m dsi_eval.benchmarks ACTION
  inventory [DIR ...]                            what this machine has
  feasibility | plan | trial FILE.json           candidates and machines, by estimate
  report | stress | throughput                   scaling, from assumed inputs
  runtime SPEC.json | reliability SPEC.json      a local runtime with random weights
  search [FILES ...] -- COMMAND                  a repository question as a whole process
  search --clone DIR --repo OWNER/NAME --revision SHA --home DIR -- COMMAND
  rates [RUNS] | specialists                     the meter and the assistant
  runtime | reliability | rates | specialists SPEC.json --process PROCESS.json
  mixed SPEC.json --process PROCESS.json         replay frozen synthetic arrivals
  trial RECEIPT.json --process PROCESS.json      check a pinned native trial receipt
"""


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


def _spec(file: str) -> Mapping[str, Any]:
    try:
        spec = loads(Path(file).read_bytes())
    except (OSError, CanonicalError):
        fail("usage", "bad_spec_file")
    if not isinstance(spec, Mapping):
        fail("usage", "bad_spec_file")
    return spec


def _counts(texts: Sequence[str]) -> list[int]:
    if not all(re.fullmatch(r"[1-9][0-9]{0,8}", t) for t in texts):
        fail("usage", "bad_count")
    return [int(t) for t in texts]


def _search(argv: Sequence[str]) -> dict[str, Any]:
    cut = argv.index("--") if "--" in argv else len(argv)
    before, command = argv[:cut], argv[cut + 1 :]
    run = search.process(command) if command else None
    if not before or not before[0].startswith("--"):
        return search.made_up(run, _counts(before) or search.SIZES)
    given = dict(zip(before[::2], before[1::2], strict=False))
    if len(before) != 8 or set(given) != {"--clone", "--repo", "--revision", "--home"}:
        fail("usage", "bad_search_options")
    return search.existing(run, clone=Path(given["--clone"]), repo=given["--repo"], revision=given["--revision"], home=Path(given["--home"]))


def _connected(argv: Sequence[str]) -> dict[str, Any] | None:
    """Actions that need a runtime, a meter or an assistant. #119, #120 and #121 pass them in; here none is connected."""
    match argv:
        case ["mixed", file, "--process", process]:
            return mixed.run(dict(_spec(file)), process)
        case [action, file, "--process", process] if action in native.ACTIONS:
            return native.run(action, process, dict(_spec(file)))
        case ["inventory", *folders]:
            return inventory(folders)
        case ["runtime", file]:
            return runtime.measure(None, _spec(file))
        case ["reliability", file]:
            return reliability(None, _spec(file))
        case ["search", *rest]:
            return _search(rest)
        case ["rates", *runs] if len(runs) < 2:
            return rates.measure(None, runs=(_counts(runs) or [5])[0])
        case ["specialists"]:
            return specialists.simulate(None)
    return None


def main(argv: Sequence[str]) -> int:
    try:
        if (result := _connected(argv)) is not None:
            sys.stdout.write(pretty(result))
            return 0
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
