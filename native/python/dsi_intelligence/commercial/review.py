"""Check an offline lending review against two dated observations.

A revision check is an input. An offline reader can check its own numbers
and still needs a current revision check when it reconnects.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from fractions import Fraction
from typing import Any, Literal

from ..core.canonical import digest
from ..core.errors import DsiError, fail
from ..core.kit import is_digest, is_int
from ..core.times import utc_ms
from ..domain_tools.calls import Evidence, domain_call
from ..domain_tools.client import Calculation

Json = dict[str, Any]
SURFACES = ("app", "report", "csv", "json", "pdf", "offline")
MAX_POSITIONS = 1_000
_SURFACE_STATES = ("observed", "unavailable", "omitted", "denied")
_FRAME_FIELDS = {
    "revision",
    "source_revision",
    "event_at",
    "known_at",
    "chain",
    "height",
    "block",
    "method",
    "method_revision",
    "model_revision",
    "evidence",
    "unit",
    "basis",
    "market_liquidity",
    "accounts",
}
_AMOUNTS = ("collateral", "debt", "liquidation_limit", "borrow_capacity")
_ACCOUNT_FIELDS = {"deployment", "account", "receipt", "liquidatable", "capacity_asset", *_AMOUNTS}
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,35})(?:\.[0-9]{1,36})?")
_EXACT = re.compile(r"[0-9]{1,78}(?:\.[0-9]{1,36}|/[1-9][0-9]{0,77})?")
_UINT = re.compile(r"0|[1-9][0-9]{0,77}")
_GIT_REVISION = re.compile(r"[a-f0-9]{40}")
_LABEL = re.compile(r"[A-Za-z0-9._:/-]{1,128}")
_PRICE_SCALE = 10**8
_FIXED_BORROW_INDEX = 10**15


@dataclass(frozen=True)
class Leg:
    asset: str
    side: Literal["collateral", "debt"]
    units: str
    decimals: int
    price_usd: str
    price_at: str
    price_known_at: str
    price_evidence: str
    admitted: bool


@dataclass(frozen=True)
class Account:
    deployment: str
    account: str
    legs: tuple[Leg, ...]
    borrow_index: int
    factors_bps: tuple[int, int, int]


@dataclass(frozen=True)
class View:
    chain: str
    height: int
    block_hash: str
    finalized: bool
    event_at: str
    known_at: str
    method: str
    method_revision: str
    evidence: str
    accounts: tuple[Account, ...]
    source_revision: str
    model_revision: str | None = None


@dataclass(frozen=True)
class Correction:
    replaces: str
    view: View


@dataclass(frozen=True)
class Surface:
    """An observed projection of the two published views, or a coded absence."""

    name: str
    status: Literal["observed", "unavailable", "omitted", "denied"]
    reason: str | None
    projection: Mapping[str, Any] | None = None


def view_id(view: View) -> str:
    return digest(asdict(view))


def _time(value: str) -> int:
    stamp = utc_ms(value)
    return stamp if stamp is not None else fail("usage", "review_time_invalid")


def _accounts(view: View) -> dict[tuple[str, str], dict[tuple[str, str], Leg]]:
    if len(view.accounts) > MAX_POSITIONS:
        fail("refused", "review_position_limit")
    accounts: dict[tuple[str, str], dict[tuple[str, str], Leg]] = {}
    for account in view.accounts:
        identity = (account.deployment, account.account)
        if any(not isinstance(value, str) or not _LABEL.fullmatch(value) for value in identity):
            fail("usage", "review_identity_missing")
        if identity in accounts:
            fail("refused", "duplicate_exposure")
        legs: dict[tuple[str, str], Leg] = {}
        if (
            not is_int(account.borrow_index, 1)
            or account.borrow_index != _FIXED_BORROW_INDEX
            or len(account.factors_bps) != 3
            or not all(is_int(bps, 0) and bps <= 10_000 for bps in account.factors_bps)
        ):
            fail("refused", "market_scope_not_supported")
        # A fixed-index market lets the review compare independently observed debt units.
        if len(account.legs) != 2 or {x.side for x in account.legs} != {"collateral", "debt"}:
            fail("refused", "market_scope_not_supported")
        for leg in account.legs:
            if not isinstance(leg.asset, str) or not _LABEL.fullmatch(leg.asset):
                fail("usage", "review_identity_missing")
            if type(leg.decimals) is not int or not 0 <= leg.decimals <= 36 or not _UINT.fullmatch(leg.units) or int(leg.units) >= 1 << 256:
                fail("refused", "token_units_invalid")
            if not _PRICE.fullmatch(leg.price_usd) or not Fraction(leg.price_usd) or not is_digest(leg.price_evidence):
                fail("refused", "price_evidence_invalid")
            legs[(leg.side, leg.asset)] = leg
        accounts[identity] = legs
    return accounts


def _problem(view: View, canonical: Mapping[tuple[str, int], str], now: int, max_age: int) -> str | None:
    event, known = _time(view.event_at), _time(view.known_at)
    if event > known or known > now:
        return "future_observation"
    if view.method != "lending.comet.account/1" or view.chain != "eip155:1":
        return "unsupported_review_method"
    if view.finalized is not True:
        return "block_not_final"
    block = canonical.get((view.chain, view.height))
    if block is None:
        return "canonical_block_missing"
    if block != view.block_hash:
        return "block_reorganized"
    if (
        not is_digest(view.evidence)
        or not is_digest(view.method_revision)
        or not _GIT_REVISION.fullmatch(view.source_revision)
        or (view.model_revision is not None and not is_digest(view.model_revision))
    ):
        return "observation_evidence_invalid"
    for account in view.accounts:
        for leg in account.legs:
            if leg.admitted is not True:
                return "input_denied"
            price_at, price_known = _time(leg.price_at), _time(leg.price_known_at)
            age = event - price_at
            if age < 0:
                return "future_price"
            if not price_at <= price_known <= known:
                return "future_price_knowledge"
            if age > max_age:
                return "stale_price"
    return None


def _quantity(leg: Leg) -> Fraction:
    return Fraction(int(leg.units), 10**leg.decimals)


def _valuation(legs: Mapping[tuple[str, str], Leg]) -> dict[str, str]:
    return {side: str(sum((_quantity(l) * Fraction(l.price_usd) for l in legs.values() if l.side == side), Fraction())) for side in ("collateral", "debt")}


def _question(view: View, account: Account, max_age: int) -> Json:
    legs = {leg.side: leg for leg in account.legs}
    collateral, debt = legs["collateral"], legs["debt"]
    prices = [Fraction(leg.price_usd) * _PRICE_SCALE for leg in (collateral, debt)]
    if any(price.denominator != 1 for price in prices):
        fail("refused", "review_price_precision_unsupported")
    weth, base = prices
    borrow, trigger, seize = (str(bps * 10**14) for bps in account.factors_bps)
    binding = digest([view.method_revision, view.model_revision, account.deployment, account.account, asdict(account)])
    observation = Evidence(
        id=f"account.{binding}",
        digest=view.evidence,
        observed_at=view.event_at,
        known_at=view.known_at,
        chain_id=view.chain,
        position=view.height,
        block_hash=view.block_hash,
        finality="final",
    )
    price_sources = [
        Evidence(id=f"price.{leg.side}", digest=leg.price_evidence, observed_at=leg.price_at, known_at=leg.price_known_at, chain_id=view.chain)
        for leg in (collateral, debt)
    ]
    return domain_call(
        "lending.comet.account",
        {
            "principal": debt.units,
            "borrow_index": str(account.borrow_index),
            "base": {"price": str(base), "scale": str(10**debt.decimals)},
            "assets": [
                {
                    "balance": collateral.units,
                    "price": str(weth),
                    "scale": str(10**collateral.decimals),
                    "borrow_factor": borrow,
                    "liquidate_factor": trigger,
                    "liquidation_factor": seize,
                }
            ],
        },
        as_of=view.known_at,
        revision=view.source_revision,
        evidence=[observation, *price_sources],
        max_age_seconds=max_age,
        chain_id=view.chain,
    )


def _position(
    view: View,
    account: Account,
    legs: Mapping[tuple[str, str], Leg],
    max_age: int,
    replay: Callable[[Json], Calculation],
) -> Json:
    question = _question(view, account, max_age)
    calc = replay(question)
    receipt, result = calc.receipt, calc.result
    if (
        receipt.get("basis") != "observed"
        or receipt.get("call_digest") != digest(question)
        or digest(receipt) != calc.receipt_digest
        or receipt.get("result_digest") != digest(result)
    ):
        fail("refused", "review_receipt_mismatch")
    if not calc.ok or receipt.get("state") != "calculated" or not isinstance(result, Mapping):
        fail("refused", "review_calculation_incomplete")
    fields = ("collateral_value", "debt_value", "liquidation_limit", "capacity")
    if any(not isinstance(result.get(key), str) or not _UINT.fullmatch(result[key]) or int(result[key]) >= 1 << 256 for key in fields):
        fail("refused", "review_receipt_output_invalid")
    if type(result.get("liquidatable")) is not bool:
        fail("refused", "review_receipt_output_invalid")
    collateral, debt, limit = (str(Fraction(int(result[key]), _PRICE_SCALE)) for key in fields[:3])
    if {"collateral": collateral, "debt": debt} != _valuation(legs):
        fail("refused", "review_independent_amount_mismatch")
    debt_leg = next(leg for leg in account.legs if leg.side == "debt")
    return {
        "deployment": account.deployment,
        "account": account.account,
        "receipt": calc.receipt_digest,
        "collateral": collateral,
        "debt": debt,
        "liquidation_limit": limit,
        "liquidatable": result["liquidatable"],
        "borrow_capacity": str(Fraction(int(result["capacity"]), 10**debt_leg.decimals)),
        "capacity_asset": debt_leg.asset,
    }


def _frame(
    view: View,
    accounts: Mapping[tuple[str, str], Mapping[tuple[str, str], Leg]],
    max_age: int,
    replay: Callable[[Json], Calculation],
) -> Json:
    return {
        "revision": view_id(view),
        "source_revision": view.source_revision,
        "event_at": view.event_at,
        "known_at": view.known_at,
        "chain": view.chain,
        "height": view.height,
        "block": view.block_hash,
        "method": view.method,
        "method_revision": view.method_revision,
        "model_revision": view.model_revision,
        "evidence": view.evidence,
        "unit": "USD",
        "basis": "observed",
        "market_liquidity": "market_liquidity_unobserved",
        "accounts": [
            _position(view, account, accounts[account.deployment, account.account], max_age, replay)
            for account in sorted(view.accounts, key=lambda a: (a.deployment, a.account))
        ],
    }


def _compare(
    before: View,
    after: View,
    left: dict[tuple[str, str], dict[tuple[str, str], Leg]],
    right: dict[tuple[str, str], dict[tuple[str, str], Leg]],
    current: Json,
) -> list[Json]:
    method_changed = (before.method_revision, before.source_revision) != (after.method_revision, after.source_revision)
    factors = {(account.deployment, account.account): account.factors_bps for account in before.accounts}
    new_factors = {(account.deployment, account.account): account.factors_bps for account in after.accounts}
    model_changed = before.model_revision != after.model_revision
    earlier, later = (_positions(current[side]) for side in ("before", "after"))
    rows = []
    for identity in sorted(left.keys() | right.keys()):
        old, new = left.get(identity), right.get(identity)
        row: Json = {"deployment": identity[0], "account": identity[1]}
        if old is None or new is None or old.keys() != new.keys() or any(old[k].decimals != new[k].decimals for k in old):
            rows.append({**row, "drivers": ["indeterminate"], "reason": "position_scope_changed"})
            continue
        if method_changed or model_changed or factors[identity] != new_factors[identity]:
            reason = "method_revision_changed" if method_changed else "model_revision_changed" if model_changed else "market_parameters_changed"
            rows.append({**row, "drivers": ["methodology"], "reason": reason})
            continue
        drivers: set[str] = set()
        amounts = []
        for key in sorted(old):
            a, b = old[key], new[key]
            old_qty, new_qty = _quantity(a), _quantity(b)
            old_price, new_price = Fraction(a.price_usd), Fraction(b.price_usd)
            if old_qty != new_qty:
                drivers.add("exposure")
            if old_price != new_price:
                drivers.add("valuation")
            exposure = (new_qty - old_qty) * old_price
            valuation = new_qty * (new_price - old_price)
            amounts.append(
                {"side": key[0], "asset": key[1], "exposure_usd": str(exposure), "valuation_usd": str(valuation), "change_usd": str(exposure + valuation)}
            )
        a_risk, b_risk = earlier[identity], later[identity]
        rows.append(
            {
                **row,
                "drivers": sorted(drivers) or ["unchanged"],
                "legs": amounts,
                "risk": {
                    "liquidation_limit_change_usd": str(Fraction(b_risk["liquidation_limit"]) - Fraction(a_risk["liquidation_limit"])),
                    "liquidatable_before": a_risk["liquidatable"],
                    "liquidatable_after": b_risk["liquidatable"],
                    "borrow_capacity_change": str(Fraction(b_risk["borrow_capacity"]) - Fraction(a_risk["borrow_capacity"])),
                    "capacity_asset": b_risk["capacity_asset"],
                },
            }
        )
    return rows


def _projection_id(projection: Mapping[str, Any] | None) -> str | None:
    """Compare exact numbers even when a transport uses trailing decimal zeros."""
    if projection is None or set(projection) != {"before", "after"}:
        return None
    prepared = {}
    try:
        for side in ("before", "after"):
            frame = projection[side]
            if not isinstance(frame, Mapping) or set(frame) != _FRAME_FIELDS:
                return None
            if any(
                not (value is None or type(value) is int or (isinstance(value, str) and len(value) <= 128))
                for name, value in frame.items()
                if name != "accounts"
            ):
                return None
            rows = frame["accounts"]
            if not isinstance(rows, list) or len(rows) > MAX_POSITIONS:
                return None
            parsed = []
            for row in rows:
                if not isinstance(row, Mapping) or set(row) != _ACCOUNT_FIELDS:
                    return None
                if any(not isinstance(row[name], str) or len(row[name]) > 128 for name in ("deployment", "account", "capacity_asset")):
                    return None
                if not is_digest(row["receipt"]) or type(row["liquidatable"]) is not bool:
                    return None
                amounts = {key: row[key] for key in _AMOUNTS}
                if any(not isinstance(value, str) or not _EXACT.fullmatch(value) for value in amounts.values()):
                    return None
                parsed.append({**row, **{key: str(Fraction(value)) for key, value in amounts.items()}})
            prepared[side] = {**frame, "accounts": sorted(parsed, key=lambda row: (row["deployment"], row["account"]))}
        return digest(prepared)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _observations(projected: Json, original: Json, surfaces: Sequence[Surface], allowed: frozenset[str]) -> list[Json]:
    if len(surfaces) > len(SURFACES) or not allowed <= set(SURFACES):
        fail("usage", "surface_scope_invalid")
    given = {s.name: s for s in surfaces}
    if len(given) != len(surfaces) or not given.keys() <= set(SURFACES):
        fail("usage", "surface_scope_invalid")
    results = []
    current_id, original_id = digest(projected), digest(original)
    for name in SURFACES:
        s = given.get(name)
        if s is None:
            state, reason = "unavailable", "observation_missing"
        elif s.status not in _SURFACE_STATES:
            state, reason = "disagrees", "unknown_surface_state"
        elif s.status != "observed":
            permitted = (s.status == "denied") == (name not in allowed)
            state, reason = (s.status, s.reason) if permitted and s.reason and s.projection is None else ("disagrees", "invalid_surface_disposition")
        elif name not in allowed:
            state, reason = "disagrees", "surface_not_authorized"
        else:
            observed_id = _projection_id(s.projection)
            if observed_id == current_id:
                state, reason = "agrees", None
            elif current_id != original_id and observed_id == original_id:
                state, reason = "superseded", "historical_revision"
            else:
                state, reason = "disagrees", "projection_differs"
        results.append({"surface": name, "state": state, "reason": reason, "revision_check_required": name == "offline"})
    return results


def _positions(frame: Json) -> dict[tuple[str, str], Json]:
    return {(row["deployment"], row["account"]): row for row in frame["accounts"]}


def _correction_values(old: Json, new: Json) -> list[Json]:
    previous, revised = _positions(old), _positions(new)
    rows = []
    for key in sorted(previous.keys() | revised.keys()):
        row: Json = {"deployment": key[0], "account": key[1]}
        if key not in previous or key not in revised:
            rows.append({**row, "reason": "position_scope_corrected"})
            continue
        a, b = previous[key], revised[key]
        for field in ("collateral", "debt", "liquidation_limit"):
            if a[field] != b[field]:
                rows.append({**row, "field": field, "unit": "USD", "delta": str(Fraction(b[field]) - Fraction(a[field]))})
    return rows


def reconstruct(
    before: View,
    after: View,
    *,
    known_at: str,
    canonical: Mapping[tuple[str, int], str],
    max_price_age_seconds: int,
    surfaces: Sequence[Surface],
    allowed: frozenset[str],
    correction: Correction | None = None,
    replay: Callable[[Json], Calculation] | None = None,
    withdrawn: frozenset[str] = frozenset(),
) -> Json:
    """Use a trusted domain-tools replay to compare snapshots. Withdrawal standing is supplied for this cutoff."""
    if (
        before.chain != after.chain
        or not is_int(before.height, 0)
        or not is_int(after.height, 0)
        or before.height >= after.height
        or _time(before.event_at) >= _time(after.event_at)
        or type(max_price_age_seconds) is not int
        or not 0 <= max_price_age_seconds < 2**32
    ):
        fail("refused", "review_pair_invalid")
    now, max_age = _time(known_at), max_price_age_seconds * 1000
    left, right = _accounts(before), _accounts(after)
    if not left and not right:
        return {"state": "unavailable", "reason": "review_account_missing", "drivers": ["indeterminate"], "original": None, "current": None}
    for view in (before, after):
        reason = "observation_withdrawn" if view_id(view) in withdrawn else _problem(view, canonical, now, max_age)
        if reason:
            return {"state": "unavailable", "reason": reason, "drivers": ["indeterminate"], "original": None, "current": None}
    if replay is None:
        return {"state": "unavailable", "reason": "review_calculation_missing", "drivers": ["indeterminate"], "original": None, "current": None}
    try:
        original = {"before": _frame(before, left, max_price_age_seconds, replay), "after": _frame(after, right, max_price_age_seconds, replay)}
    except DsiError as error:
        return {"state": "unavailable", "reason": error.code, "drivers": ["indeterminate"], "original": None, "current": None}
    current = original
    used = after
    corrected: Json | None = None
    if correction is not None and _time(correction.view.known_at) <= now:
        v = correction.view
        if (
            correction.replaces != view_id(after)
            or _time(v.known_at) <= _time(after.known_at)
            or (v.chain, v.height, v.block_hash, v.event_at) != (after.chain, after.height, after.block_hash, after.event_at)
        ):
            fail("refused", "correction_link_invalid")
        right = _accounts(v)
        reason = "observation_withdrawn" if view_id(v) in withdrawn else _problem(v, canonical, now, max_age)
        if reason:
            return {"state": "partial", "reason": reason, "drivers": ["correction", "indeterminate"], "original": original, "current": None}
        try:
            current = {**original, "after": _frame(v, right, max_price_age_seconds, replay)}
        except DsiError as error:
            return {"state": "partial", "reason": error.code, "drivers": ["correction", "indeterminate"], "original": original, "current": None}
        corrected = {
            "replaces": correction.replaces,
            "replacement": view_id(v),
            "known_at": v.known_at,
            "driver": "correction",
            "adjustments": _correction_values(original["after"], current["after"]),
        }
        used = v
    changes = _compare(before, used, left, right, current)
    observed = _observations(current, original, surfaces, allowed)
    full = all(r["state"] in ("agrees", "denied") for r in observed) and all("indeterminate" not in r["drivers"] for r in changes)
    return {
        "state": "full" if full else "partial",
        "original": original,
        "current": current,
        "correction": corrected,
        "changes": changes,
        "surfaces": observed,
        "known_at": known_at,
    }
