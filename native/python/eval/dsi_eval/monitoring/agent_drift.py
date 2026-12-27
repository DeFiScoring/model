"""Watches a running model system for change since it was evaluated.

One part compares identities, where any difference counts. The other compares rates over two windows of observations,
where chance has to be ruled out. It reports a change and what it may invalidate. It names no cause, and quiet is no
proof: see `detectable`, the smallest worsening that a window would have shown.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from typing import Any, NamedTuple

from ..core.canonical import digest, is_digest, order, seal
from ..core.exact import fixed, from_double, round_to
from ..core.stats import wilson
from ..finance.values import get, whole

IDENTITIES = ("model", "corpus", "policy", "runtime", "methodology", "evaluation")  # a part without a digest cannot be watched
Row = Mapping[str, Any]


def identity_drift(evaluated: Any, serving: Any) -> list[dict[str, Any]]:
    out = []
    for part in IDENTITIES:
        a, b = get(evaluated, part), get(serving, part)
        if not is_digest(a) or not is_digest(b):
            out.append({"kind": "identity", "part": part, "change": "unknown"})
        elif a != b:
            out.append({"kind": "identity", "part": part, "change": "changed", "from": a, "to": b})
    return out


class Rate(NamedTuple):
    """Rows count when `of` holds. A row is bad when `field` is false. `margin` is the smallest change worth an alert."""

    field: str
    of: Callable[[Row], bool]
    margin: float


RATES = {
    "provider_failure": Rate("provider_ok", lambda _: True, 0.02),
    "citation_broken": Rate("citations_ok", lambda r: r.get("answered") is True, 0.02),
    "refusal": Rate("answered", lambda r: r.get("provider_ok") is True, 0.05),
    "unsupported_answer": Rate("supported", lambda r: r.get("answered") is True, 0.02),
}
AMOUNTS = {"latency_ms": 0.25, "peak_bytes": 0.2, "tokens": 0.25, "cost_usd": 0.25}
TESTS = len(RATES) + len(AMOUNTS) + 1

_LOGS = [0.0]


def _log_factorial(n: int) -> float:
    while len(_LOGS) <= n:
        _LOGS.append(_LOGS[-1] + math.log(len(_LOGS)))
    return _LOGS[n]


def _log_choose(n: int, k: int) -> float:
    return _log_factorial(n) - _log_factorial(k) - _log_factorial(n - k)


def fisher_worse(b0: int, n0: int, b1: int, n1: int) -> float:
    """Fisher's exact test, one-sided: the chance of at least this many bad rows in the new window if nothing changed."""
    bad, everyone, p = b0 + b1, n0 + n1, 0.0
    for x in range(max(b1, bad - n0), min(bad, n1) + 1):
        p += math.exp(_log_choose(n1, x) + _log_choose(n0, bad - x) - _log_choose(everyone, bad))
    return min(1.0, p)


def _upper_tail(z: float) -> float:
    """Upper tail of the standard normal (Abramowitz and Stegun 26.2.17, error below 7.5e-8)."""
    if z < 0:
        return 1 - _upper_tail(-z)
    t = 1 / (1 + 0.2316419 * z)
    density = math.exp((-z * z) / 2) / math.sqrt(2 * math.pi)
    return density * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))


def rank_worse(a: Sequence[float], b: Sequence[float]) -> float:
    """One-sided rank test with tie correction and normal approximation: is the new window larger?"""
    rows = sorted([(v, 0) for v in a] + [(v, 1) for v in b])
    n, n0, n1, i = len(rows), len(a), len(b), 0
    ranks, ties = 0.0, 0
    while i < n:
        j = i
        while j < n and rows[j][0] == rows[i][0]:
            j += 1
        ties += (j - i) ** 3 - (j - i)
        ranks += sum(new for _, new in rows[i:j]) * (i + 1 + j) / 2
        i = j
    if n < 2:
        return 1.0
    u, variance = ranks - n1 * (n1 + 1) / 2, n0 * n1 / 12 * (n + 1 - ties / (n * (n - 1)))
    return _upper_tail((u - n0 * n1 / 2 - 0.5) / math.sqrt(variance)) if variance > 0 else 1.0


def _chi_tail(x: float, k: int) -> float:
    """Upper tail of the chi-square distribution by Wilson and Hilferty."""
    return 1.0 if x <= 0 else _upper_tail(((x / k) ** (1 / 3) - (1 - 2 / (9 * k))) / math.sqrt(2 / (9 * k)))


def mix_change(a: Sequence[str], b: Sequence[str]) -> tuple[float, float, list[str]]:
    """Did the mix of task kinds change? (p, distance, new kinds). Kinds with too few rows to test are joined into one group."""
    n0, n1, cells, rest = len(a), len(b), [], [0, 0]
    kinds = sorted({*a, *b}, key=order)
    counts = [(a.count(k), b.count(k)) for k in kinds]
    for x, y in counts:
        if (x + y) * min(n0, n1) / (n0 + n1) < 5:
            rest = [rest[0] + x, rest[1] + y]
        else:
            cells.append([x, y])
    if any(rest):
        cells.append(rest)
    stat = distance = 0.0
    for x, y in cells:
        e0, e1 = (x + y) * n0 / (n0 + n1), (x + y) * n1 / (n0 + n1)
        stat = stat + (x - e0) ** 2 / e0 + (y - e1) ** 2 / e1
    for x, y in counts:
        distance += abs(x / n0 - y / n1)
    return _chi_tail(stat, len(cells) - 1) if len(cells) > 1 else 1.0, distance / 2, [k for k, (x, _) in zip(kinds, counts, strict=True) if not x]


