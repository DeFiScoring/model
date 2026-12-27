"""A deterministic scoring model written as data: step tables, weights, adjustments and bands.

Comparisons and constants are data, so a mutant is only another document and the same exact arithmetic runs them all.
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from ..core.exact import exact, is_exact, round_to, text
from .values import MISSING, ZERO, get, keys, known, shown, total

OPS: dict[str, Callable[[Any, Any], bool]] = {"lt": operator.lt, "lte": operator.le, "gt": operator.gt, "gte": operator.ge}
_ID = re.compile(r"[a-z0-9-]+@[0-9A-Za-z.-]+")
Model = Mapping[str, Any]


def _adjustments(m: Any) -> list[Any]:
    return known(m, "adjustments") or []


def model_fields(m: Model) -> list[str]:
    """Every input field that a model reads."""
    return [x["field"] for x in [*m["pillars"], *_adjustments(m)]]


def _op(value: Any) -> bool:
    return isinstance(value, str) and value in OPS


def _reachable(steps: Sequence[Any]) -> bool:
    """Steps are tried in order, so each must be able to match something that the earlier ones did not."""
    for before, step in zip(steps, steps[1:], strict=False):
        low = step["op"].startswith("l")
        if low != before["op"].startswith("l"):
            return False
        further = (exact(step["at"]) - exact(before["at"])) * (1 if low else -1)
        if further < 0 or (further == 0 and not (len(before["op"]) == 2 and len(step["op"]) == 3)):
            return False
    return True


def _unknown(o: Any, allowed: Sequence[str], where: str) -> list[str]:
    return [f"unknown_key:{where}.{k}" for k in keys(o) if k not in allowed]


def _named(o: Any) -> bool:
    return all(isinstance(get(o, k), str) and o[k] for k in ("id", "field"))


def _points(v: Any) -> bool:
    return is_exact(v) and 0 <= exact(v) <= 100


def _pillar_problems(x: Any) -> list[str]:
    name = x["id"]
    out = _unknown(x, ("id", "field", "weight", "steps", "otherwise", "on_gap"), name)
    bad = [f"step:{name}" for s in x["steps"] if not _op(get(s, "op")) or not is_exact(get(s, "at")) or not _points(get(s, "value"))]
    out += bad
    for s in x["steps"]:
        out += _unknown(s, ("op", "at", "value"), f"{name}.steps")
    if not bad and not _reachable(x["steps"]):
        out.append(f"step_unreachable:{name}")
    if not _points(get(x, "otherwise")):
        out.append(f"otherwise:{name}")
    action = get(x, "on_gap", "action")
    if action not in ("neutral", "withhold") or (action == "neutral" and not _points(get(x, "on_gap", "value"))):
        out.append(f"on_gap:{name}")
    return out


def _adjustment_problems(a: Any) -> list[str]:
    name = shown(get(a, "id"))
    valid = _named(a) and _op(get(a, "op")) and is_exact(get(a, "at")) and is_exact(get(a, "delta")) and get(a, "on_gap") in ("skip", "withhold")
    return _unknown(a, ("id", "field", "op", "at", "delta", "on_gap"), name) + ([] if valid else [f"adjustment:{name}"])


def _scale(m: Any) -> tuple[Fraction, Fraction] | None:
    low, high = get(m, "scale", "min"), get(m, "scale", "max")
    return (exact(low), exact(high)) if is_exact(low) and is_exact(high) else None


def _bands_valid(bands: Sequence[Any], scale: tuple[Fraction, Fraction] | None) -> bool:
    floors, names = [get(b, "floor") for b in bands], [get(b, "key") for b in bands]
    if not floors or scale is None or not all(is_exact(f) for f in floors) or not all(isinstance(k, str) and k for k in names):
        return False
    levels = [exact(f) for f in floors]
    return all(a > b for a, b in zip(levels, levels[1:], strict=False)) and levels[0] <= scale[1] and levels[-1] == scale[0] and len(set(names)) == len(names)


def model_problems(m: Any) -> list[str]:
    name = get(m, "id")
    if not isinstance(name, str) or not _ID.fullmatch(name):
        return ["id"]
    out = _unknown(m, ("id", "scale", "rounding", "pillars", "adjustments", "bands"), "model")
    if get(m, "rounding") not in ("half_up", "down"):
        out.append("rounding")
    scale = _scale(m)
    if scale is None or scale[0] >= scale[1]:
        out.append("scale")
    pillars, adjustments, bands = known(m, "pillars"), _adjustments(m), known(m, "bands") or []
    if not isinstance(pillars, list) or not pillars:
        return [*out, "pillars"]
    if not isinstance(adjustments, list) or not isinstance(bands, list):
        return [*out, "adjustments" if isinstance(bands, list) else "bands"]
    if any(not _named(x) or not isinstance(get(x, "steps"), list) for x in pillars):
        return [*out, "pillar_invalid"]
    weights = [get(x, "weight") for x in pillars]
    if any(not is_exact(w) or not 0 < exact(w) <= 1 for w in weights):
        out.append("weight_out_of_range")
    elif total(weights) != 1:
        out.append("weights_do_not_sum_to_one")
    ids = [known(x, "id") for x in [*pillars, *adjustments]]
    if len({repr(i) for i in ids}) != len(ids):
        out.append("duplicate_id")
    for x in pillars:
        out += _pillar_problems(x)
    # An adjustment says what a missing input means: skip it and report that, or withhold the score.
    for a in adjustments:
        out += _adjustment_problems(a)
    for b in bands:
        out += _unknown(b, ("key", "floor"), "bands")
    return out if _bands_valid(bands, scale) else [*out, "bands"]


def _why(name: str, field: str, inputs: Model, gaps: Model) -> str:
    return f"{name}:{gaps.get(field) or ('not_exact' if field in inputs else 'missing')}"


def _pillar(x: Model, inputs: Model, gaps: Model) -> tuple[Fraction | None, str | None]:
    """Value and, when the input was not observed, the reason."""
    v = inputs.get(x["field"], MISSING)
    if not is_exact(v):
        return exact(x["on_gap"]["value"]) if x["on_gap"]["action"] == "neutral" else None, _why(x["field"], x["field"], inputs, gaps)
    hit = next((s["value"] for s in x["steps"] if OPS[s["op"]](exact(v), exact(s["at"]))), x["otherwise"])
    return exact(hit), None


def evaluate(m: Model, case: Mapping[str, Any]) -> dict[str, Any]:
    """`case` holds the `inputs` and `gaps` of `reconstruct()`. All numbers of the result are exact text."""
    inputs, gaps, adjustments = case["inputs"], case.get("gaps") or {}, _adjustments(m)
    parts = [(x, *_pillar(x, inputs, gaps)) for x in m["pillars"]]
    withheld = [why for x, _, why in parts if why and x["on_gap"]["action"] == "withhold"]
    if all(why for _, _, why in parts):
        withheld.append("no_observed_input")
    unchecked: list[str] = []
    for a in adjustments:
        if not is_exact(inputs.get(a["field"], MISSING)):
            (withheld if a["on_gap"] == "withhold" else unchecked).append(_why(a["id"], a["field"], inputs, gaps))
    pillars = {x["id"]: {"observed": why is None, "value": None if v is None else text(v), "reason": why} for x, v, why in parts}
    coverage = text(total(x["weight"] for x, _, why in parts if why is None))
    if withheld:
        return {
            "model": m["id"],
            "state": "withheld",
            "score": None,
            "grade": None,
            "coverage": coverage,
            "reasons": withheld,
            "pillars": pillars,
            "adjustments": [],
            "unchecked": unchecked,
        }
    low, high = exact(m["scale"]["min"]), exact(m["scale"]["max"])
    mean = sum((exact(x["weight"]) * v for x, v, _ in parts if v is not None), ZERO) / 100
    score = Fraction(round_to(low + mean * (high - low), m["rounding"]))
    applied = [a for a in adjustments if is_exact(v := inputs.get(a["field"], MISSING)) and OPS[a["op"]](exact(v), exact(a["at"]))]
    score = min(high, max(low, score + total(a["delta"] for a in applied)))
    grade = next(b["key"] for b in m["bands"] if score >= exact(b["floor"]))
    names = [a["id"] for a in applied]
    return {
        "model": m["id"],
        "state": "rated",
        "score": text(score),
        "grade": grade,
        "coverage": coverage,
        "reasons": [],
        "pillars": pillars,
        "adjustments": names,
        "unchecked": unchecked,
    }
