"""Interval estimates and paired comparisons of the gates and the runner."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from .canonical import order
from .prng import Rng

Z95 = 1.959964  # the constant of the website's intel.qualification.v1


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def wilson(k: Any, n: Any, z: float = Z95) -> tuple[float, float] | None:
    """Wilson score interval, or None without a usable denominator."""
    if not (_count(k) and _count(n) and n > 0 and k <= n):
        return None
    p, z2 = k / n, z * z
    d = 1 + z2 / n
    c = (p + z2 / (2 * n)) / d
    h = (z * math.sqrt((p * (1 - p)) / n + z2 / (4 * n * n))) / d
    return (0.0 if k == 0 else max(0.0, c - h), 1.0 if k == n else min(1.0, c + h))


def flawless_n(target: float, z: float = Z95) -> int | None:
    """The smallest number of cases at which a run without an error reaches this lower bound. None when nothing does."""
    if not 0 < target < 1:
        return 1 if target <= 0 else None
    n = max(1, math.floor((z * z * target) / (1 - target)) - 1)
    while (bounds := wilson(n, n, z)) is not None and bounds[0] < target:
        n += 1
    return n


def sign_test(better: Any, worse: Any) -> float:
    """Exact two-sided sign test on the pairs that differ."""
    if not (_count(better) and _count(worse)):
        raise TypeError("sign test needs counts")
    n = better + worse
    tail = sum(math.comb(n, i) for i in range(min(better, worse) + 1))
    return min(1.0, float(Fraction(2 * tail, 2**n)))


def quantile(ordered: Sequence[float], p: float) -> float | None:
    """Nearest rank."""
    return ordered[min(len(ordered), max(1, math.ceil(p * len(ordered)))) - 1] if ordered else None


def cluster_bootstrap_mean(rows: Sequence[Mapping[str, Any]], *, seed: Any, reps: int = 2000, level: float = 0.95, min_families: int = 10) -> dict[str, Any]:
    """Percentile bootstrap of a mean that draws whole families, because siblings share a root cause."""
    if seed is None:
        raise TypeError("bootstrap needs a seed")
    if not (_count(reps) and reps >= 100 and 0 < level < 1 and _count(min_families) and min_families >= 2):
        raise TypeError("invalid bootstrap options")
    by: dict[str, list[float]] = {}
    for r in rows:
        family, value = r.get("family"), r.get("value")
        if not (isinstance(family, str) and family and isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)):
            raise TypeError("bootstrap rows need a family and a finite value")
        c = by.setdefault(family, [0.0, 0])
        c[0] += value
        c[1] += 1
    clusters = [by[k] for k in sorted(by, key=order)]
    n, families = len(rows), len(by)
    total = 0.0
    for c in clusters:  # one after the other: sum() of Python 3.12 corrects rounding, the reference does not
        total += c[0]
    mean = total / n if n else None
    if families < min_families:
        return {"mean": mean, "ci": None, "families": families, "n": n, "reason": "too_few_families"}
    g, means = Rng(f"bootstrap:{seed}"), []
    for _ in range(reps):
        s, m = 0.0, 0.0
        for _ in clusters:
            c = clusters[g.int(0, families - 1)]
            s += c[0]
            m += c[1]
        means.append(s / m)
    means.sort()
    a = (1 - level) / 2
    return {"mean": mean, "ci": [quantile(means, a), quantile(means, 1 - a)], "families": families, "n": n, "reason": None}
