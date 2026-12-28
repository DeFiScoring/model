"""Independent replay of a threshold alert over a whole timeline.

It works on runs of observations instead of one tick at a time, so that it does not share a structure with the
incremental product code that it checks. Rules: a breach is strict, a clear includes the clear level; a dwell needs a
number of consecutive usable ticks and a duration; missing data never changes the alert state; coverage is lost after
a grace period.
"""

from __future__ import annotations

import math
import operator
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.canonical import digest, order
from ..core.exact import exact, is_exact, text
from ..core.times import iso, utc_ms
from ..finance.values import get, known, whole

USABLE = ("observed", "observed_zero", "partial")
Row = dict[str, Any]
Rule = Mapping[str, Any]


def stamp(ms: int) -> str:
    return iso(ms).replace(".000Z", "Z")


def rule_problems(r: Any) -> list[str]:
    out = [] if all(known(r, k) for k in ("id", "subject", "tenant")) else ["identity"]
    direction, trigger, clear = get(r, "direction"), get(r, "trigger"), get(r, "clear")
    if direction not in ("below", "above"):
        out.append("direction")
    if not is_exact(trigger) or not is_exact(clear):
        out.append("levels")
    elif exact(clear) < exact(trigger) if direction == "below" else exact(clear) > exact(trigger):
        out.append("clear_on_wrong_side")
    if not whole(get(r, "grace_s")):
        out.append("grace")
    return out + [f"dwell_{k}" for k in ("breach", "clear") if not all(whole(get(r, "dwell", k, x)) for x in ("ticks", "secs"))]


@dataclass(frozen=True)
class _Tick:
    at: int
    usable: bool
    value: Any


def _ticks(observations: Sequence[Mapping[str, Any]]) -> tuple[list[_Tick], dict[str, int]]:
    """A repeated or older time is ignored and counted."""
    ignored, out = {"duplicate": 0, "out_of_order": 0}, list[_Tick]()
    for o in observations:
        at = utc_ms(get(o, "at"))
        if at is None:
            raise TypeError("observation time")
        if out and at <= out[-1].at:
            ignored["duplicate" if at == out[-1].at else "out_of_order"] += 1
            continue
        # A present value that is not an exact number is a gap, not a zero.
        value = o.get("value")
        out.append(_Tick(at, o.get("status") in USABLE and (value is None or is_exact(value)), value))
    return out, ignored


def _coverage(ticks: Sequence[_Tick], grace_ms: int) -> tuple[list[tuple[str, int, Row]], str]:
    """Each run of unusable ticks, the first tick in it past the grace period, and the state at the end."""
    events: list[tuple[str, int, Row]] = []
    since, lost = None, False
    for t in ticks:
        if t.usable:
            if lost and since is not None:
                events.append(("coverage_restored", t.at, {"since": stamp(since)}))
            since, lost = None, False
            continue
        since = t.at if since is None else since
        if not lost and t.at - since >= grace_ms:
            lost = True
            events.append(("coverage_lost", t.at, {"since": stamp(since)}))
    return events, "ok" if since is None else "lost" if lost else "gap"


def _changes(rule: Rule, seen: Sequence[_Tick]) -> list[tuple[str, int, Row]]:
    """Looks for the next run of usable ticks that all point to the other state and last long enough."""
    trigger, level, below = exact(rule["trigger"]), exact(rule["clear"]), rule["direction"] == "below"
    worse: Callable[[Any, Any], bool] = operator.lt if below else operator.gt

    def toward(v: Any, opened: bool) -> bool:
        """No value means that there is nothing at risk: that is clear and never a breach."""
        if v is None:
            return opened
        return not worse(exact(v), level) if opened else worse(exact(v), trigger)

    events: list[tuple[str, int, Row]] = []
    opened, first, count = False, None, 0
    for t in seen:
        if not toward(t.value, opened):
            first = None
            continue
        first, count = (t, 1) if first is None else (first, count + 1)
        need = rule["dwell"]["clear" if opened else "breach"]
        if count >= need["ticks"] and t.at - first.at >= need["secs"] * 1000:
            events.append(("cleared" if opened else "breached", t.at, {"value": None if t.value is None else text(exact(t.value)), "dwell_since": stamp(first.at)}))
            opened, first = not opened, None
    return events


def timeline(rule: Rule, observations: Sequence[Mapping[str, Any]]) -> Row:
    """observations: {at, value, status} in arrival order. Gives events in time order with stable ids."""
    bad = rule_problems(rule)
    if bad:
        raise TypeError(f"rule: {', '.join(bad)}")
    ticks, ignored = _ticks(observations)
    seen = [t for t in ticks if t.usable]
    lost, coverage = _coverage(ticks, rule["grace_s"] * 1000)
    changes = _changes(rule, seen)
    found = sorted([*lost, *changes], key=lambda e: e[1])  # at one time, coverage comes before a change of state
    events = [{"id": f"{rule['id']}:{kind}:{stamp(at)}", "rule": rule["id"], "type": kind, "at": stamp(at), **detail} for kind, at, detail in found]
    state = "armed" if not changes else changes[-1][0]
    return {"events": events, "state": state, "coverage": coverage, "ignored": ignored, "evaluated": len(seen), "gaps": len(ticks) - len(seen)}


