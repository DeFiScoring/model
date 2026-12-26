"""Compares detection schedules on the same recorded path: a reading when a common price changes, against a fixed schedule.

Every arm uses the same rule and reads the same path, so only the reading times differ.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import seal
from ..core.times import utc_ms
from ..finance.values import keys
from .timeline import timeline

Path = Sequence[Mapping[str, Any]]


def _truth(events: Sequence[Mapping[str, Any]], end: int) -> list[tuple[int, int, bool]]:
    """(from, to, closed) of every incident on the full path."""
    out: list[tuple[int, int, bool]] = []
    for e in events:
        at = utc_ms(e["at"]) or 0
        if e["type"] == "breached":
            out.append((at, end, False))
        elif e["type"] == "cleared" and out:
            out[-1] = (out[-1][0], at, True)
    return out


def _read(path: Path, times: Sequence[Any], name: str, end: int) -> list[dict[str, Any]]:
    """What a reader sees at each time: the newest point of the path, or nothing before the first one."""
    out, before = [], None
    for t in times:
        ms = utc_ms(t)
        if ms is None or ms > end:
            raise TypeError(f"reading time in {name}")
        if before is not None and ms <= before:
            raise TypeError(f"reading times in {name} are not in order")
        before, last = ms, None
        for p in path:
            if (utc_ms(p["at"]) or 0) > ms:
                break
            last = p
        out.append({"at": t, "value": last["value"] if last else None, "status": last["status"] if last else "unavailable"})
    return out


def _arm(rule: Mapping[str, Any], reads: Sequence[Mapping[str, Any]], truth: Sequence[tuple[int, int, bool]]) -> dict[str, Any]:
    """An alert belongs to the incident that is open then. One that belongs to none is false; a second one is a duplicate."""
    alerts = [utc_ms(e["at"]) or 0 for e in timeline(rule, reads)["events"] if e["type"] == "breached"]
    first: list[int | None] = [None] * len(truth)
    false = duplicates = 0
    for a in alerts:
        i = next((i for i, (start, end, closed) in enumerate(truth) if start <= a and (a < end or (not closed and a == end))), None)
        if i is None:
            false += 1
        elif first[i] is None:
            first[i] = a
        else:
            duplicates += 1
    delays = [None if f is None else (f - t[0]) / 1000 for f, t in zip(first, truth, strict=True)]
    seen = sorted(d for d in delays if d is not None)
    n = len(seen)
    counts = {"readings": len(reads), "alerts": len(alerts), "incidents": len(truth), "detected": n, "missed": len(truth) - n, "false_alerts": false, "duplicates": duplicates}
    return {**counts, "delay_s": delays, "median_delay_s": (seen[(n - 1) // 2] + seen[n // 2]) / 2 if n else None, "max_delay_s": seen[-1] if n else None}


def compare_detection(rule: Mapping[str, Any], path: Path, arms: Mapping[str, Sequence[Any]]) -> dict[str, Any]:
    """path: the full recorded readings. arms: {name: reading times}."""
    if len(path) < 2:
        raise TypeError("path")
    end = utc_ms(path[-1]["at"]) or 0
    truth = _truth(timeline(rule, path)["events"], end)
    out = {name: _arm(rule, _read(path, arms[name], name, end), truth) for name in keys(arms)}
    lead = None
    if len(out) == 2:
        (a, first), (b, second) = out.items()
        lead = {"of": a, "over": b, "per_incident": [None if x is None or y is None else y - x for x, y in zip(first["delay_s"], second["delay_s"], strict=True)]}
    return seal({"schema": "dsi.detection-comparison/1", "rule": rule["id"], "incidents": len(truth), "arms": out, "lead_s": lead})
