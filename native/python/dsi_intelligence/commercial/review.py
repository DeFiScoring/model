"""Check an offline lending review against two dated observations.

A revision check is an input. An offline reader can check its own numbers
and still needs a current revision check when it reconnects.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from fractions import Fraction
from typing import Any, Literal

from ..core.canonical import digest
from ..core.errors import fail
from ..core.kit import is_digest
from ..core.times import utc_ms

Json = dict[str, Any]
SURFACES = ("app", "report", "csv", "json", "pdf", "offline")
MAX_POSITIONS = 1_000
_SURFACE_STATES = ("observed", "unavailable", "omitted", "denied")
_FRAME_FIELDS = {"revision", "event_at", "known_at", "chain", "height", "block", "method", "method_revision", "model_revision", "evidence", "unit", "accounts"}
_ACCOUNT_FIELDS = {"deployment", "account", "collateral", "debt"}
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,35})(?:\.[0-9]{1,36})?")
_EXACT = re.compile(r"[0-9]{1,78}(?:\.[0-9]{1,36}|/[1-9][0-9]{0,77})?")
_UINT = re.compile(r"0|[1-9][0-9]{0,77}")


@dataclass(frozen=True)
class Leg:
    asset: str
    side: Literal["collateral", "debt"]
    units: str
    decimals: int
    price_usd: str
    price_at: str
    price_evidence: str
    admitted: bool


@dataclass(frozen=True)
class Account:
    deployment: str
    account: str
    legs: tuple[Leg, ...]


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
        if not all(identity):
            fail("usage", "review_identity_missing")
        if identity in accounts:
            fail("refused", "duplicate_exposure")
        legs = {}
        # The calculator checks one reviewed market with one collateral and one debt asset.
        if len(account.legs) != 2 or {x.side for x in account.legs} != {"collateral", "debt"}:
            fail("refused", "market_scope_not_supported")
        for leg in account.legs:
            if not leg.asset:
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
    if not is_digest(view.evidence) or not is_digest(view.method_revision) or (view.model_revision is not None and not is_digest(view.model_revision)):
        return "observation_evidence_invalid"
    for account in view.accounts:
        for leg in account.legs:
            if leg.admitted is not True:
                return "input_denied"
            age = event - _time(leg.price_at)
            if age < 0:
                return "future_price"
            if age > max_age:
                return "stale_price"
    return None


def _quantity(leg: Leg) -> Fraction:
    return Fraction(int(leg.units), 10**leg.decimals)


def _valuation(legs: Mapping[tuple[str, str], Leg]) -> dict[str, str]:
    return {side: str(sum((_quantity(l) * Fraction(l.price_usd) for l in legs.values() if l.side == side), Fraction())) for side in ("collateral", "debt")}


def _frame(view: View, accounts: Mapping[tuple[str, str], Mapping[tuple[str, str], Leg]]) -> Json:
    return {
        "revision": view_id(view),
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
        "accounts": [{"deployment": key[0], "account": key[1], **_valuation(legs)} for key, legs in sorted(accounts.items())],
    }


def _compare(
    before: View, after: View, left: dict[tuple[str, str], dict[tuple[str, str], Leg]], right: dict[tuple[str, str], dict[tuple[str, str], Leg]]
) -> list[Json]:
    method_changed = before.method_revision != after.method_revision
    model_changed = before.model_revision != after.model_revision
    rows = []
    for identity in sorted(left.keys() | right.keys()):
        old, new = left.get(identity), right.get(identity)
        row: Json = {"deployment": identity[0], "account": identity[1]}
        if old is None or new is None or old.keys() != new.keys() or any(old[k].decimals != new[k].decimals for k in old):
            rows.append({**row, "drivers": ["indeterminate"], "reason": "position_scope_changed"})
            continue
        if method_changed or model_changed:
            reason = "method_revision_changed" if method_changed else "model_revision_changed"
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
        rows.append({**row, "drivers": sorted(drivers) or ["unchanged"], "legs": amounts})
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
                if any(not isinstance(row[name], str) or len(row[name]) > 128 for name in ("deployment", "account")):
                    return None
                amounts = [row[k] for k in ("collateral", "debt")]
                if any(not isinstance(value, str) or not _EXACT.fullmatch(value) for value in amounts):
                    return None
                collateral, debt = (str(Fraction(value)) for value in amounts)
                parsed.append({**row, "collateral": collateral, "debt": debt})
            prepared[side] = {**frame, "accounts": parsed}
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
) -> Json:
    """Compare two snapshots and the permitted observations of those snapshots."""
    if (
        before.chain != after.chain
        or type(before.height) is not int
        or type(after.height) is not int
        or before.height < 0
        or before.height >= after.height
        or _time(before.event_at) >= _time(after.event_at)
        or type(max_price_age_seconds) is not int
        or max_price_age_seconds < 0
    ):
        fail("refused", "review_pair_invalid")
    now, max_age = _time(known_at), max_price_age_seconds * 1000
    left, right = _accounts(before), _accounts(after)
    for view in (before, after):
        if reason := _problem(view, canonical, now, max_age):
            return {"state": "unavailable", "reason": reason, "drivers": ["indeterminate"], "original": None, "current": None}
    original = {"before": _frame(before, left), "after": _frame(after, right)}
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
        if reason := _problem(v, canonical, now, max_age):
            return {"state": "partial", "reason": reason, "drivers": ["correction", "indeterminate"], "original": original, "current": None}
        current = {**original, "after": _frame(v, right)}
        corrected = {"replaces": correction.replaces, "replacement": view_id(v), "known_at": v.known_at, "driver": "correction"}
        used = v
    changes = _compare(before, used, left, right)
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
