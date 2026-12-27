"""Seeded generator (SplitMix64). The stream depends on the seed text alone, so one case can be made again by itself."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .canonical import sha256

_M = 2**64 - 1


class Rng:
    def __init__(self, seed: Any) -> None:
        self._s = int(sha256(f"dsi-prng/1:{seed}")[:16], 16)

    def next(self) -> int:
        self._s = (self._s + 0x9E3779B97F4A7C15) & _M
        z = self._s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M
        return z ^ (z >> 31)

    def int(self, lo: int, hi: int) -> int:
        """Uniform in [lo, hi], by rejection, so without a modulo bias."""
        span = hi - lo + 1
        if span < 1:
            raise ValueError("empty range")
        if span > _M + 1:
            raise ValueError("range too wide")
        limit = (_M + 1) - ((_M + 1) % span)
        x = self.next()
        while x >= limit:
            x = self.next()
        return lo + x % span

    def pick(self, items: Sequence[Any]) -> Any:
        if not items:
            raise ValueError("pick from empty")
        return items[self.int(0, len(items) - 1)]

    def shuffle(self, items: Sequence[Any]) -> list[Any]:
        out = list(items)
        for i in range(len(out) - 1, 0, -1):
            j = self.int(0, i)
            out[i], out[j] = out[j], out[i]
        return out

    def unit(self) -> float:
        return (self.next() >> 11) / 2**53
