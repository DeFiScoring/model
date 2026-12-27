"""How much market value sits on networks that can be read. Every share is an exact fraction.

The result is research evidence. It is not a score and it admits no network.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from math import gcd
from typing import Any

from ..core.canonical import digest, order, seal
from .snapshot import CLAIMS, NATIVE, UNKNOWN, Known, Row, as_known, parse_snapshot, refuse, whole

VERSION = "dsi.network-coverage/1"
_QUERY_FIELDS = {"as_of", "known_by", "max_age_s", "top_n", "scenarios"}
_SCALE = 10**12

COHORTS: dict[str, Callable[[Row], bool]] = {
    "native": lambda r: r.asset_class in NATIVE,
    "all": lambda r: True,
    "without_claims": lambda r: r.asset_class not in CLAIMS,  # wrapped and staked assets repeat the value of another asset
}


@dataclass(frozen=True)
class Scenario:
    id: str
    networks: frozenset[str]
    families: frozenset[str]
    absent: list[str]

    def covers(self, row: Row) -> bool:
        """A scenario cannot name `unknown`, so an asset without a known home is never covered."""
        return row.network in self.networks or row.family in self.families


def ratio(n: int, d: int) -> dict[str, str]:
    """n/d in lowest terms, and with twelve decimals, rounded half to even."""
    common = gcd(n, d) or 1
    q, rest = divmod(n * _SCALE, d)
    if 2 * rest > d or (2 * rest == d and q % 2 == 1):
        q += 1
    text = str(q).rjust(13, "0")
    return {"exact": f"{n // common}/{d // common}", "decimal": f"{text[:-12]}.{text[-12:]}"}


def _ids(rows: Sequence[Row]) -> list[str]:
    return sorted((r.id for r in rows), key=order)


def _is_name(value: Any) -> bool:
    return isinstance(value, str) and value not in ("", UNKNOWN)


def _scenarios(values: Any, families: Mapping[str, str]) -> list[Scenario]:
    if not isinstance(values, list | tuple) or not values:
        refuse("no_scenarios")
    found: dict[str, Scenario] = {}
    for s in values:
        if not isinstance(s, Mapping) or set(s) != {"id", "networks", "families"} or not isinstance(s["id"], str) or not s["id"] or s["id"] in found:
            refuse("bad_scenario")
        networks, kinds = s["networks"], s["families"]
        if not isinstance(networks, list | tuple) or not isinstance(kinds, list | tuple) or not all(map(_is_name, [*networks, *kinds])):
            refuse("bad_scenario")
        # A misspelled name would cover nothing without a word, so it is reported.
        absent = [n for n in networks if n not in families] + [f for f in kinds if f not in families.values()]
        found[s["id"]] = Scenario(s["id"], frozenset(networks), frozenset(kinds), sorted(absent, key=order))
    return list(found.values())


def _withheld(reason: str, rows: Sequence[Row] = ()) -> dict[str, Any]:
    return {"status": "withheld", "reason": reason, "ids": _ids(rows)}


def _cap(row: Row) -> int:
    if row.cap is None:
        raise ValueError("a missing cap has no value")
    return row.cap


def _total(rows: Sequence[Row]) -> int:
    return sum(map(_cap, rows))


def _largest(rows: Sequence[Row], top_n: int) -> list[Row] | dict[str, Any]:
    """The top_n rows by market cap, or why nobody can say which they are."""
    missing = [r for r in rows if r.cap is None]
    if missing:
        return _withheld("rank_needs_every_cap", missing)
    if len(rows) < top_n:
        return _withheld("fewer_assets_than_requested")
    ranked = sorted(rows, key=lambda r: (-_cap(r), order(r.id)))
    last = ranked[top_n - 1].cap
    if len(ranked) > top_n and ranked[top_n].cap == last:
        return _withheld("tie_at_cutoff", [r for r in ranked if r.cap == last])
    return ranked[:top_n]


def _families(rows: Sequence[Row], total: int) -> list[dict[str, Any]]:
    by_family: dict[str, int] = {}
    for r in rows:
        by_family[r.family] = by_family.get(r.family, 0) + _cap(r)
    return [{"family": family, "share": ratio(cap, total)} for family, cap in sorted(by_family.items(), key=lambda x: (-x[1], order(x[0])))]


def _cohort(rows: Sequence[Row], scenarios: Sequence[Scenario], top_n: int | None) -> dict[str, Any]:
    if not rows:
        return _withheld("empty_cohort")
    members = list(rows)
    if top_n is not None:
        largest = _largest(rows, top_n)
        if isinstance(largest, dict):
            return largest
        members = largest
    homeless, missing = [r for r in members if r.network == UNKNOWN], [r for r in members if r.cap is None]
    counts = [{"id": s.id, "assets": sum(map(s.covers, members)), "absent_names": s.absent} for s in scenarios]
    base = {"assets": len(members), "unknown_home": _ids(homeless), "observed_zero": _ids([r for r in members if r.cap == 0])}
    if missing:
        gaps = [{"id": r.id, "reason": r.gap} for r in sorted(missing, key=lambda r: order(r.id))]
        return {**_withheld("missing_market_cap", missing), **base, "gaps": gaps, "scenarios": counts}
    total, unknown = _total(members), _total(homeless)
    if total == 0:
        return {**_withheld("zero_denominator"), **base, "scenarios": counts}
    shares = []
    for scenario, count in zip(scenarios, counts, strict=True):
        got = _total([r for r in members if scenario.covers(r)])
        # An unknown home could be a covered network, so the share is a range until somebody finds out.
        shares.append({**count, "share": ratio(got, total), "at_most": ratio(got + unknown, total)})
    return {"status": "computed", **base, "scenarios": shares, "families": _families(members, total)}


def rank_conflicts(rows: Sequence[Row]) -> list[str]:
    """Given ranks that contradict the caps. They never enter a share. They show that the input contradicts itself."""
    ranked = [(r.rank, r.id, r.cap) for r in rows if r.rank is not None and r.cap is not None]
    ranked.sort(key=lambda x: (x[0], order(x[1])))
    groups: dict[int, list[tuple[str, int]]] = {}
    for rank, name, cap in ranked:
        groups.setdefault(rank, []).append((name, cap))
    found: set[str] = set()
    lowest: int | None = None  # the lowest cap among all better ranks
    for group in groups.values():
        first = group[0][1]
        found |= {name for name, cap in group if cap != first or (lowest is not None and cap > lowest)}
        low = min(cap for _, cap in group)
        lowest = low if lowest is None else min(lowest, low)
    return sorted(found, key=order)


def _cohorts(known: Known, scenarios: Sequence[Scenario], top_n: int | None) -> dict[str, Any]:
    # A row of an unknown class may be native or not. A guess would move the denominator.
    unclassified = [r for r in known.rows if r.asset_class == UNKNOWN]
    return {
        name: _withheld("unknown_asset_class", unclassified) if name != "all" and unclassified else _cohort([r for r in known.rows if member(r)], scenarios, top_n)
        for name, member in COHORTS.items()
    }  # fmt: skip


def coverage(snapshot: Any, query: Any) -> dict[str, Any]:
    """query: as_of, known_by, max_age_s, top_n and scenarios with id, networks and families.

    `as_of` is the time that the figures describe. `known_by` is the time at which they were available.
    """
    parsed = parse_snapshot(snapshot)
    if not isinstance(query, Mapping):
        refuse("bad_query")
    if any(k not in _QUERY_FIELDS for k in query):
        refuse("unknown_query_field")  # a misspelled option would be ignored
    top_n = query.get("top_n")
    if top_n is not None and not whole(top_n, 1):
        refuse("bad_top_n")
    known = as_known(parsed, query)
    scenarios = _scenarios(query.get("scenarios"), known.families)
    present = {r.id for r in known.rows}
    used = [parsed.sources[name] for name in sorted({r.source for r in known.rows}, key=order)]
    return seal(
        {
            "schema": VERSION,
            "purpose": "research",
            "admits_network": False,
            "query": {**{k: query.get(k) for k in ("as_of", "known_by", "max_age_s")}, "top_n": top_n, "scenarios": digest(query["scenarios"])},
            "snapshot_digest": parsed.digest,
            "rows_digest": digest([r.digest for r in known.rows]),
            "sources": [{"id": s.id, "raw_sha256": s.raw_sha256, "retrieved_at": s.retrieved_at, "rights": s.rights} for s in used],
            "may_publish_figures": bool(used) and all(s.rights in ("synthetic", "public") for s in used),
            "not_yet_known": known.not_yet_known,
            "rank_conflicts": rank_conflicts(known.rows),
            # `without_claims` drops these although the asset behind them is not in the snapshot, so it understates value.
            "claims_without_underlying": _ids([r for r in known.rows if r.represents is not None and r.represents not in present]),
            "cohorts": _cohorts(known, scenarios, None if top_n is None else int(top_n)),
        }
    )
