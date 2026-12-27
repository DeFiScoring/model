"""Scores verdicts against the expected ones. The rules were fixed before the first run of each set.

A verdict at tick t speaks about the reading before it, so a stretch [from, to) covers verdicts in (from, to].
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from ...core.stats import wilson
from ...core.times import contract_ms
from ..figures import ordered, rounded
from .tape import TICK, subject_key

SETTLE = 3  # ticks after the start of a label that are not counted
TAIL = 12  # ticks after a label that are not quiet
ABSTAIN = ("unknown", "insufficient_evidence")

Score = dict[str, Any]


def _ms(text: str) -> int:
    ms = contract_ms(text)
    if ms is None:
        raise TypeError("time")
    return ms


def _within(stretch: Mapping[str, Any], subject: str, at: int, tail: int = 0) -> bool:
    return bool(stretch["subject"] == subject and _ms(stretch["from"]) < at <= _ms(stretch["to"]) + tail * TICK)


def _label_row(label: Mapping[str, Any], verdict_at: Callable[[str, int], str | None]) -> Score:
    start, end = _ms(label["from"]), _ms(label["to"])
    accept = label.get("accept", [label["category"]])
    row: Score = {"category": label["category"], "found": False, "latency": None, "ticks": 0, "right": 0, "wrong": 0, "abstained": 0, "missed": 0}
    for at in range(start + TICK, end + 1, TICK):
        verdict = verdict_at(label["subject"], at)
        right = verdict in accept
        if right and not row["found"]:
            row |= {"found": True, "latency": (at - start) // TICK - 1}
        if at <= start + SETTLE * TICK:
            continue
        row["ticks"] += 1
        if right:
            row["right"] += 1
        elif verdict is None or verdict == "none":
            row["missed"] += 1
        else:
            row["abstained" if verdict in ABSTAIN else "wrong"] += 1
    return row


def score_tape(exam: Mapping[str, Any], verdicts: Iterable[Mapping[str, Any]], markets: Sequence[str] = ("market.one", "market.two")) -> Score:
    """verdicts: [{subject, at, category}]. Found: an accepted category at least once inside the label."""
    first: dict[tuple[str, int], str] = {}
    for v in verdicts:  # the first verdict of a tick counts, not a later restatement
        first.setdefault((v["subject"], _ms(v["at"])), v["category"])

    def verdict_at(subject: str, at: int) -> str | None:
        return first.get((subject, at))

    unscored, tolerated = exam.get("unscored", []), exam.get("tolerated", [])
    out: Score = {"labels": [_label_row(label, verdict_at) for label in exam["labels"]], "quiet": 0, "alarms": 0, "abstained": 0, "tolerated": 0, "unheard": 0, "alarm_kinds": []}
    for subject in map(subject_key, markets):
        for at in range(_ms(exam["start"]) + TICK, _ms(exam["end"]) + 1, TICK):
            if any(_within(x, subject, at, TAIL) for x in exam["labels"]) or any(_within(x, subject, at) for x in unscored):
                continue
            out["quiet"] += 1
            verdict = verdict_at(subject, at)
            if verdict is None:
                out["unheard"] += 1
            elif verdict == "none":
                continue
            elif any(_within(x, subject, at, TAIL) and verdict in x["accept"] for x in tolerated):
                out["tolerated"] += 1
            elif verdict in ABSTAIN:
                out["abstained"] += 1
            else:
                out["alarms"] += 1
                out["alarm_kinds"].append(verdict)
    return out


def _rate(k: int, n: int) -> Score:
    bounds = wilson(k, n)
    return {"k": k, "n": n, "rate": rounded(k / n) if n else None, "ci95": [rounded(v) for v in bounds] if bounds else None}


def _family_row(family: str, scores: list[Score]) -> Score:
    labels = [label for s in scores for label in s["labels"]]
    latencies = [label["latency"] for label in labels if label["found"]]
    row: Score = {"family": family, "labels": len(labels), "found": len(latencies), "latency_max": max(latencies, default=None)}
    row |= {k: sum(label[k] for label in labels) for k in ("ticks", "right", "wrong", "abstained", "missed")}
    counts = {"quiet_ticks": "quiet", "alarms": "alarms", "quiet_abstained": "abstained", "tolerated": "tolerated", "unheard": "unheard"}
    row |= {name: sum(s[source] for s in scores) for name, source in counts.items()}
    return row | {"alarm_kinds": ordered(kind for s in scores for kind in s["alarm_kinds"])}


def summarize(families: Iterable[str], rows: Sequence[Mapping[str, Any]], *, tolerance: bool = True, strict_quiet: bool = False) -> Score:
    """rows: [{family, score}]. Tapes of one family are siblings, so intervals count families.

    `tolerance`: this set knows tolerated verdicts. `strict_quiet`: also count quiet families without an abstention, so
    that a classifier that always abstains does not look good there.
    """
    by_family = [_family_row(f, [r["score"] for r in rows if r["family"] == f]) for f in families]
    incident, quiet = [f for f in by_family if f["labels"]], [f for f in by_family if not f["labels"]]

    def add(xs: list[Score], name: str) -> int:
        return sum(f[name] for f in xs)

    out: Score = {
        "families": {"incident": len(incident), "quiet": len(quiet)},
        "incident_families_all_found": _rate(sum(f["found"] == f["labels"] for f in incident), len(incident)),
        "quiet_families_without_alarm": _rate(sum(not f["alarms"] for f in quiet), len(quiet)),
    }
    if strict_quiet:
        out["quiet_families_without_alarm_or_abstention"] = _rate(sum(not f["alarms"] and not f["quiet_abstained"] for f in quiet), len(quiet))
    quiet_ticks = {"n": add(by_family, "quiet_ticks"), "alarms": add(by_family, "alarms"), "abstained": add(by_family, "quiet_abstained")}
    if tolerance:
        quiet_ticks["tolerated"] = add(by_family, "tolerated")
    else:
        by_family = [{k: v for k, v in f.items() if k != "tolerated"} for f in by_family]
    return out | {
        "labels_found": [add(incident, "found"), add(incident, "labels")],
        "settled_ticks": {"n": add(incident, "ticks"), **{k: add(incident, k) for k in ("right", "wrong", "abstained", "missed")}},
        "quiet_ticks": {**quiet_ticks, "unheard": add(by_family, "unheard")},
        "by_family": by_family,
    }
