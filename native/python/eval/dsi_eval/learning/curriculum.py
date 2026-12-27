"""Practice order for a configuration under development, and consolidation of what practice teaches.

Both use development material only and grant nothing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.canonical import seal
from ..core.stats import wilson
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.values import among, in_order, is_number, own, text

Json = dict[str, Any]
OUTCOMES = ("pass", "fail", "abstained", "malformed", "timeout", "error", "missing")
MASTERY = 0.8


@dataclass(frozen=True)
class Stage:
    """A stage opens when its prerequisites are mastered."""

    id: str
    kinds: tuple[str, ...]
    needs: tuple[str, ...] = ()


CURRICULUM = (
    Stage("comprehension", ("comprehension",)),
    Stage("calculation", ("domain-calculation",)),
    Stage("security", ("security",), ("comprehension",)),
    Stage("research", ("protocol-research",), ("comprehension",)),
    Stage("chain", ("chain-reconstruction",), ("calculation",)),
    Stage("repair", ("routine-bug",), ("comprehension", "security")),
    Stage("features", ("multi-file-feature",), ("repair", "calculation")),
)


def _known(attempt: Mapping[str, Any], kinds: Sequence[str]) -> bool:
    return (
        text(attempt.get("family"))
        and among(attempt.get("kind"), kinds)
        and among(attempt.get("outcome"), OUTCOMES)
        and isinstance(attempt.get("mandatory"), bool)
        and isinstance(attempt.get("practised_before"), bool)
    )


def _status(waiting: Sequence[str], broken: bool, bounds: tuple[float, float] | None, mastery: float) -> str:
    if waiting:
        return "locked"
    if broken:
        return "mandatory_failure"
    if bounds is None:
        return "no_fresh_evidence"
    if bounds[0] >= mastery:
        return "mastered"
    return "practise" if bounds[1] < mastery else "more_evidence"


def progression(attempts: Sequence[Mapping[str, Any]], *, mastery: float = MASTERY, stages: Sequence[Stage] = CURRICULUM) -> Json:
    """attempts: [{family, kind, outcome, mandatory, split, practised_before}] of the newest run.

    Only families of which no case was practised count: a repeated case shows memory. An attempt with an unknown field
    stops the calculation. A failed mandatory case blocks mastery. A stage that loses mastery closes every stage that
    needs it.
    """
    if any(a.get("split") != "development" for a in attempts):
        raise TypeError("practice uses development cases only")
    kinds = [k for s in stages for k in s.kinds]
    if not all(_known(a, kinds) for a in attempts):
        raise TypeError("attempt with a missing or unknown field")
    practised = {a["family"] for a in attempts if a["practised_before"]}
    by_id = {s.id: s for s in reversed(stages)}
    judged: dict[str, Json] = {}
    visiting: set[str] = set()

    def judge(name: str) -> Json:
        if name in judged:
            return judged[name]
        stage = by_id.get(name)
        if stage is None or name in visiting:
            raise TypeError(f"curriculum:{name}")
        visiting.add(name)
        waiting = [n for n in stage.needs if judge(n)["status"] != "mastered"]
        mine = [a for a in attempts if a["kind"] in stage.kinds]
        fresh = [a for a in mine if a["family"] not in practised]
        families: dict[str, bool] = {}
        for a in fresh:
            families[a["family"]] = families.get(a["family"], True) and a["outcome"] == "pass"
        passed = sum(families.values())
        broken = any(a["mandatory"] and a["outcome"] != "pass" for a in mine)
        judged[name] = {
            "stage": name,
            "status": _status(waiting, broken, wilson(passed, len(families)), mastery),
            "waiting_for": waiting,
            "fresh_families": len(families),
            "passed": passed,
            "practised_cases_ignored": len(mine) - len(fresh),
        }
        visiting.discard(name)
        return judged[name]

    return seal({"schema": "dsi.curriculum-progress/1", "mastery": mastery, "stages": [judge(s.id) for s in stages], "grants": "nothing"})


def _excluded(e: Mapping[str, Any], now: int) -> str | None:
    if e.get("split") != "development" or e.get("origin") != "development" or e.get("evaluation_family") is not None:
        return "evaluation_lineage"
    if own(e, "revoked_at") is not None:  # an experience that does not say is treated as revoked
        return "revoked"
    if e.get("outcome") != "verified":
        return "not_verified"
    author, verifier = e.get("author"), e.get("verified_by")
    if not is_identity(author) or not is_identity(verifier) or verifier == author:
        return "not_independently_verified"
    expires = utc_ms(e.get("expires_at"))
    if expires is None or expires <= now:
        return "expired"
    return None if all(text(e.get(k)) for k in ("topic", "finding", "root_cause")) else "incomplete"


def consolidate(experiences: Sequence[Mapping[str, Any]], *, now: Any, min_support: int = 2) -> Json:
    """Turns task experiences into lessons.

    A lesson needs the same finding from at least two independent root causes, each verified by someone other than its
    author. Conflicting findings give no lesson. Revoking an experience removes its support, and a lesson without
    enough support disappears.
    """
    at = utc_ms(now)
    if at is None or not is_number(min_support) or min_support < 2:
        raise TypeError("consolidation options")
    if len({e["id"] for e in experiences}) != len(experiences):
        raise TypeError("duplicate experience")
    excluded: dict[str, str] = {}
    topics: dict[str, dict[str, list[Mapping[str, Any]]]] = {}
    for e in experiences:
        if why := _excluded(e, at):
            excluded[e["id"]] = why
        else:
            topics.setdefault(e["topic"], {}).setdefault(e["finding"], []).append(e)
    lessons, conflicts, pending = [], [], []
    for topic in in_order(topics):
        findings = topics[topic]
        if len(findings) > 1:
            conflicts.append({"topic": topic, "findings": in_order(findings)})
            continue
        [(finding, support)] = findings.items()
        causes = len({x["root_cause"] for x in support})
        row = {"topic": topic, "finding": finding, "independent_causes": causes, "support": in_order(x["id"] for x in support)}
        if causes >= min_support:
            lessons.append({**row, "status": "proposed_for_review"})
        else:
            pending.append(row)
    return seal({"schema": "dsi.consolidation/1", "at": now, "lessons": lessons, "conflicts": conflicts, "pending": pending, "excluded": excluded})
