"""Judges a shortfall range. Its upper end may be larger than the exact worst case, and never smaller.

An engine gives {"value", "lower", "upper", "left_out"}. The judge also reports how loose the upper ends are, because
a very large upper end is never wrong and never useful.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from ..core.canonical import same
from ..core.exact import exact, is_exact

FIELDS = ("value", "lower", "upper", "left_out")
Problem = tuple[str, Any, Any]


@dataclass
class Ranges:
    exact: int = 0
    loose: int = 0
    not_judged: int = 0  # the cascade did not settle, or it has too many sellers for the exact worst case
    excess: Fraction = Fraction(0)  # the largest one, as a share of the debt that is left
    loosest: dict[str, str] | None = None

    def add(self, name: str, worst: Fraction, upper: Fraction, debt: Fraction) -> None:
        self.exact, self.loose = self.exact + (upper == worst), self.loose + (upper > worst)
        if upper > worst and (upper - worst) / debt > self.excess:
            self.excess = (upper - worst) / debt
            self.loosest = {"id": name, "worst_case": str(worst), "upper": str(upper), "excess_share_of_debt": str(self.excess)}

    def report(self) -> dict[str, Any]:
        return {"exact": self.exact, "loose": self.loose, "not_judged": self.not_judged, "loosest": self.loosest}


def _amount(value: Any) -> Fraction | None:
    """A reduced number that is not negative, written as the README says."""
    if not isinstance(value, str) or not is_exact(value) or str(exact(value)) != value or exact(value) < 0:
        return None
    return exact(value)


def range_problems(seen: Ranges, name: str, expected: Mapping[str, Any], got: Any) -> tuple[list[Problem], str | None]:
    """What is wrong with the answer, and why the oracle itself cannot judge all of it."""
    want = expected["shortfall"]
    if not isinstance(got, Mapping) or set(got) != set(FIELDS):
        return [("value.shortfall", want, got)], None
    if want is None:
        seen.not_judged += got["value"] is None
        return ([] if got["value"] is None else [("value.shortfall.value", None, got["value"])]), None
    out: list[Problem] = [(f"value.shortfall.{k}", want[k], got[k]) for k in ("lower", "left_out") if not same(want[k], got[k])]
    lower, upper = exact(want["lower"]), _amount(got["upper"])
    worst = lower if want["worst_case"] is None else exact(want["worst_case"])
    if upper is None or upper < worst:
        return [*out, ("value.shortfall.upper", {"at_least": str(worst)}, got["upper"])], None
    one_number = want["lower"] if upper == lower else None
    if not same(got["value"], one_number):
        out.append(("value.shortfall.value", one_number, got["value"]))
    if want["worst_case"] is None:
        seen.not_judged += 1
        return out, want["unsupported"]
    if not out:
        seen.add(name, worst, upper, exact(expected["debt_left"]))
    return out, None
