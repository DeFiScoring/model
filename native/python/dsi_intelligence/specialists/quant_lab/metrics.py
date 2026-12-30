"""Measures for estimates: error, calibration, cost at a threshold, uncertainty of a difference, and drift."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from itertools import groupby
from operator import itemgetter
from typing import Any

from ...core.errors import fail
from .features import Example, finite_result
from .splits import auc

Json = dict[str, Any]
Probabilities = Mapping[str, float]
_FLOOR = 1e-9


def rounded(v: Any) -> Any:
    """Six decimals. The last digits of a float depend on the machine, and the digest of a result must not."""
    if isinstance(v, bool) or v is None or isinstance(v, int | str):
        return v
    if isinstance(v, float):
        return round(finite_result(v), 6) + 0.0
    if isinstance(v, Mapping):
        return {k: rounded(x) for k, x in v.items()}
    return [rounded(x) for x in v]


def brier(p: Probabilities, y: str) -> float:
    return math.fsum((q - (c == y)) ** 2 for c, q in p.items())


def log_loss(p: Probabilities, y: str) -> float:
    return -math.log(max(p[y], _FLOOR))


def alarm(p: Probabilities, normal: str) -> float:
    return 1.0 - p[normal]


def average_precision(scores: Sequence[float], positive: Sequence[bool]) -> float | None:
    """Area under precision and recall. Better than the ROC area for rare events. Equal scores are one step."""
    total = sum(positive)
    if not total:
        return None
    ranked = sorted(zip(scores, positive, strict=True), key=lambda p: -p[0])
    hits, seen, out, i = 0, 0, 0.0, 0
    while i < len(ranked):
        j, new = i, 0
        while j < len(ranked) and ranked[j][0] == ranked[i][0]:
            new += ranked[j][1]
            j += 1
        hits, seen = hits + new, j
        out += new / total * hits / seen
        i = j
    return out


def reliability(scores: Sequence[float], positive: Sequence[bool], bins: int = 5) -> Json:
    """How far the stated chance is from what happened, in bins of equal width. A bin without cases is left out."""
    groups: dict[int, list[tuple[float, bool]]] = defaultdict(list)
    for s, p in zip(scores, positive, strict=True):
        groups[min(bins - 1, int(s * bins))].append((s, p))
    rows = [{
        "bin": b, "n": len(g), "stated": math.fsum(s for s, _ in g) / len(g), "happened": sum(p for _, p in g) / len(g)} for b, g in sorted(groups.items())]
    return {"error": math.fsum(r["n"] * abs(r["stated"] - r["happened"]) for r in rows) / len(scores), "bins": rows}


def cost_at(scores: Sequence[float], positive: Sequence[bool], threshold: float, costs: Mapping[str, float]) -> Json:
    """An alarm is a score at or above the threshold. Costs are units that the caller states and not money."""
    tp = sum(p and s >= threshold for s, p in zip(scores, positive, strict=True))
    fp = sum(not p and s >= threshold for s, p in zip(scores, positive, strict=True))
    fn = sum(positive) - tp
    return {
        "threshold": threshold, "true_alarms": tp, "false_alarms": fp, "missed": fn, "cost": fp * costs["false_alarm"] + fn * costs["miss"],
        "precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None}


def best_threshold(scores: Sequence[float], positive: Sequence[bool], costs: Mapping[str, float]) -> float:
    """The cheapest threshold on training data. The highest one wins a tie, so nothing is raised without a reason. 1.1 never alarms."""
    if len(scores) != len(positive):
        fail("usage", "bad_alarm_lengths")
    false_cost, miss_cost = costs.get("false_alarm"), costs.get("miss")
    if any(type(v) not in (int, float) or v < 0 or (isinstance(v, float) and not math.isfinite(v)) for v in (false_cost, miss_cost)):
        fail("usage", "bad_alarm_costs")
    ranked, missed = [], 0
    for score, target in zip(scores, positive, strict=True):
        if type(score) not in (float, int) or not 0 <= score <= 1 or type(target) is not bool:
            fail("usage", "bad_alarm_observation")
        ranked.append((score, target))
        missed += target
    ranked.sort(key=itemgetter(0), reverse=True)
    best, price, false = 1.1, 0 * false_cost + missed * miss_cost, 0
    for cut, tied in groupby(ranked, key=itemgetter(0)):
        for _, target in tied:
            missed -= target
            false += not target
        cost = false * false_cost + missed * miss_cost
        if cost < price:
            best, price = cut, cost
    return best


def per_class(pairs: Sequence[tuple[str, str]], classes: Sequence[str]) -> Json:
    """pairs: (predicted, true). A class that never occurs has no recall instead of a zero."""
    out: Json = {}
    for c in classes:
        tp, said, there = sum(p == c == y for p, y in pairs), sum(p == c for p, _ in pairs), sum(y == c for _, y in pairs)
        precision, recall = tp / said if said else None, tp / there if there else None
        f1 = None if not there else 2 * tp / (said + there)
        out[c] = {"n": there, "precision": precision, "recall": recall, "f1": f1}
    return out


def macro_f1(table: Json) -> float | None:
    """Every class counts the same, so a model that names only the usual class does not look good."""
    f = [r["f1"] for r in table.values() if r["f1"] is not None]
    return math.fsum(f) / len(f) if f else None


def interval(differences: Sequence[tuple[str, float]], *, seed: str, rounds: int = 400) -> Json:
    """Mean of a paired difference with a 95% interval. Whole groups are drawn again, because rows of one group are not independent."""
    by: dict[str, list[float]] = defaultdict(list)
    for group, d in differences:
        by[group].append(d)
    groups = [(math.fsum(v), len(v)) for _, v in sorted(by.items())]
    r, means = random.Random(seed), []
    for _ in range(rounds):
        drawn = [groups[r.randrange(len(groups))] for _ in groups]
        means.append(math.fsum(s for s, _ in drawn) / sum(n for _, n in drawn))
    means.sort()
    return {
        "mean": math.fsum(d for _, d in differences) / len(differences), "low": means[int(rounds * 0.025)], "high": means[int(rounds * 0.975) - 1],
        "groups": len(groups)}


def pinball(y: float, q: float, level: float) -> float:
    return max(level * (y - q), (level - 1) * (y - q))


def conformal_width(residuals: Sequence[float], level: float) -> float | None:
    """Half width of an interval that holds `level` of new cases if they are like the calibration rows. None with too few rows."""
    n = len(residuals)
    rank = math.ceil((n + 1) * level)
    return None if rank > n else sorted(map(abs, residuals))[rank - 1]


def drift(train: Sequence[Example], test: Sequence[Example]) -> dict[str, Json]:
    """For each feature the largest distance between both distributions, and the change of the share of gaps."""
    out = {}
    for name in sorted(train[0].x):
        a, b = [[x for e in part if (x := e.x[name]) is not None] for part in (train, test)]
        gaps = [1 - len(v) / len(part) for v, part in ((a, train), (b, test))]
        distance = _distance(a, b) if a and b else None
        # The 0.1% limit of the two-sample test. Rows of one entity depend on each other, so the usual 5% would nearly always fire.
        limit = 1.95 * math.sqrt((len(a) + len(b)) / (len(a) * len(b))) if a and b else None
        moved = distance is not None and limit is not None and distance > limit
        out[name] = {"distance": distance, "limit": limit, "gaps_before": gaps[0], "gaps_now": gaps[1], "moved": moved or abs(gaps[1] - gaps[0]) > 0.2}
    return out


def _distance(a: Sequence[float], b: Sequence[float]) -> float:
    x, y = sorted(a), sorted(b)
    i = j = 0
    most = 0.0
    while i < len(x) and j < len(y):
        v = min(x[i], y[j])
        while i < len(x) and x[i] == v:
            i += 1
        while j < len(y) and y[j] == v:
            j += 1
        most = max(most, abs(i / len(x) - j / len(y)))
    return most


__all__ = [
    "alarm", "auc", "average_precision", "best_threshold", "brier", "conformal_width", "cost_at", "drift", "interval", "log_loss", "macro_f1", "per_class",
    "pinball", "reliability", "rounded"]
