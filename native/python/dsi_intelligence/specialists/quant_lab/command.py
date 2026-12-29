"""`dsi-intelligence lab`: runs a synthetic experiment, or names what a real one needs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ...core.canonical import pretty
from ...core.errors import EXIT, fail
from ...core.options import parse

NAME = "lab"
SUMMARY = "Research experiments on made-up data: families | run FAMILY [--seed S] [--json] | survivorship [--seed S] | requirements"


def run(argv: Sequence[str], io: Any) -> int:
    from .experiment import NOTICE, REQUIREMENTS, run_experiment
    from .synthetic import FAMILIES, dataset, survivors_only

    v, rest = parse(argv, {"seed": "text", "json": "flag"}, True)
    match rest:
        case ["families"]:
            io.out("\n".join(FAMILIES) + "\n")
        case ["requirements"]:
            io.out("A run on real data is refused. It needs:\n" + "".join(f"- {r}\n" for r in REQUIREMENTS))
        case ["run", family]:
            r = run_experiment(dataset(family, v.get("seed", "lab-1")))
            io.out(pretty(r) if v.get("json") else _text(r, NOTICE))
        case ["survivorship"]:
            d = dataset("wind-down", v.get("seed", "lab-1"))
            io.out(_two(run_experiment(d), run_experiment(survivors_only(d)), NOTICE))
        case _:
            fail("usage", "unknown_action", "families | run FAMILY | survivorship | requirements")
    return EXIT["ok"]


def _text(r: dict[str, Any], notice: str) -> str:
    lines = [notice, f"{r['family']}, seed {r['seed']}, {r['examples']} examples, digest {r['digest'][:12]}", ""]
    for name, m in r["models"].items():
        lines.append(f"{name}: {r['measure']} {m[r['measure']]}, abstained {m['abstained']} of {m['n']}, {m['verdict']}")
        if g := m["gain_over_reference"]:
            uncertainty = f"95% interval {g['low']} to {g['high']}" if g["low"] is not None else "insufficient independent evidence"
            lines.append(f"  gain over {r['reference_baseline']}: {g['mean']} ({uncertainty}, {g['effective_clusters']} effective clusters)")
    s = r["survivorship"]
    if s["status"] == "checked":
        lines.append(f"Cohort: {s['entities']} entities, {s['ended']} of them ended, {s['with_example']} of {s['expected']} dates have an example")
    else:
        lines.append("survivorship_unchecked: nobody said which entities have to be here, so failed ones can be missing")
    moved = r["model_card"]["features_that_moved"]
    return "\n".join([*lines, "", f"Features that moved: {', '.join(moved) or 'none'}"]) + "\n"


def _two(whole: dict[str, Any], cleaned: dict[str, Any], notice: str) -> str:
    """The same history with and without its ended entities."""
    lines = [notice, f"wind-down, seed {whole['seed']}: the same history with and without the entities that ended", ""]
    for name, r in (("all entities", whole), ("survivors only, which is the mistake", cleaned)):
        m = r["models"]["logistic"]
        g, sides = m["gain_over_reference"], m["ended_and_living"]
        lines.append(f"{name}: brier {m['brier']}, gain {g['mean']}, {m['verdict']}")
        lines += [f"  {k}: brier {x['error']} on {x['n']} rows" for k, x in sides.items() if x["n"]]
    return "\n".join(lines) + "\n"
