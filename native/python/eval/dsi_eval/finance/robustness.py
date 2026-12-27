"""Boundary, perturbation, mutation and version-stability tests of a table model."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from fractions import Fraction
from itertools import product
from typing import Any

from ..core.canonical import digest, is_digest, order, seal
from ..core.exact import exact, is_exact, round_to, text
from .table_model import Model, model_fields
from .values import MISSING, get, keys, known, whole

Evaluate = Callable[[Model, Mapping[str, Any]], Mapping[str, Any]]
Case = dict[str, Any]
_FLIP = {"lt": "lte", "lte": "lt", "gt": "gte", "gte": "gt"}


def boundary_values(model: Model, field: str, unit: Any) -> list[str]:
    """Values just below, at and just above every threshold of one field."""
    levels = [s["at"] for p in model["pillars"] if p["field"] == field for s in p["steps"]]
    levels += [a["at"] for a in model.get("adjustments") or [] if a["field"] == field]
    found = {exact(t) + exact(unit) * d for t in levels for d in (-1, 0, 1)}
    return [text(v) for v in sorted(found) if v >= 0]


def boundary_cases(model: Model, base: Mapping[str, Any], units: Mapping[str, Any]) -> list[Case]:
    """Cases that move one field at a time over its boundaries, and one gap for each field, from a declared base."""
    out: list[Case] = [{"id": "base", "inputs": dict(base), "gaps": {}}]
    for f in sorted(units, key=order):
        out += [{"id": f"{f}={v}", "inputs": {**base, f: v}, "gaps": {}} for v in boundary_values(model, f, units[f])]
        out.append({"id": f"{f}=gap", "inputs": {k: v for k, v in base.items() if k != f}, "gaps": {f: "missing"}})
    return out


def grid_cases(levels: Mapping[str, Sequence[Any]]) -> list[Case]:
    """The product of coarse levels, so that adjustments meet score caps and band edges."""
    names = sorted(levels, key=order)
    rows = product(*(levels[f] for f in names))
    return [{"id": f"grid-{i}", "inputs": dict(zip(names, row, strict=True)), "gaps": {}} for i, row in enumerate(rows)]


def _need_units(model: Model, units: Any) -> None:
    for f in model_fields(model):
        unit = get(units, f)
        if not is_exact(unit) or exact(unit) <= 0:
            raise TypeError(f"unit:{f}")


def subject_of(model: Model) -> dict[str, str]:
    """Which model a report is about."""
    return {"model": model["id"], "params_digest": digest(model)}


def _plus(value: Any, change: Any) -> str:
    return text(exact(value) + exact(change))


Path = tuple[str | int, ...]


def _changes(model: Model, units: Mapping[str, Any]) -> list[tuple[str, list[tuple[Path, Any]]]]:
    """Name of a mutant and what to write where. MISSING removes the item."""
    out: list[tuple[str, list[tuple[Path, Any]]]] = []

    def put(name: str, *writes: tuple[Path, Any]) -> None:
        out.append((name, list(writes)))

    pillars = model["pillars"]
    for i, p in enumerate(pillars):
        for j, s in enumerate(p["steps"]):
            at, name = ("pillars", i, "steps", j), f"{p['id']}.steps[{j}]"
            put(f"{name}.op", ((*at, "op"), _FLIP[s["op"]]))
            put(f"{name}.value+5", ((*at, "value"), _plus(s["value"], 5)))
            for d in (-1, 1):
                put(f"{name}.at{'+' if d > 0 else '-'}unit", ((*at, "at"), _plus(s["at"], exact(units[p["field"]]) * d)))
            put(f"{name}.removed", (at, MISSING))
        put(f"{p['id']}.otherwise-5", (("pillars", i, "otherwise"), _plus(p["otherwise"], -5)))
        if p["on_gap"]["action"] == "neutral":
            put(f"{p['id']}.gap_value", (("pillars", i, "on_gap", "value"), "0"))
        else:
            put(f"{p['id']}.gap_becomes_neutral", (("pillars", i, "on_gap"), {"action": "neutral", "value": "50"}))
        k = (i + 1) % len(pillars)
        if k != i:
            put(f"{p['id']}.weight+0.05", (("pillars", i, "weight"), _plus(p["weight"], "0.05")), (("pillars", k, "weight"), _plus(pillars[k]["weight"], "-0.05")))
    for i, a in enumerate(model.get("adjustments") or []):
        here = ("adjustments", i)
        put(f"{a['id']}.op", ((*here, "op"), _FLIP[a["op"]]))
        put(f"{a['id']}.sign", ((*here, "delta"), text(-exact(a["delta"]))))
        for d in (-1, 1):
            put(f"{a['id']}.at{'+' if d > 0 else '-'}unit", ((*here, "at"), _plus(a["at"], exact(units[a["field"]]) * d)))
        put(f"{a['id']}.on_gap", ((*here, "on_gap"), "withhold" if a["on_gap"] == "skip" else "skip"))
        put(f"{a['id']}.removed", (here, MISSING))
    for i, b in enumerate(model["bands"][:-1]):
        for d in (-1, 1):
            put(f"band.{b['key']}{'+' if d > 0 else ''}{d}", (("bands", i, "floor"), _plus(b["floor"], d)))
    put("scale.max", (("scale", "max"), _plus(model["scale"]["max"], -50)))
    put("rounding", (("rounding",), "half_up" if model["rounding"] == "down" else "down"))
    return out


def _written(model: Model, writes: list[tuple[Path, Any]]) -> Any:
    out: Any = deepcopy(model)
    for path, value in writes:
        target = out
        for step in path[:-1]:
            target = target[step]
        if value is MISSING:
            del target[path[-1]]
        else:
            target[path[-1]] = value
    return out


def mutants(model: Model, units: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Changes of one constant or one comparison. `units` gives the smallest step of every field."""
    _need_units(model, units)
    rows = [{"id": name, "model": _written(model, writes)} for name, writes in _changes(model, units)]
    return [r for r in rows if digest(r["model"]) != digest(model)]


