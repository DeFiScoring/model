"""The independent financial oracle. It judges the Rust engine of #112 and shares no code or formula text with it.

`answer(family, input)` gives {"status": "ok", ...}, or "unknown" with a reason when no number can be given, or
"refused" with a reason when the input is not valid. It never raises for a family that it knows.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from . import aave, break_even, cascade, comet, measures, morpho
from .rounding import Refused, Unknown

FAMILIES: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    "aave.account": aave.account,
    "aave.seizure": aave.seizure,
    "comet.account": comet.account,
    "comet.accrue": comet.accrue,
    "comet.first_safe_price": comet.first_safe_price,
    "comet.quote": comet.quote_collateral,
    "measure.exposure": measures.exposure,
    "measure.leverage": measures.leverage,
    "measure.liquidation_price": measures.liquidation_price,
    "morpho.liquidate": morpho.liquidate,
    "morpho.oracle_price": morpho.oracle_price,
    "morpho.position": morpho.position,
    "stress.break_even_cascade": break_even.cascade,
    "stress.cascade": cascade.cascade,
}


def answer(family: str, case: Any) -> dict[str, Any]:
    if family not in FAMILIES:
        raise KeyError("unknown_family")
    if not isinstance(case, Mapping):
        return {"status": "refused", "reason": "invalid_input"}
    try:
        return {"status": "ok", "value": FAMILIES[family](case)}
    except Refused as e:
        return {"status": "refused", "reason": e.reason}
    except Unknown as e:
        return {"status": "unknown", "reason": e.reason}
    except (KeyError, TypeError, AttributeError, ValueError):
        return {"status": "refused", "reason": "invalid_input"}