def _r4(x: float) -> float:
    return float(fixed(from_double(x), 4))


def _p3(p: float) -> float:
    """Three significant digits, ties up."""
    if p == 0:
        return 0.0
    unit = Fraction(10) ** (Decimal(p).adjusted() - 2)
    return float(round_to(from_double(p) / unit) * unit)


def _median(xs: Sequence[float]) -> float:
    s, n = sorted(xs), len(xs)
    return (s[(n - 1) // 2] + s[n // 2]) / 2


def _detectable(b0: int, n0: int, n1: int, level: float, margin: float) -> float | None:
    """The smallest true rate in the new window that would very likely alert, by the same test."""
    for k in range(n1 + 1):
        if k / n1 - b0 / n0 >= margin and fisher_worse(b0, n0, k, n1) <= level:
            p = k / n1
            while p < 1 and (bounds := wilson(math.floor(p * n1 + 0.5), n1)) and bounds[0] < (k - 0.5) / n1:
                p += 0.005
            return _r4(min(1.0, p))
    return None


class Limits(NamedTuple):
    level: float  # false-alarm chance of one test
    min_rows: int
    max_unseen: float


Outcome = dict[str, Any]


def _rate_test(d: Rate, reference: Sequence[Row], recent: Sequence[Row], q: Limits) -> Outcome:
    a, b = ([r.get(d.field) for r in rows if d.of(r)] for rows in (reference, recent))
    old, new = ([v for v in xs if isinstance(v, bool)] for xs in (a, b))
    if b and 1 - len(new) / len(b) > q.max_unseen:
        return {"status": "not_observed", "rows": [len(a), len(b)]}
    if min(len(old), len(new)) < q.min_rows:
        return {"status": "too_few_rows", "rows": [len(old), len(new)]}
    b0, b1, n0, n1 = old.count(False), new.count(False), len(old), len(new)
    p = fisher_worse(b0, n0, b1, n1)
    status = "worse" if p <= q.level and b1 / n1 - b0 / n0 >= d.margin else "no_change_shown"
    return {"status": status, "rows": [n0, n1], "rate": [_r4(b0 / n0), _r4(b1 / n1)], "p": _p3(p), "detectable": _detectable(b0, n0, n1, q.level, d.margin)}


def _amounts(rows: Sequence[Row], name: str) -> list[float]:
    found = [r.get(name) for r in rows]
    return [v for v in found if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v >= 0]


def _amount_test(name: str, margin: float, reference: Sequence[Row], recent: Sequence[Row], q: Limits) -> Outcome:
    old, new = _amounts(reference, name), _amounts(recent, name)
    rows = [len(old), len(new)]
    if len(old) >= q.min_rows and recent and 1 - len(new) / len(recent) > q.max_unseen:
        return {"status": "not_observed", "rows": rows}
    if min(rows) < q.min_rows:
        return {"status": "too_few_rows", "rows": rows}
    p, before, after = rank_worse(old, new), _median(old), _median(new)
    return {"status": "worse" if p <= q.level and after > before * (1 + margin) else "no_change_shown", "rows": rows, "median": [_r4(before), _r4(after)], "p": _p3(p)}


def _mix_test(reference: Sequence[Row], recent: Sequence[Row], q: Limits) -> Outcome:
    rows = [len(reference), len(recent)]
    if min(rows) < q.min_rows:
        return {"status": "too_few_rows", "rows": rows}
    p, distance, new = mix_change([r["kind"] for r in reference], [r["kind"] for r in recent])
    status = "new_kind" if new else "changed" if p <= q.level and distance >= 0.1 else "no_change_shown"
    return {"status": status, "rows": rows, "p": _p3(p), "distance": _r4(distance), "new_kinds": new}


def agent_drift(
    *, evaluated: Any, serving: Any, reference: Sequence[Row], recent: Sequence[Row], alpha: float = 0.01, min_rows: int = 50, max_unseen: float = 0.05
) -> dict[str, Any]:
    """reference and recent: rows {kind, provider_ok, answered, supported, citations_ok, latency_ms, peak_bytes, tokens, cost_usd}.

    A value that was not observed is null and is counted, never read as good. `alpha` is the false-alarm chance of one
    whole check and is shared over all tests. An alert also needs a change of at least the margin.
    """
    if not 0 < alpha < 1 or not whole(min_rows, 20):
        raise TypeError("options")
    q = Limits(alpha / TESTS, min_rows, max_unseen)
    tests = [{"name": name, **_rate_test(d, reference, recent, q)} for name, d in RATES.items()]
    tests += [{"name": name, **_amount_test(name, margin, reference, recent, q)} for name, margin in AMOUNTS.items()]
    tests.append({"name": "task_mix", **_mix_test(reference, recent, q)})
    identity = identity_drift(evaluated, serving)
    behaviour = [{"kind": "behaviour", "part": t["name"], "change": t["status"]} for t in tests if t["status"] in ("worse", "changed", "not_observed", "new_kind")]
    blind = any(t["status"] == "too_few_rows" for t in tests)
    status = "requalify" if identity else "investigate" if behaviour else "not_enough_data" if blind else "no_change_shown"
    return seal({"schema": "dsi.agent-drift/1", "status": status, "events": identity + behaviour, "tests": tests, "alpha": alpha, "windows": [digest(reference), digest(recent)]})
