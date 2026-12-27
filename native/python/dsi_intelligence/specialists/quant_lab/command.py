"""`dsi-intelligence lab`: runs a synthetic experiment, or names what a real one needs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ...core.canonical import pretty
from ...core.errors import EXIT, fail
from ...core.options import parse

NAME = "lab"
SUMMARY = "Research experiments on made-up data: families | run FAMILY [--seed S] [--json] | requirements"


def run(argv: Sequence[str], io: Any) -> int:
    from .experiment import NOTICE, REQUIREMENTS, run_experiment
    from .synthetic import FAMILIES, dataset

    v, rest = parse(argv, {"seed": "text", "json": "flag"}, True)
    match rest:
        case ["families"]:
            io.out("\n".join(FAMILIES) + "\n")
        case ["requirements"]:
            io.out("A run on real data is refused. It needs:\n" + "".join(f"- {r}\n" for r in REQUIREMENTS))
        case ["run", family]:
            r = run_experiment(dataset(family, v.get("seed", "lab-1")))
            io.out(pretty(r) if v.get("json") else _text(r, NOTICE))
        case _:
            fail("usage", "unknown_action", "families | run FAMILY | requirements")
    return EXIT["ok"]


def _text(r: dict[str, Any], notice: str) -> str:
    lines = [notice, f"{r['family']}, seed {r['seed']}, {r['examples']} examples, digest {r['digest'][:12]}", ""]
    for name, m in r["models"].items():
        lines.append(f"{name}: {r['measure']} {m[r['measure']]}, abstained {m['abstained']} of {m['n']}, {m['verdict']}")
        if g := m["gain_over_best_baseline"]:
            lines.append(f"  gain over {r['best_baseline']}: {g['mean']} (95% interval {g['low']} to {g['high']}, {g['groups']} groups)")
    moved = r["model_card"]["features_that_moved"]
    return "\n".join([*lines, "", f"Features that moved: {', '.join(moved) or 'none'}"]) + "\n"