def known_timeline(rule: Rule, readings: Sequence[Mapping[str, Any]], known_by: Any) -> Row:
    """readings: {at, known_at, revision, value, status}. The timeline as it was known then: the newest revision of each time that had arrived."""
    cut, best = utc_ms(known_by), dict[str, Mapping[str, Any]]()
    if cut is None:
        raise TypeError("known_by")
    for r in readings:
        at, learned = utc_ms(get(r, "at")), utc_ms(get(r, "known_at"))
        if at is None or learned is None or learned < at or not whole(get(r, "revision")):
            raise TypeError("reading")
        if learned > cut:
            continue
        old = best.get(r["at"])
        if old and old["revision"] == r["revision"] and digest([old["value"], old["status"]]) != digest([r["value"], r["status"]]):
            raise TypeError("two values for one revision")
        if not old or r["revision"] > old["revision"]:
            best[r["at"]] = r
    return timeline(rule, [best[k] for k in sorted(best, key=order)])


def _arrivals(readings: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted({r["known_at"] for r in readings}, key=order)


def ledger(rule: Rule, readings: Sequence[Mapping[str, Any]]) -> list[Row]:
    """At every time that information arrived: the events that became known, and the earlier ones that it removed.

    Entries are never deleted. A wrong alert gets a `retracted` entry that names it.
    """
    entries: list[Row] = []
    standing: dict[str, Row] = {}
    covered = -math.inf  # newest reading time seen before this arrival
    for known_at in _arrivals(readings):
        now = {e["id"]: e for e in known_timeline(rule, readings, known_at)["events"]}
        arrived = [r for r in readings if r["known_at"] == known_at]
        cause = "revised_reading" if any(r["revision"] > 0 for r in arrived) else "late_reading"
        for name in [n for n in standing if n not in now]:
            e = standing.pop(name)
            entries.append({"entry": "retracted", "known_at": known_at, "event": name, "type": e["type"], "at": e["at"], "of": digest(e), "cause": cause})
        for name, e in now.items():
            if name not in standing or digest(standing[name]) != digest(e):
                kind, late = "amended" if name in standing else "recorded", (utc_ms(e["at"]) or 0) <= covered
                entries.append({"entry": kind, "known_at": known_at, "event": name, "type": e["type"], "at": e["at"], "detail": e, "late": late})
                standing[name] = e
        covered = max(covered, *(utc_ms(r["at"]) or 0 for r in arrived))
    return [{"seq": i, **e} for i, e in enumerate(entries)]


@dataclass(frozen=True)
class _Span:
    """From a breach to its clear."""

    breach: str
    start: int
    clear: str | None = None
    end: float = math.inf

    def about(self, entry: Row) -> bool:
        at = utc_ms(entry["at"]) or 0
        return entry["event"] in (self.breach, self.clear) or (entry["type"].startswith("coverage") and self.start <= at <= self.end)

    def overlaps(self, other: _Span) -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(eq=False)
class _Incident:
    id: str
    last: _Span
    span: _Span | None = None
    entries: list[Row] = field(default_factory=list)


def _spans(events: Sequence[Row]) -> list[_Span]:
    out: list[_Span] = []
    for e in events:
        at = utc_ms(e["at"]) or 0
        if e["type"] == "breached":
            out.append(_Span(e["id"], at))
        elif e["type"] == "cleared":
            out[-1] = _Span(out[-1].breach, out[-1].start, e["id"], at)
    return out


def _match(incidents: list[_Incident], now: Sequence[_Span]) -> None:
    """Finds the incident of every span: first by the same breach, then by overlap, so that a revised start keeps its incident."""
    taken: dict[_Span, _Incident] = {}
    rules: list[Callable[[_Incident, _Span], bool]] = [lambda i, s: (i.span or i.last).breach == s.breach, lambda i, s: i.span is not None and s.overlaps(i.span)]
    for same in rules:
        for s in now:
            if s not in taken:
                free = (i for i in incidents if i not in taken.values() and same(i, s))
                if found := next(free, None):
                    taken[s] = found
    for s in now:
        if s not in taken:
            base = f"incident:{s.breach}"
            again = sum(i.id == base or i.id.startswith(f"{base}#") for i in incidents)
            taken[s] = _Incident(f"{base}#{again + 1}" if again else base, s)
            incidents.append(taken[s])
    for i in incidents:
        i.span = None
    for s, i in taken.items():
        i.span = i.last = s


def incidents(rule: Rule, readings: Sequence[Mapping[str, Any]]) -> list[Row]:
    """Logical incidents over the whole life of the readings. An incident whose span disappears is retracted, not deleted."""
    out: list[_Incident] = []
    entries = ledger(rule, readings)
    for known_at in _arrivals(readings):
        before = [(i, i.span) for i in out]
        _match(out, _spans(known_timeline(rule, readings, known_at)["events"]))
        for e in (x for x in entries if x["known_at"] == known_at):
            owners = [i for i in out if i.span and i.span.about(e)] or [i for i, span in before if span and span.about(e)]
            if owners:
                owners[0].entries.append(e)
    # A span that a late reading split can end with a clear that was first recorded for its neighbour.
    for i in out:
        for event in (i.span.breach, i.span.clear) if i.span else ():
            standing = [e for e in entries if e["event"] == event and e["entry"] != "retracted"]
            if standing and all(e["seq"] != standing[-1]["seq"] for e in i.entries):
                i.entries = sorted([*i.entries, standing[-1]], key=lambda e: e["seq"])
    return [_shown(i) for i in out]


def _shown(i: _Incident) -> Row:
    s = i.span or i.last
    status = "retracted" if i.span is None else "cleared" if i.span.clear else "open"
    return {"id": i.id, "status": status, "opened_at": stamp(s.start), "opened_by": s.breach, "cleared_by": i.span.clear if i.span else None, "entries": i.entries}
