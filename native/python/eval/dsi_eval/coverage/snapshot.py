"""Checks a snapshot of ranked assets, and selects what was known at a point in time.

A row that cannot support a calculation is refused. A missing market cap is a stated fact with a reason, never a blank
and never a zero. Messages name a field and a row number. They never repeat a row, because real rows can be licensed.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, NoReturn

from ..core.canonical import MAX_SAFE, digest, is_digest, order
from ..core.errors import fail
from ..core.times import utc_ms

SCHEMA = "dsi.coverage-snapshot/1"
UNKNOWN = "unknown"
NATIVE = ("native_l1", "native_l2_gas")
CLAIMS = ("wrapped", "liquid_staking")  # a claim represents another asset, so counting both counts the same value twice
CLASSES = (*NATIVE, *CLAIMS, "stablecoin", "protocol_token", UNKNOWN)
RIGHTS = ("synthetic", "public", "unreviewed", "restricted")

_ID = re.compile(r"[a-z0-9][a-z0-9._:/-]{0,127}")  # one spelling for each identity: lower case, no spaces
_DECIMAL = re.compile(r"(0|[1-9][0-9]{0,39})(?:\.([0-9]{1,18}))?")
_SOURCE_FIELDS = ("id", "raw_sha256", "retrieved_at", "rights")
_ROW_FIELDS = ("asset_id", "asset_class", "home_network", "family", "market_cap", "effective_at", "first_known_at", "revision", "source_id")


@dataclass(frozen=True)
class Row:
    """One checked observation. `cap` is in units of 10^-18, or None with the reason in `gap`."""

    at: int
    id: str
    asset_class: str
    network: str
    family: str
    cap: int | None
    gap: str | None
    effective: int
    known: int
    revision: int
    source: str
    rank: int | None
    represents: str | None
    digest: str


@dataclass(frozen=True)
class Source:
    id: str
    raw_sha256: str
    retrieved_at: str
    rights: str
    retrieved: int


@dataclass(frozen=True)
class Snapshot:
    sources: dict[str, Source]
    rows: list[Row]
    digest: str


@dataclass(frozen=True)
class Known:
    """The rows in force, the family of each network in use, and the assets that nobody knew yet."""

    rows: list[Row]
    families: dict[str, str]
    not_yet_known: list[str]


def refuse(code: str, row: int | None = None, field: str | None = None) -> NoReturn:
    fail("usage", code, " at ".join(part for part in (field, None if row is None else f"row {row}") if part))


def whole(value: Any, least: int) -> bool:
    """A whole number in the safe range. 1.0 counts, as in JSON; True does not."""
    if not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value):
        return False
    return float(value).is_integer() and least <= value <= MAX_SAFE


def instant(value: Any, row: int | None = None, field: str = "time") -> int:
    """Seconds in UTC. A date that does not exist is refused."""
    ms = utc_ms(value)
    if ms is None:
        refuse("bad_time", row, field)
    return ms // 1000


def units(value: Any, row: int | None = None, field: str = "value") -> int:
    """A decimal text as a whole number of 10^-18 units."""
    found = _DECIMAL.fullmatch(value) if isinstance(value, str) else None
    if found is None:
        refuse("bad_decimal", row, field)
    return int(found[1] + (found[2] or "").ljust(18, "0"))


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _fields(value: Mapping[str, Any], required: Sequence[str], row: int | None, optional: Sequence[str] = ()) -> None:
    for name in required:
        if name not in value:
            refuse("missing_field", row, name)
    if any(name not in required and name not in optional for name in value):
        refuse("unknown_field", row)


def _cap(value: Any, row: int) -> int | None:
    if not isinstance(value, Mapping):
        refuse("bad_market_cap", row, "market_cap")
    if value.get("status") == "observed":
        _fields(value, ("status", "value"), row)
        return units(value["value"], row, "market_cap")
    if value.get("status") != "missing":
        refuse("bad_market_cap", row, "market_cap")
    _fields(value, ("status", "reason"), row)
    if not _is_id(value["reason"]):
        refuse("missing_needs_reason", row, "market_cap")
    return None


def _sources(values: Sequence[Any]) -> dict[str, Source]:
    found: dict[str, Source] = {}
    for i, x in enumerate(values):
        if not isinstance(x, Mapping):
            refuse("bad_source", i, "sources")
        _fields(x, _SOURCE_FIELDS, i)
        if not _is_id(x["id"]) or not is_digest(x["raw_sha256"]) or x["rights"] not in RIGHTS:
            refuse("bad_source", i, "sources")
        if x["id"] in found:
            refuse("duplicate_source", i, "sources")
        found[x["id"]] = Source(**x, retrieved=instant(x["retrieved_at"], i, "retrieved_at"))
    return found


def _check_represents(r: Mapping[str, Any], i: int) -> None:
    if r["asset_class"] in CLAIMS:
        if not _is_id(r.get("represents")) or r["represents"] == r["asset_id"]:
            refuse("claim_needs_underlying", i, "represents")
    elif "represents" in r:
        refuse("unexpected_underlying", i, "represents")


def _row(r: Any, i: int, sources: Mapping[str, Source], seen: set[tuple[str, int, int]]) -> Row:
    if not isinstance(r, Mapping):
        refuse("bad_row", i)
    _fields(r, _ROW_FIELDS, i, ("rank", "represents"))
    for name in ("asset_id", "home_network", "family"):
        if not _is_id(r[name]):
            refuse("bad_identity", i, name)
    if r["asset_class"] not in CLASSES:
        refuse("bad_asset_class", i, "asset_class")
    if not whole(r["revision"], 1):
        refuse("bad_revision", i, "revision")
    if "rank" in r and not whole(r["rank"], 1):
        refuse("bad_rank", i, "rank")
    _check_represents(r, i)
    source = sources.get(r["source_id"]) if isinstance(r["source_id"], str) else None
    if source is None:
        refuse("unknown_source", i, "source_id")
    effective, known = instant(r["effective_at"], i, "effective_at"), instant(r["first_known_at"], i, "first_known_at")
    if known < effective:
        refuse("known_before_effective", i, "first_known_at")
    if known < source.retrieved:
        refuse("known_before_retrieved", i, "first_known_at")
    key = (r["asset_id"], effective, int(r["revision"]))
    if key in seen:
        refuse("duplicate_observation", i, "asset_id")
    seen.add(key)
    if r["home_network"] == UNKNOWN and r["family"] != UNKNOWN:
        refuse("family_without_network", i, "family")
    return Row(
        at=i,
        id=r["asset_id"],
        asset_class=r["asset_class"],
        network=r["home_network"],
        family=r["family"],
        cap=_cap(r["market_cap"], i),
        gap=r["market_cap"].get("reason"),
        effective=effective,
        known=known,
        revision=int(r["revision"]),
        source=source.id,
        rank=int(r["rank"]) if "rank" in r else None,
        represents=r.get("represents"),
        digest=digest(r),
    )


def parse_snapshot(value: Any) -> Snapshot:
    if not isinstance(value, Mapping) or value.get("schema") != SCHEMA:
        refuse("bad_schema")
    _fields(value, ("schema", "currency", "sources", "rows"), None)
    if value["currency"] != "USD":
        refuse("bad_currency")
    if any(not isinstance(value[k], list | tuple) or not value[k] for k in ("sources", "rows")):
        refuse("empty_snapshot")
    sources, seen = _sources(value["sources"]), set[tuple[str, int, int]]()
    rows = [_row(r, i, sources, seen) for i, r in enumerate(value["rows"])]
    rows.sort(key=lambda r: (order(r.id), r.effective, r.revision))
    return Snapshot(sources, rows, digest([*(r.digest for r in rows), *sorted(digest(s) for s in value["sources"])]))


def as_known(parsed: Snapshot, query: Mapping[str, Any]) -> Known:
    """One row for each asset as it was known at `known_by`, for the state at `as_of`.

    The newest effective time wins, then the highest revision of the source. The order of arrival never decides, so
    an old revision that arrives late changes nothing.
    """
    at, by, max_age = instant(query.get("as_of"), None, "as_of"), instant(query.get("known_by"), None, "known_by"), query.get("max_age_s")
    if not whole(max_age, 0) or max_age is None:
        refuse("bad_max_age")
    if by < at:
        refuse("known_by_before_as_of")
    # The rows are sorted, so the last one wins.
    pick = {r.id: r for r in parsed.rows if r.effective <= at and r.known <= by}
    rows = [replace(r, cap=None, gap="stale") if at - r.effective > max_age and r.cap is not None else r for r in pick.values()]
    # One network has one family among the rows in use. With two, chance would decide whether an asset is covered.
    # A row that nobody knew yet must not decide this either.
    families: dict[str, str] = {}
    for r in rows:
        if r.network != UNKNOWN and families.setdefault(r.network, r.family) != r.family:
            refuse("network_has_two_families", r.at, "family")
    return Known(rows, families, [i for i in dict.fromkeys(r.id for r in parsed.rows) if i not in pick])
