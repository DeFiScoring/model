"""Who has to have rows. Without this, a history that has lost its failed entities looks like a history of good ones.

A cohort lists each entity with the time from which it was eligible, the time at which it ended, and when each of the two became
known. A date uses only what was known then: an end that nobody knew yet removes nobody, and an early row of an entity that was
listed later is not used. The list has to come from another source than the rows. If both leave out the same entity, nothing here
can see it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.jsre import js
from ...core.kit import has_exactly
from ...core.times import utc_ms
from .features import Example, observation_scope, scoped_subject

Json = dict[str, Any]
SCHEMA = "dsi.lab-cohort.v2"
LEGACY = "dsi.lab-cohort.v1"
MEMBER = ("entity", "eligible_from", "eligible_known_at", "ended_at", "ended_known_at", "end_reason")
GAP = ("entity", "from", "to", "reason")
_ENTITY, _REASON = js(r"^[a-z0-9][a-z0-9_.:-]{0,63}$"), js(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True, slots=True)
class Spell:
    """One time in the cohort. An entity that returns has two."""

    start: int
    start_known: int
    end: int | None
    end_known: int | None

    def holds(self, at: int) -> bool:
        """Whether a reader at that time counted the entity in."""
        over = self.end is not None and self.end_known is not None and self.end <= at and self.end_known <= at
        return self.start <= at and self.start_known <= at and not over


@dataclass(frozen=True, slots=True)
class Cohort:
    spells: Mapping[str, tuple[Spell, ...]]
    #: Entity -> (from, to, known_at, reason). `to` is not included.
    gaps: Mapping[str, tuple[tuple[int, int, int, str], ...]]
    digest: str
    names: Mapping[str, str]
    subjects: tuple[tuple[str, tuple[str | None, ...]], ...]

    def outcome_exit(self, identity: str, at: int, cutoff: int, span: int) -> int | None:
        """A later return cannot fill the gap after the spell that issued a decision."""
        spell = next((s for s in reversed(self.spells.get(identity, ())) if s.holds(at)), None)
        if spell is None or spell.end is None or spell.end_known is None or spell.end_known > cutoff or spell.end > at + span:
            return None
        return spell.end

    def coverage_gap(self, identity: str, at: int, cutoff: int, span: int) -> str | None:
        reasons = {why for start, end, known, why in self.gaps.get(identity, ()) if start <= at + span and end > at and known <= cutoff}
        return ",".join(sorted(reasons)) if reasons else None

    def at(self, time: int) -> set[str]:
        return {e for e, spells in self.spells.items() if any(s.holds(time) for s in spells)}

    def ended(self, until: int) -> set[str]:
        """Entities whose last time in the cohort is over, as far as was known at `until`."""
        out = set()
        for entity, spells in self.spells.items():
            last = next((s for s in reversed(spells) if max(s.start, s.start_known) <= until), None)
            if last is not None and last.end is not None and not last.holds(until):
                out.add(entity)
        return out

    def ends_within(self, entity: str, end: int, *, known_at: int) -> bool:
        """Whether the recorded end cuts short the horizon as of the scoring cutoff."""
        last = next((s for s in reversed(self.spells[entity]) if s.start < end and s.start_known <= known_at), None)
        return last is not None and last.end is not None and last.end < end and last.end_known is not None and last.end_known <= known_at

    def why_missing(self, entity: str, at: int, end: int, *, known_at: int) -> str | None:
        """Explain a missing example with facts visible by the scoring cutoff."""
        if self.ends_within(entity, end, known_at=known_at):
            return "ended"
        return next((why for a, b, known, why in self.gaps.get(entity, ()) if a <= at < b and known <= known_at), None)


def _time(v: Any) -> int:
    t = utc_ms(v)
    if t is None:
        fail("usage", "bad_cohort_time")
    return t


def read_cohort(c: Any, *, require_scoped: bool = False) -> Cohort:
    if (not has_exactly(c, ("schema", "members", "gaps")) or c["schema"] not in (SCHEMA, LEGACY)
            or not isinstance(c["members"], list) or not isinstance(c["gaps"], list)):
        fail("usage", "bad_cohort")
    scoped = c["schema"] == SCHEMA
    if require_scoped and not scoped:
        fail("refused", "cohort_scope_required")
    member_fields = (*MEMBER, "scope") if scoped else MEMBER
    gap_fields = (*GAP, "scope", "known_at") if scoped else GAP
    spells: dict[str, list[Spell]] = defaultdict(list)
    names = {}
    subjects = {}

    def identity(row: Mapping[str, Any]) -> str:
        return scoped_subject(row["entity"], observation_scope(row["entity"], row["scope"])) if scoped else row["entity"]
    for m in c["members"]:
        if not has_exactly(m, member_fields) or not isinstance(m["entity"], str) or not _ENTITY.search(m["entity"]):
            fail("usage", "bad_cohort_member")
        last = (m["ended_at"], m["ended_known_at"], m["end_reason"])
        gone = [x for x in last if x is not None]
        if len(gone) not in (0, 3) or (gone and not _REASON.search(str(last[2]))):
            fail("usage", "bad_cohort_member", "an end needs its time, the time at which it was known, and a reason")
        end, end_known = (None, None) if last[0] is None else (_time(last[0]), _time(last[1]))
        s = Spell(_time(m["eligible_from"]), _time(m["eligible_known_at"]), end, end_known)
        if s.end is not None and s.end <= s.start:
            fail("refused", "cohort_end_before_start")
        key = identity(m)
        names[key] = m["entity"]
        if scoped:
            subjects[key] = (m["entity"], observation_scope(m["entity"], m["scope"]))
        spells[key].append(s)
    if not spells:
        fail("usage", "bad_cohort")
    for own in spells.values():
        own.sort(key=lambda s: s.start)
        if any(a.end is None or a.end > b.start for a, b in pairwise(own)):
            fail("refused", "cohort_member_twice")
    gaps: dict[str, list[tuple[int, int, int, str]]] = defaultdict(list)
    for g in c["gaps"]:
        legacy_dated_gap = not scoped and has_exactly(g, (*gap_fields, "known_at"))
        if not (has_exactly(g, gap_fields) or legacy_dated_gap) or identity(g) not in spells or not _REASON.search(str(g["reason"])):
            fail("usage", "bad_cohort_gap")
        start, end = _time(g["from"]), _time(g["to"])
        if start >= end:
            fail("usage", "bad_cohort_gap")
        gaps[identity(g)].append((start, end, _time(g.get("known_at", g["from"])), g["reason"]))
    for own in gaps.values():
        own.sort()
        if any(a[1] > b[0] for a, b in pairwise(own)):
            fail("refused", "overlapping_cohort_gaps")
    return Cohort({e: tuple(s) for e, s in spells.items()}, {e: tuple(g) for e, g in gaps.items()}, digest(c), names, tuple(subjects.values()))


def compare(
    cohort: Cohort, examples: Sequence[Example], entities: set[str], times: Sequence[int], *,
    span: int, until: int, exclusions: Mapping[tuple[str, int], str] | None = None,
) -> tuple[list[Example], Json]:
    """(examples of eligible entities, report). A missing example without a recorded reason ends the run.

    entities: all that have a row. span: the horizon of the label. Dates whose horizon is not over at `until` are not asked for.
    """
    if entities - set(cohort.spells):
        fail("refused", "entity_outside_the_cohort", ", ".join(sorted(entities - set(cohort.spells))[:5]))
    dates = [t for t in sorted(set(times)) if t + span <= until]
    wanted = {(e, t) for t in dates for e in cohort.at(t)}
    kept = [e for e in examples if (e.identity, e.at) in wanted]
    named: Counter[tuple[str, str]] = Counter()
    silent: set[str] = set()
    for entity, t in wanted - {(e.identity, e.at) for e in kept}:
        why = cohort.why_missing(entity, t, t + span, known_at=until)
        if why is None and exclusions is not None:
            why = exclusions.get((entity, t))
        if why is None:
            silent.add(entity)
        else:
            named[entity, why] += 1
    if silent:
        fail("refused", "cohort_entity_without_rows", ", ".join(sorted({cohort.names[e] for e in silent})[:5]))
    return kept, {
        "status": "checked", "cohort_digest": cohort.digest, "entities": len(cohort.spells), "ended": len(cohort.ended(until)), "dates": len(dates),
        "expected": len(wanted), "with_example": len(kept),
        "gaps": [{"entity": cohort.names[e], **({"subject": e} if e != cohort.names[e] else {}), "reason": r, "dates": n}
                 for (e, r), n in sorted(named.items())],
        "not_eligible_then": len(examples) - len(kept),
        "label_cut_short_by_an_end": sum(cohort.ends_within(e.identity, e.at + span, known_at=until) for e in kept)}


UNCHECKED: Json = {"status": "survivorship_unchecked", "reason": "no_cohort_given"}