def mutation_report(model: Model, evaluate: Evaluate, cases: Sequence[Case], *, units: Mapping[str, Any], equivalent: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Which mutants the cases tell apart from the original. `equivalent` lists ids with a written reason."""
    allowed = equivalent or {}

    def signature(m: Model) -> str:
        return digest([[r["state"], r["score"], r["grade"]] for r in (evaluate(m, c) for c in cases)])

    base, everyone = signature(model), mutants(model, units)
    survived = [m["id"] for m in everyone if signature(m["model"]) == base]
    unexplained, stale = [i for i in survived if not allowed.get(i)], [i for i in keys(allowed) if i not in survived]
    body = {
        "schema": "dsi.mutation-report/1",
        "subject": subject_of(model),
        "cases": len(cases),
        "mutants": len(everyone),
        "killed": len(everyone) - len(survived),
        "survived": survived,
    }
    return seal({**body, "unexplained": unexplained, "stale_exemptions": stale, "ok": bool(cases and everyone and not unexplained and not stale)})


def _score(r: Mapping[str, Any]) -> Fraction | None:
    return None if r["score"] is None else exact(r["score"])


def _moves(inputs: Mapping[str, Any], f: str, unit: Fraction) -> list[tuple[str, dict[str, Any], dict[str, str], int]]:
    """Kind of the change, new inputs, new gaps and the direction of a move by one unit."""
    v, coarse = exact(inputs[f]), unit * 10
    out: list[tuple[str, dict[str, Any], dict[str, str], int]] = [
        ("unit_up" if s > 0 else "unit_down", {**inputs, f: text(v + unit * s)}, {}, s) for s in (-1, 1) if v + unit * s >= 0
    ]
    out.append(("coarser_precision", {**inputs, f: text(round_to(v / coarse) * coarse)}, {}, 0))
    return [*out, ("field_lost", {k: x for k, x in inputs.items() if k != f}, {f: "missing"}, 0)]


def sensitivity(model: Model, evaluate: Evaluate, cases: Sequence[Case], *, units: Mapping[str, Any], directions: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Effect of moves by one unit, of coarser precision and of lost fields on each case."""
    _need_units(model, units)
    want = dict(directions or {})
    for f in keys(want):
        if f not in units or want[f] not in ("increasing", "decreasing"):
            raise TypeError(f"direction:{f}")
    flips, against, trials = [], [], 0
    largest: dict[str, Any] = {"delta": "0"}
    for c in cases:
        base = evaluate(model, c)
        before = _score(base)
        for f in (f for f in keys(units) if is_exact(c["inputs"].get(f, MISSING))):
            for kind, inputs, gaps, step in _moves(c["inputs"], f, exact(units[f])):
                trials += 1
                r = evaluate(model, {"inputs": inputs, "gaps": gaps})
                after = _score(r)
                if r["state"] != base["state"] or r["grade"] != base["grade"]:
                    flips.append({"case": c["id"], "kind": kind, "field": f, "from": base["grade"] or base["state"], "to": r["grade"] or r["state"]})
                if before is None or after is None:
                    continue
                delta = after - before
                if abs(delta) > abs(exact(largest["delta"])):
                    largest = {"case": c["id"], "kind": kind, "field": f, "delta": text(delta)}
                if step and f in want and delta * step * (1 if want[f] == "increasing" else -1) < 0:
                    against.append({"case": c["id"], "field": f, "step": step, "delta": text(delta)})
    body = {"schema": "dsi.sensitivity-report/1", "subject": subject_of(model), "cases": len(cases), "trials": trials, "fields": sorted(units, key=order), "directions": want}
    return seal({**body, "grade_flips": flips, "largest_change": largest, "monotonicity_violations": against})


_LIMITS = ("max_grade_changes_share", "max_abs_score_change", "max_state_changes_share", "min_entities")


def _share(v: Any) -> bool:
    return is_exact(v) and 0 <= exact(v) <= 1


def _limit_problems(limits: Any) -> list[str]:
    missing = [f"limit_undeclared:{k}" for k in _LIMITS if get(limits, k) is MISSING]
    if missing:
        return missing
    change = limits["max_abs_score_change"]
    valid = _share(limits["max_grade_changes_share"]) and _share(limits["max_state_changes_share"]) and is_exact(change) and exact(change) >= 0 and whole(limits["min_entities"], 1)
    return [] if valid else ["limit_invalid"]


def _subject(s: Any) -> bool:
    return isinstance(get(s, "model"), str) and is_digest(get(s, "params_digest"))


def _stability_problems(a: Mapping[str, Any], b: Mapping[str, Any], limits: Any, before: Any, after: Any) -> list[str]:
    out = _limit_problems(limits)
    named = _subject(before) and _subject(after)
    if not named:
        out.append("versions_not_named")
    elif before["model"] == after["model"] or before["params_digest"] == after["params_digest"]:
        out.append("same_version")
    if {*a} != {*b}:
        out.append("different_populations")
    # Each side must really come from the version that it is named after.
    if named and (any(get(r, "model") != before["model"] for r in a.values()) or any(get(r, "model") != after["model"] for r in b.values())):
        out.append("results_from_other_version")
    return out


def version_stability(a: Mapping[str, Any], b: Mapping[str, Any], limits: Any, *, before: Any = None, after: Any = None) -> dict[str, Any]:
    """The same entities under two versions, named by `subject_of()`. Limits are declared before. Nothing is promoted here."""
    problems = _stability_problems(a, b, limits, before, after)
    if problems:
        return seal({"schema": "dsi.version-stability/1", "status": "blocked", "problems": problems})
    migration: dict[str, int] = {}
    grades = states = rated = 0
    largest, who = Fraction(0), None
    for e in sorted(a, key=order):
        x, y = a[e], b[e]
        move = f"{known(x, 'grade') or x['state']}>{known(y, 'grade') or y['state']}"
        migration[move] = migration.get(move, 0) + 1
        if x["state"] != y["state"]:
            states += 1
        elif x["grade"] != y["grade"]:
            grades += 1
        if x["score"] is not None and y["score"] is not None:
            rated += 1
            change = abs(exact(y["score"]) - exact(x["score"]))
            if change > largest:
                largest, who = change, e
    n, exceeded = len(a), []
    if n and Fraction(grades, n) > exact(limits["max_grade_changes_share"]):
        exceeded.append("grade_changes")
    if n and Fraction(states, n) > exact(limits["max_state_changes_share"]):
        exceeded.append("state_changes")
    if largest > exact(limits["max_abs_score_change"]):
        exceeded.append("score_change")
    status = "insufficient_population" if rated < limits["min_entities"] else "outside_limits" if exceeded else "within_limits"
    body = {
        "schema": "dsi.version-stability/1",
        "status": status,
        "problems": [],
        "from": before,
        "to": after,
        "entities": n,
        "rated_in_both": rated,
        "grade_changes": grades,
        "state_changes": states,
    }
    return seal({**body, "max_abs_score_change": text(largest), "max_change_entity": who, "migration": migration, "exceeded": exceeded, "limits": limits})
