"""Comparison of a model's output with an independent reference.

Grades, money and published scores must be equal. Other numbers may have a tolerance, but only one that the
manifest declared before the comparison.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from ..core.canonical import order, same
from ..core.exact import NotExact, exact, from_double, is_exact, text
from .values import MISSING, get, keys, shown

EXACT_KINDS = ("grade", "money", "score", "state", "count")
REQUIRED = {"score": "score", "grade": "grade", "state": "state"}  # every replay compares these three


def _ratio_problems(name: str, rule: Mapping[str, Any]) -> list[str]:
    out = []
    # Only a number without a dimension may have a tolerance, and the rule has to say that it is one.
    if get(rule, "unit") not in ("ratio", "percent"):
        out.append(f"tolerance_needs_dimensionless_unit:{name}")
    limits = [get(rule, "abs"), get(rule, "rel")]
    if not all(is_exact(x) and exact(x) >= 0 for x in limits):
        out.append(f"tolerance_undeclared:{name}")
    elif exact(limits[1]) >= 1 or exact(limits[0]) >= (100 if get(rule, "unit") == "percent" else 1):
        out.append(f"tolerance_accepts_anything:{name}")  # as wide as the scale: probably an amount declared as a ratio
    return out


def metric_rule_problems(metrics: Any) -> list[str]:
    out = [f"required_metric:{name}" for name, kind in REQUIRED.items() if get(metrics, name, "kind") != kind]
    for name in keys(metrics):
        rule = metrics[name]
        kind = get(rule, "kind")
        if kind == "ratio":
            out += _ratio_problems(name, rule)
        elif kind not in EXACT_KINDS:
            out.append(f"kind:{name}")
        elif "abs" in rule or "rel" in rule:
            out.append(f"tolerance_on_exact_metric:{name}")
    return out if keys(metrics) else [*out, "no_metrics"]


def _number(value: Any) -> Fraction:
    return from_double(value) if isinstance(value, float) else exact(value)


def _equal(a: Any, b: Any) -> bool:
    return not isinstance(a, Mapping | list) and not isinstance(b, Mapping | list) and same(a, b)


def compare_metric(rule: Mapping[str, Any], actual: Any, expected: Any) -> dict[str, Any] | None:
    """None when equal under the rule, else a counterexample. An absent value is MISSING, not None."""
    if expected is MISSING:
        return {"why": "reference_missing"}
    if actual is MISSING:
        return {"why": "actual_missing", "expected": expected}
    if actual is None or expected is None:
        return None if actual is expected else {"why": "one_side_withheld", "actual": actual, "expected": expected}
    if rule["kind"] in ("grade", "state"):
        return None if _equal(actual, expected) else {"why": "not_equal", "actual": actual, "expected": expected}
    sides = {"actual": shown(actual), "expected": shown(expected)}
    try:
        a, e = _number(actual), _number(expected)
    except (NotExact, ZeroDivisionError):
        return {"why": "not_a_number", **sides}
    if rule["kind"] != "ratio":
        return None if a == e else {"why": "not_equal", **sides, "difference": text(a - e)}
    difference, limit = abs(a - e), max(exact(rule["abs"]), exact(rule["rel"]) * abs(e))
    return None if difference <= limit else {"why": "outside_tolerance", **sides, "difference": text(difference), "limit": text(limit)}


def compare_all(metrics: Mapping[str, Any], results: Mapping[str, Any], references: Mapping[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    """How many values were compared, and every mismatch. An entity on one side only is a mismatch."""
    mismatches: list[dict[str, Any]] = []
    compared = 0
    for entity in sorted({*results, *references}, key=order):
        if entity not in results or entity not in references:
            mismatches.append({"entity": entity, "metric": None, "why": "not_in_reference" if entity in results else "not_in_results"})
            continue
        for metric in keys(metrics):
            compared += 1
            found = compare_metric(metrics[metric], get(results[entity], metric), get(references[entity], metric))
            if found:
                mismatches.append({"entity": entity, "metric": metric, **found})
    return compared, mismatches
