"""Checks an engine of exact financial and risk calculations from outside, with cases that did not exist when it was built.

For each seed the engine gets the inputs only. `finance.judge` computes every value again. Then the answers are altered on
purpose, one digit at a time: a judge that misses an altered answer proves nothing about the unaltered ones.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, loads, seal
from ..core.prng import Rng
from ..finance.judge import judge
from ..finance.oracle import FAMILIES, answer
from ..finance.vectors import cases
from ..protocol.values import among
from ..runner.process import ProcessFailure, run_process

Json = dict[str, Any]
MAX_OUTPUT = 256 * 1024 * 1024


def program_digest(command: Sequence[str]) -> str | None:
    """The bytes of the program itself. None when the command names no file that can be read."""
    found = shutil.which(command[0])
    if found is None:
        return None
    with open(found, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _digits(value: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """Places of whole numbers written as text."""
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _digits(v, (*path, k))]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _digits(v, (*path, i))]
    return [path] if isinstance(value, str) and value.removeprefix("-").isdigit() else []


def altered(row: Json, g: Rng, *, unjudged: tuple[str, ...] = ("shortfall", "upper")) -> tuple[Json, str] | None:
    """The same answer with one number off by one, and the field. Never a field below `unjudged`: more is allowed at the upper end."""
    if row.get("output", {}).get("status") != "ok":
        return None
    places = [p for p in _digits(row["output"]["value"]) if p[: len(unjudged)] != unjudged]
    if not places:
        return None
    out, place = deepcopy(row), g.pick(places)
    at = out["output"]["value"]
    for step in place[:-1]:
        at = at[step]
    at[place[-1]] = str(int(at[place[-1]]) + 1)
    return out, ".".join(map(str, place))


def _judged(folder: Path, lines: Sequence[str], name: str) -> Json:
    results = folder / name
    results.write_text("".join(f"{x}\n" for x in lines), "utf-8")
    return judge(folder / "cases.jsonl", results)


def check_seed(command: Sequence[str], seed: str, count: int, *, alter: int, timeout_s: float) -> Json:
    with tempfile.TemporaryDirectory(prefix="dsi-engine-") as made:
        folder, made_cases = Path(made), list(cases(seed, count))
        inputs = "".join(canonical(c) + "\n" for c in made_cases)
        (folder / "cases.jsonl").write_text(inputs, "utf-8")
        try:
            printed = run_process(command, inputs.encode(), timeout_s=timeout_s, max_output=MAX_OUTPUT)
        except ProcessFailure as failure:
            return {"seed": seed, "status": "unavailable" if failure.code == "tool_unavailable" else "failed", "reason": failure.code, "cases": count}
        lines = printed.decode("utf-8", "replace").splitlines()
        report = _judged(folder, lines, "results.jsonl")
        out = {"seed": seed, "status": report["status"], "reason": None, "cases": count, "agree": report["agree"], "families": report["families"]}
        out |= {"discrepancies": len(report["discrepancies"]), "invalid": len(report["invalid"]) + len(report["unexpected"]), "missing": len(report["missing"])}
        out |= {"unsupported": dict(Counter(x["id"].split("/")[0] for x in report["unsupported"])), "results_sha256": report["results_sha256"]}
        out |= {"shortfall_ranges_not_judged": report["shortfall_ranges"]["not_judged"]}
        out |= {"first_differences": [{k: d[k] for k in ("id", "field")} for d in report["discrepancies"][:5]]}
        return out | _sensitivity(folder, {c["id"]: c for c in made_cases}, lines, report, Rng(f"alter:{seed}"), alter)


def _sensitivity(folder: Path, inputs: dict[str, Json], lines: list[str], report: Json, g: Rng, wanted: int) -> Json:
    if report["status"] == "differs":
        return {"altered": 0, "altered_not_caught": []}
    rows, changed = [loads(x) for x in lines], dict[str, str]()
    for i in g.shuffle(range(len(rows))):
        if len(changed) >= wanted:
            break
        # The oracle gives no shortfall when a cascade does not settle. The judge then accepts any range, and the report counts it.
        given = inputs.get(rows[i]["id"])
        open_range = given is not None and "shortfall" in (want := answer(given["family"], given["input"]).get("value") or {}) and want["shortfall"] is None
        if made := altered(rows[i], g, unjudged=("shortfall",) if open_range else ("shortfall", "upper")):
            rows[i], changed[rows[i]["id"]] = made
    again = _judged(folder, [canonical(r) for r in rows], "altered.jsonl")
    caught = {d["id"] for d in again["discrepancies"]}
    return {"altered": len(changed), "altered_not_caught": sorted(f"{name}:{changed[name]}" for name in changed if name not in caught)}


def check_engine(command: Sequence[str], seeds: Sequence[str], count: int, *, alter: int = 300, timeout_s: float = 600) -> Json:
    """`agrees` needs every family of the oracle, on every seed. `incomplete` names the families that nobody checked."""
    if len(set(seeds)) != len(seeds) or not seeds:
        raise TypeError("seeds")
    before = program_digest(command)
    rows = [check_seed(command, seed, count, alter=alter, timeout_s=timeout_s) for seed in seeds]
    done = [r for r in rows if "families" in r]
    families = {f: {k: sum(r["families"].get(f, {}).get(k, 0) for r in done) for k in ("cases", "agree")} for f in sorted(FAMILIES)}
    lacking = [f for f, n in families.items() if n["cases"] == 0 or n["agree"] == 0]
    if before is None or any(r["status"] == "unavailable" for r in rows):
        status = "unavailable"
    elif any(among(r["status"], ("failed", "differs")) for r in rows) or before != program_digest(command):
        status = "differs"
    elif any(r["altered_not_caught"] or not r["altered"] for r in rows):
        status = "check_too_weak"
    else:
        status = "agrees" if not lacking and all(r["status"] == "agrees" for r in rows) else "incomplete"
    verdict = {"agrees": "go", "differs": "stop"}.get(status, "defer")
    return seal({"schema": "dsi.engine-check/1", "status": status, "verdict": verdict, "program_sha256": before, "families": families, "without_agreement": lacking, "seeds": rows})
