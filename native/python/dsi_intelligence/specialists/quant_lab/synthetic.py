"""Made-up histories for five research tasks. They follow simple invented rules and describe no real market or protocol.

The same seed gives the same rows. Each family has gaps, late reports, corrections, and a change of regime near its end.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping
from typing import Any

from ...core.canonical import digest, sha256
from ...core.errors import fail
from ...core.times import iso, utc_ms

Json = dict[str, Any]
FAMILIES = ("liquidity-stress", "provider-anomaly", "failure-class", "scenario-forecast", "wind-down")
DAY = 86_400_000
START = utc_ms("2026-01-01T00:00:00.000Z") or 0
ENTITIES, DAYS = 8, 90
#: A late change, so that the drift measure has something to find.
REGIME = 70
#: Entities of `wind-down` that end: day of the end, and the days until it became known.
SYNTHETIC_SCOPE = dict(network="synthetic", protocol=None, deployment=None, version=None, market=None)
ENDS = {8: (40, 0), 9: (52, 4), 10: (64, 0), 11: (74, 2), 12: (82, 0)}
#: An entity of `wind-down` that was listed on this day. Its older rows were delivered with the listing.
LISTED = {7: 25}


def _source(family: str) -> str:
    return sha256(f"synthetic/{family}")


class _Writer:
    def __init__(self, family: str, seed: str) -> None:
        self.rows: list[Json] = []
        self._family, self.r = family, random.Random(f"{family}/{seed}")

    def add(self, entity: str, event: int, values: Json, *, group: str | None = None, late: int = 0, of: str | None = None) -> str:
        row = {
            "schema": "dsi.observation.v1", "entity": entity, "event_at": iso(event), "known_at": iso(event + late),
            "fetched_at": iso(event + late), "values": values, "missing": {k: "provider_gave_no_value" for k, v in values.items() if v is None},
            "source_id": f"src_{_source(self._family)[:32]}",
            "source_digest": _source(self._family), "correction_of": of, "group": group,
            "scope": dict(SYNTHETIC_SCOPE)}
        # The dataset package (#212) names a row after its content.
        row["id"] = f"obs.{digest(row)[:40]}"
        self.rows.append(row)
        return row["id"]

    def noise(self, size: float) -> float:
        # A sum of uniform draws. It needs no math function whose last digit could differ between machines.
        return size * (sum(self.r.random() for _ in range(6)) - 3)


def factor_history(seed: str = "lab-1", *, entities: int = 40, strength: float = 0.15) -> Json:
    """{data, plan} for a factor study. `pull` moves the later outcome by `strength`. `echo` follows `pull`, and the other two are noise.

    `habit` belongs to the entity and hardly moves, which is the noise that is easiest to mistake for a finding.
    """
    w = _Writer("factor-history", seed)
    ends = {n: (40 + 11 * k, 2 * k) for k, n in enumerate(range(3, entities, 13))}
    for n in range(entities):
        habit, usual, pull, away = w.noise(1), w.noise(0.5), w.noise(1), 0.0
        for day in range(ends[n][0] if n in ends else DAYS):
            away = 0.7 * away + 0.3 * strength * pull * 2 + w.noise(0.2)
            pull = 0.9 * pull + w.noise(0.3)
            late = DAY * 2 if w.r.random() < 0.05 else 3_600_000
            row = {"pull": pull, "echo": pull + w.noise(0.7), "habit": habit + w.noise(0.05), "chatter": w.noise(1)}
            row["outcome"] = 5 + usual + away
            given = {k: _text(v) if k == "outcome" or w.r.random() >= 0.03 else None for k, v in row.items()}
            w.add(f"entity-{n}", START + day * DAY, {**given, "outcome_status": "confirmed"}, late=late)
    names = ("pull", "echo", "habit", "chatter")
    manifest = {
        "schema": "dsi.feature-manifest.v2", "id": "synthetic.factor-history", "version": "1.0.0", "purpose": "research", "synthetic": True,
        "rights": "synthetic",
        "features": [{"name": n, "value": n, "transform": "last", "unit": "synthetic_index", "window_seconds": 7 * 86_400,
                      "max_age_seconds": 3 * 86_400} for n in names],
        "label": {"value": "outcome", "kind": "number", "horizon_seconds": 3 * 86_400, "classes": None,
                  "unit": "synthetic_index", "coverage": _coverage(False)},
        "source_digests": [_source("factor-history")]}
    plan = {
        "id": "synthetic.factor-study", "factors": [{"name": n, "sign": 1, "why": "Invented for this history"} for n in names],
        "dropped": [{"name": "colour", "reason": "Looked at in an earlier draft of this made-up study"}], "min_entities": 8, "min_dates": 10, "block_dates": 3,
        "draws": 999, "seed": seed, "regimes": [{"name": "early", "from": iso(START)}, {"name": "late", "from": iso(START + 50 * DAY)}],
        "frozen_at": iso(START + (DAYS + 5) * DAY)}
    data = {
        "rows": w.rows, "manifest": manifest, "times": [START + day * DAY + DAY // 2 for day in range(8, DAYS - 3, 2)], "until": START + (DAYS + 5) * DAY,
        "cohort": _cohort(entities, ends, {})}
    return {"data": data, "plan": plan}


def _text(x: float) -> str:
    return f"{x:.4f}"


def _series(w: _Writer, entity: str, day: int, x: float, y: float, state: str, group: str | None) -> None:
    """One day: two readings, some gaps, some late, some corrected, and the state that a person recorded the next day."""
    at = START + day * DAY
    late = DAY * 2 if w.r.random() < 0.05 else 3_600_000
    gone = w.r.random() < 0.04
    first = w.add(entity, at, {"x": None if gone else _text(x), "y": _text(y), **({"outcome_status": "confirmed"} if state == "none" else {})}, late=late)
    if w.r.random() < 0.03:
        w.add(entity, at, {"x": _text(x * 1.02), "y": _text(y), **({"outcome_status": "confirmed"} if state == "none" else {})}, late=late + 3 * DAY, of=first)
    w.add(entity, at + 1000, {"state": state, **({"outcome_status": "confirmed"} if state != "none" else {})}, group=group, late=DAY // 2)


def _episodes(w: _Writer, rate: float) -> list[tuple[int, int]]:
    out, day = [], 6
    while day < DAYS:
        if w.r.random() < rate:
            length = 2 + w.r.randrange(3)
            out.append((day, day + length))
            day += length + 5
        day += 1
    return out


def _states(w: _Writer, name: Callable[[], str], rate: float, ends: Mapping[int, tuple[int, int]] | None = None) -> None:
    """Pressure builds before most episodes and also without one, so no single reading gives the label away.

    An entity that ends goes through stress in its last eight days, and no pressure comes before that.
    """
    ends = ends or {}
    for n in range(ENTITIES + len(ends)):
        entity, episodes = f"entity-{n}", _episodes(w, rate)
        names = [name() for _ in episodes]
        level = 1.0 + 0.1 * n
        last = ends[n][0] if n in ends else DAYS
        for day in range(last):
            quiet = n in ends and day >= last - 11
            here = next((i for i, (a, b) in enumerate(episodes) if a <= day < b), None)
            coming = next((i for i, (a, _) in enumerate(episodes) if 0 < a - day <= 3), None)
            push = 0.0 if coming is None or w.r.random() < 0.25 else 1.0
            false_push = 0.8 if w.r.random() < 0.05 else 0.0
            shift = 0.6 if day >= REGIME else 0.0
            kind = names[here if here is not None else coming] if (here is not None or coming is not None) else None
            side = {None: 0.0, "feed-delay": 1.0, "price-gap": -1.0}.get(kind, 0.4)
            x = level + push + false_push + shift + w.noise(0.35)
            y = 2.0 + side * (push + (here is not None) * 0.5) + w.noise(0.35)
            if quiet:
                x, y = level + w.noise(0.35), 2.0 + w.noise(0.35)
                _series(w, entity, day, x, y, "stress" if day >= last - 8 else "normal", f"{entity}/end")
                continue
            _series(w, entity, day, x, y, "normal" if here is None else names[here], None if here is None else f"{entity}/episode-{here}")


def _forecast(w: _Writer) -> None:
    for n in range(ENTITIES):
        x, pull = 10.0 + n, 0.12
        for day in range(DAYS):
            centre = 10.0 + n + (2.0 if day >= REGIME else 0.0)
            x += pull * (centre - x) + w.noise(0.4)
            _series(w, f"entity-{n}", day, x, centre + w.noise(0.8), "none", None)


def _cohort(entities: int, ends: Mapping[int, tuple[int, int]], listed: Mapping[int, int]) -> Json:
    def member(n: int) -> Json:
        start = iso(START + listed.get(n, 0) * DAY)
        day, late = ends.get(n, (None, 0))
        return {
            "entity": f"entity-{n}", "scope": dict(SYNTHETIC_SCOPE), "eligible_from": start, "eligible_known_at": start,
            "ended_at": None if day is None else iso(START + day * DAY),
            "ended_known_at": None if day is None else iso(START + (day + late) * DAY), "end_reason": None if day is None else "wound_down"}

    return {"schema": "dsi.lab-cohort.v2", "members": [member(n) for n in range(entities)], "gaps": []}


def survivors_only(data: Json) -> Json:
    """The same history after somebody has cleaned it: the ended entities are gone from the rows and from the cohort. It shows the mistake."""
    gone = {m["entity"] for m in data["cohort"]["members"] if m["ended_at"] is not None}
    left = [m for m in data["cohort"]["members"] if m["entity"] not in gone]
    return {**data, "rows": [r for r in data["rows"] if r["entity"] not in gone], "cohort": {**data["cohort"], "members": left}}


def _coverage(classification: bool) -> Json:
    return {"mode": "any_event" if classification else "endpoint", "cadence_seconds": 86_400 if classification else None,
            "endpoint_tolerance_seconds": None if classification else 43_200, "max_delay_seconds": 172_800}


def dataset(family: str, seed: str = "lab-1") -> Json:
    """{rows, manifest, times, until, costs, cohort}"""
    if family not in FAMILIES:
        fail("usage", "unknown_lab_family")
    w = _Writer(family, seed)
    match family:
        case "liquidity-stress":
            _states(w, lambda: "stress", 0.035)
            classes = ["normal", "stress"]
        case "provider-anomaly":
            _states(w, lambda: "anomaly", 0.02)
            classes = ["normal", "anomaly"]
        case "failure-class":
            _states(w, lambda: "feed-delay" if w.r.random() < 0.5 else "price-gap", 0.05)
            classes = ["normal", "feed-delay", "price-gap"]
        case "wind-down":
            _states(w, lambda: "stress", 0.035, ENDS)
            classes = ["normal", "stress"]
        case _:
            _forecast(w)
            classes = None

    def feature(name: str, value: str, transform: str, days: int) -> Json:
        return {"name": name, "value": value, "transform": transform, "unit": "observations" if transform == "count" else "synthetic_index",
                "window_seconds": days * 86_400, "max_age_seconds": 3 * 86_400}

    manifest = {
        "schema": "dsi.feature-manifest.v2", "id": f"synthetic.{family}", "version": "1.0.0", "purpose": "research", "synthetic": True, "rights": "synthetic",
        "features": [feature("x_last", "x", "last", 7), feature("x_change", "x", "change", 7), feature("x_mean", "x", "mean", 14),
                     feature("y_last", "y", "last", 7), feature("reports", "x", "count", 7)],
        "label": {"value": "state" if classes else "x", "kind": "class" if classes else "number", "horizon_seconds": 3 * 86_400, "classes": classes,
                  "unit": "category" if classes else "synthetic_index", "coverage": _coverage(classes is not None)},
        "source_digests": [_source(family)],
    }
    # Decisions are taken at noon, after the first report of the day.
    times = [START + day * DAY + DAY // 2 for day in range(14, DAYS - 3)]
    ends, listed = (ENDS, LISTED) if family == "wind-down" else ({}, {})
    return {
        "family": family, "seed": seed, "rows": w.rows, "manifest": manifest, "times": times, "until": START + math.ceil(DAYS + 5) * DAY,
        "costs": {"false_alarm": 1, "miss": 5}, "cohort": _cohort(ENTITIES + len(ends), ends, listed)}
