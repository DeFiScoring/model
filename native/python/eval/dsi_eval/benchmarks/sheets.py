"""Candidate and host sheets. Every resource says whether it is measured, estimated or unknown."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from ..core.canonical import MAX_SAFE, is_digest, loads
from ..core.errors import ROOT, fail

STATES = ("measured", "estimated", "unknown")
BASES = ("vendor", "secondary", "derived", "assumption")
RESOURCES = ("weights_bytes", "kv_bytes_per_token", "max_context_tokens")
HOST_RESOURCES = ("memory_bytes", "usable_fraction", "bandwidth_bytes_per_s", "price_usd", "active_watts", "idle_watts")
FIXED_CACHE = "kv_fixed_bytes_per_request"
FOLDER = ROOT / "benchmarks" / "hardware"

Sheet = Mapping[str, Any]


def number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def positive(value: Any) -> bool:
    return number(value) and value > 0


def whole(value: Any) -> bool:
    """A whole number that a double holds exactly. 8.0 counts, as in JSON; True does not."""
    return number(value) and abs(value) <= MAX_SAFE and float(value).is_integer()


def part(node: Any, *path: str) -> Any:
    """The value under these keys, or None where the path ends early."""
    for key in path:
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node


def check_quantity(quantity: Any, at: str) -> list[str]:
    """A measured value must name its receipt, so an estimate cannot pass as a measurement."""
    if not isinstance(quantity, Mapping) or quantity.get("state") not in STATES:
        return [f"{at}: state"]
    state = quantity["state"]
    if state == "unknown":
        # A sheet has to write null. A missing value may be a slip.
        return [] if "v" in quantity and quantity["v"] is None else [f"{at}: unknown with a value"]
    found = [] if positive(quantity.get("v")) else [f"{at}: value"]
    if state == "measured" and not is_digest(quantity.get("receipt_digest")):
        found.append(f"{at}: measured without a receipt")
    if state == "estimated" and quantity.get("how") not in BASES:
        found.append(f"{at}: estimate without a basis")
    if state == "estimated" and "receipt_digest" in quantity:
        found.append(f"{at}: estimate with a receipt")
    return found


def sized_from_active(candidate: Sheet) -> bool:
    """True when the file is too small for all parameters. Every parameter is resident, active or not."""
    total, weights = part(candidate, "parameters", "total", "v"), part(candidate, "weights_bytes", "v")
    bits = part(candidate, "quant", "nominal_bits")
    return positive(total) and positive(weights) and positive(bits) and (weights * 8) / total < bits * 0.95


def check_candidate(candidate: Sheet) -> list[str]:
    name = candidate.get("id")
    found: list[str] = []
    for key in RESOURCES:
        found += check_quantity(candidate.get(key), f"{name}.{key}")
    if FIXED_CACHE in candidate:
        found += check_quantity(candidate[FIXED_CACHE], f"{name}.{FIXED_CACHE}")
    for key in ("total", "active"):
        found += check_quantity(part(candidate, "parameters", key), f"{name}.parameters.{key}")
    if not positive(part(candidate, "quant", "nominal_bits")):
        found.append(f"{name}.quant")
    if not isinstance(part(candidate, "licence", "reviewed"), bool):
        found.append(f"{name}.licence")
    total, active = part(candidate, "parameters", "total", "v"), part(candidate, "parameters", "active", "v")
    if positive(total) and number(active) and active > total:
        found.append(f"{name}: active exceeds total parameters")
    if sized_from_active(candidate):
        found.append(f"{name}: weights_smaller_than_total_parameters")
    return found


def check_host(host: Sheet) -> list[str]:
    found = [] if host.get("machine") else [f"{host.get('id')}: machine"]
    for key in HOST_RESOURCES:
        found += check_quantity(host.get(key), f"{host.get('id')}.{key}")
    return found


def check_sheet(document: Any, key: str, check: Callable[[Sheet], list[str]]) -> Any:
    rows = document[key]
    bad = [problem for row in rows for problem in check(row)]
    if len({row["id"] for row in rows}) != len(rows):
        bad.append("duplicate id")
    if bad:
        fail("usage", "invalid_sheet", "; ".join(bad[:5]))
    return document


def load_candidates() -> Any:
    return check_sheet(loads((FOLDER / "candidates.v1.json").read_bytes()), "candidates", check_candidate)


def load_hosts() -> Any:
    return check_sheet(loads((FOLDER / "hosts.v1.json").read_bytes()), "hosts", check_host)
