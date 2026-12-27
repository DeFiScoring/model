"""Seeded Monte Carlo stress runs, checked against closed-form answers.

The random stream and the counts are those of the old code. The closed forms and the logarithms come from the
C library here and from the JavaScript engine there, so their last digit can differ.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from .sheets import number, positive

KINDS = ("terminal", "touch")
BLOCK = 4096
_M32 = 0xFFFFFFFF
Params = Mapping[str, Any]


def _rotl(x: int, k: int) -> int:
    return ((x << k) | (x >> (32 - k))) & _M32


class Stream:
    """xoshiro128**. The seed is a digest of run seed, stream name and block, so blocks can run in any order."""

    def __init__(self, seed: Any, stream: str, block: int) -> None:
        text = digest({"seed": seed, "stream": stream, "block": block})
        self._a, self._b, self._c, self._d = (int(text[i : i + 8], 16) for i in (0, 8, 16, 24))
        self._spare: float | None = None

    def _next(self) -> int:
        a, b, c, d = self._a, self._b, self._c, self._d
        out = (_rotl((b * 5) & _M32, 7) * 9) & _M32
        shifted = (b << 9) & _M32
        c ^= a
        d ^= b
        self._b, self._a = b ^ c, a ^ d
        self._c, self._d = c ^ shifted, _rotl(d, 11)
        return out

    def uniform(self) -> float:
        """Strictly between 0 and 1."""
        high = (self._next() >> 5) * 67108864
        return (high + (self._next() >> 6) + 0.5) / 9007199254740992

    def normal(self) -> float:
        """Box-Muller. Each second value was made together with the first."""
        if self._spare is not None:
            value, self._spare = self._spare, None
            return value
        radius = math.sqrt(-2 * math.log(self.uniform()))
        angle = 2 * math.pi * self.uniform()
        self._spare = radius * math.sin(angle)
        return radius * math.cos(angle)


def normal_cdf(x: float) -> float:
    """Normal distribution function: a series near zero and a continued fraction in the tails."""
    z = abs(x)
    density = math.exp((-z * z) / 2) / math.sqrt(2 * math.pi)
    if z < 3:
        term = total = z
        n = 1
        while n < 200 and term > 1e-17 * total:
            term *= (z * z) / (2 * n + 1)
            total += term
            n += 1
        upper = 0.5 - density * total
    else:
        tail = 0.0
        for n in range(60, 0, -1):
            tail = n / (z + tail)
        upper = density / (z + tail)
    return 1 - upper if x > 0 else upper


def _terminal(p: Params) -> float:
    drift = p["drift"] - p["vol"] ** 2 / 2
    return normal_cdf((math.log(p["barrier"]) - drift * p["years"]) / (p["vol"] * math.sqrt(p["years"])))


def _touch(p: Params) -> float:
    drift, b, spread = p["drift"] - p["vol"] ** 2 / 2, math.log(p["barrier"]), p["vol"] * math.sqrt(p["years"])
    mirrored = math.exp((2 * drift * b) / p["vol"] ** 2) * normal_cdf((b + drift * p["years"]) / spread)
    return normal_cdf((b - drift * p["years"]) / spread) + mirrored


# The chance that a price with geometric Brownian motion ends below a barrier, or ever touches it.
# Drift and volatility are for one year, the start is 1 and the barrier is below 1.
ANALYTIC: dict[str, Callable[[Params], float]] = {"terminal": _terminal, "touch": _touch}


def interval(hits: int, n: int, z: float = 1.959963984540054) -> dict[str, float]:
    """95% Wilson interval with its half width. It stays sensible when hits are few or zero."""
    p, k = hits / n, 1 + (z * z) / n
    middle = (p + (z * z) / (2 * n)) / k
    half = (z / k) * math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))
    return {"low": max(0, middle - half), "high": min(1, middle + half), "half_width": half}


def _hits(kind: str, p: Params, steps: int, seed: Any, block: int, n: int) -> int:
    """How many of n paths of this block ended below the barrier, or touched it."""
    stream = Stream(seed, kind, block)
    dt = p["years"] / steps
    drift, spread = (p["drift"] - p["vol"] ** 2 / 2) * dt, p["vol"] * math.sqrt(dt)
    barrier, variance = math.log(p["barrier"]), p["vol"] ** 2 * dt
    normal, uniform, exp = stream.normal, stream.uniform, math.exp
    touch, hits = kind == "touch", 0
    for _ in range(n):
        x = 0.0
        for _ in range(steps):
            y = x + drift + spread * normal()
            # The chance of touching the barrier between two steps. Without it the estimate is too low.
            if touch and (y <= barrier or uniform() < exp((-2 * (x - barrier) * (y - barrier)) / variance)):
                hits += 1
                break
            x = y
        else:
            hits += not touch and x <= barrier
    return hits


def _check(kind: Any, params: Any, steps: Any, tolerance: Any) -> None:
    good = kind in KINDS and isinstance(params, Mapping) and all(positive(params.get(k)) for k in ("barrier", "vol", "years"))
    if not good or params["barrier"] >= 1 or not number(params.get("drift")) or not positive(tolerance) or steps < 1:
        fail("usage", "bad_stress")


def simulate(*, kind: str, params: Params, seed: str | int, tolerance: float, steps: int | None = None, max_paths: int = 1 << 20, min_paths: int = 1 << 13) -> dict[str, Any]:
    """Doubles the number of paths until the interval is narrow enough.

    It has converged only if a second run with another seed agrees. It never says so after it reached max_paths.
    """
    steps = (16 if kind == "touch" else 1) if steps is None else steps
    _check(kind, params, steps, tolerance)
    done: dict[tuple[Any, int, int], int] = {}

    def run(with_seed: Any, paths: int) -> int:
        total = 0
        for start in range(0, paths, BLOCK):
            key = (with_seed, start // BLOCK, min(BLOCK, paths - start))
            if key not in done:  # a block gives the same hits each time, so a longer run can use it again
                done[key] = _hits(kind, params, steps, *key)
            total += done[key]
        return total

    history: list[dict[str, Any]] = []
    paths = min_paths
    while True:
        hits = run(seed, paths)
        bounds = interval(hits, paths)
        history.append({"paths": paths, "estimate": hits / paths, "half_width": bounds["half_width"]})
        narrow = bounds["half_width"] <= tolerance
        if narrow or paths * 2 > max_paths:
            break
        paths *= 2
    agree = False
    if narrow:
        check = interval(run(f"{seed}:check", paths), paths)
        agree = check["low"] <= bounds["high"] and bounds["low"] <= check["high"]
    closed_form = ANALYTIC[kind](params)
    return {
        "kind": kind,
        "params": dict(params),
        "seed": seed,
        "steps": steps,
        "paths": paths,
        "estimate": hits / paths,
        **bounds,
        "tolerance": tolerance,
        "converged": narrow and agree,
        "reason": "path_limit" if not narrow else "converged" if agree else "seeds_disagree",
        "analytic": closed_form,
        "analytic_inside": bounds["low"] <= closed_form <= bounds["high"],
        "history": history,
    }


def _plain_sum(values: Sequence[float]) -> float:
    """One after the other. sum() of Python 3.12 corrects rounding and the old code does not."""
    total = 0.0
    for value in values:
        total += value
    return total


def tail_index(losses: Sequence[float], k: int | None = None) -> float | None:
    """Hill estimate from the largest k losses. None with too few of them."""
    k = math.isqrt(len(losses)) if k is None else k
    top = sorted((x for x in losses if x > 0), reverse=True)[: k + 1]
    if len(top) < k + 1 or k < 10:
        return None
    spread = _plain_sum([math.log(x / top[k]) for x in top[:k]])
    return k / spread if spread else math.inf


def mean_loss(losses: Sequence[float]) -> dict[str, Any]:
    """A mean with an interval, only when the tail allows one.

    With a tail index of 2 or less the variance is infinite, so the usual interval is false precision.
    """
    alpha = tail_index(losses)
    if alpha is None or alpha <= 2.5:
        return {"mean": None, "half_width": None, "tail_index": alpha, "status": "too_few_losses" if alpha is None else "unstable_tail"}
    n = len(losses)
    mean = _plain_sum(losses) / n
    deviation = math.sqrt(_plain_sum([(x - mean) ** 2 for x in losses]) / (n - 1))
    return {"mean": mean, "half_width": (1.96 * deviation) / math.sqrt(n), "tail_index": alpha, "status": "ok"}
