"""Seeded synthetic snapshots. The names and values are invented, and the bytes are those of the old generator."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from ..core.canonical import sha256
from .snapshot import CLAIMS, SCHEMA

_M = 2**64 - 1


class Rng:
    """SplitMix64 from a text seed, so that any case can be made again alone.

    `core.prng` has another prefix and draws without a modulo bias. The published digests rest on this one.
    """

    def __init__(self, seed: str) -> None:
        self._s = int(sha256(f"dsi-coverage/1:{seed}")[:16], 16)

    def next(self) -> int:
        self._s = (self._s + 0x9E3779B97F4A7C15) & _M
        z = self._s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M
        return z ^ (z >> 31)

    def int(self, lo: int, hi: int) -> int:
        """The small modulo bias does no harm to test data."""
        return lo + self.next() % (hi - lo + 1)

    def pick(self, items: Sequence[Any]) -> Any:
        return items[self.int(0, len(items) - 1)]

    def shuffle(self, items: Sequence[Any]) -> list[Any]:
        out = list(items)
        for i in range(len(out) - 1, 0, -1):
            j = self.int(0, i)
            out[i], out[j] = out[j], out[i]
        return out


NETWORKS = (
    ("ethereum", "evm"), ("base", "evm"), ("arbitrum-one", "evm"), ("other-evm", "evm"),
    ("bitcoin", "utxo"), ("solana", "solana"), ("tron", "tron"), ("unknown", "unknown"),
)  # fmt: skip
SCENARIOS: tuple[dict[str, Any], ...] = (
    {"id": "today", "networks": ["ethereum", "base", "arbitrum-one"], "families": []},
    {"id": "any-evm", "networks": [], "families": ["evm"]},
    {"id": "evm-bitcoin", "networks": [], "families": ["evm", "utxo"]},
    {"id": "evm-solana", "networks": ["solana"], "families": ["evm"]},
)
QUERY: dict[str, Any] = {"as_of": "2026-01-02T00:00:00Z", "known_by": "2026-01-03T00:00:00Z", "max_age_s": 172800, "scenarios": SCENARIOS}
SOURCE = {"id": "synthetic", "raw_sha256": "0" * 64, "retrieved_at": "2026-01-01T00:00:00Z", "rights": "synthetic"}
_CLASSES = ("native_l1", "native_l1", "native_l2_gas", "stablecoin", "protocol_token", "wrapped", "liquid_staking")


def observed(value: Any) -> dict[str, Any]:
    return {"status": "observed", "value": value}


def row(i: int, **over: Any) -> dict[str, Any]:
    return {
        "asset_id": f"syn:asset-{i}",
        "asset_class": "native_l1",
        "home_network": "ethereum",
        "family": "evm",
        "market_cap": observed("1"),
        "effective_at": "2026-01-01T00:00:00Z",
        "first_known_at": "2026-01-01T00:00:00Z",
        "revision": 1,
        "source_id": "synthetic",
        **over,
    }


def _cap(r: Rng) -> dict[str, Any]:
    forms: tuple[Callable[[], str], ...] = (
        lambda: "0",
        lambda: str(r.int(1, 9)),
        lambda: str(r.int(1, 2**40)),
        lambda: f"{r.int(0, 2**40)}.{r.int(0, 99):02d}",
        lambda: f"{r.int(1, 999)}{'0' * r.int(0, 12)}",
    )
    return observed(r.pick(forms)())


def snapshot(seed: str, n: int, *, missing: int = 0, revisions: int = 0) -> dict[str, Any]:
    """`missing` and `revisions` are chances in percent. The order of the draws is part of the format."""
    r, rows = Rng(seed), []
    for i in range(n):
        home, family = r.pick(NETWORKS)
        kind = r.pick(_CLASSES)
        cap = {"status": "missing", "reason": "not-reported"} if r.int(1, 100) <= missing else _cap(r)
        base = row(i, asset_class=kind, home_network=home, family=family, market_cap=cap)
        if kind in CLAIMS:
            base["represents"] = f"syn:underlying-{i}"
        rows.append(base)
        if r.int(1, 100) <= revisions:
            later = _cap(r)
            rows.append({**base, "market_cap": later, "revision": 2, "first_known_at": r.pick(("2026-01-02T12:00:00Z", "2026-01-04T00:00:00Z"))})
    return {"schema": SCHEMA, "currency": "USD", "sources": [SOURCE], "rows": r.shuffle(rows)}
