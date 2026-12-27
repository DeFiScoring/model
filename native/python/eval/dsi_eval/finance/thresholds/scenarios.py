"""Small portfolios that each show one rule, for both model versions: exact ties, their neighbours, missing data, late
corrections and a change of method.

Every case is invented. `exact` comes from `reference.py`. A case without it records what the product does, so that two
commits can be compared.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from ...core.canonical import order
from ..point_in_time import as_known
from .check import LIMITS, Product, portfolio
from .reference import PENALTY, base_score, portfolio_pillar

VERSIONS = ("2026.11", "2026.12")
Row = dict[str, Any]


@dataclass(frozen=True)
class Scenario:
    id: str
    what: str
    input: Row
    exact: Callable[[str], int] | None = None


def _portfolio(total: int, tops: Sequence[int | None] | None) -> Row:
    """tops: positions in cents, None for one without a price, or None when the list is missing."""
    tokens = [{"valueFiat": None if c is None else c / 100} for c in tops or ()]
    return {"success": True, "portfolioFiat": total / 100, "activeChains": 1, "totalTokens": len(tokens), "chains": [{"tokens": tokens}]}


def _want(top: int, total: int) -> Callable[[str], int]:
    return lambda model: base_score([50, portfolio_pillar(top, total, 1), 50, 50, 50]) - (50 if PENALTY[model](top, total) else 0)


def _priced(name: str, top: int, total: int, what: str) -> Scenario:
    return Scenario(name, what, {"portfolio": _portfolio(total, [top]), "defiByChain": []}, _want(top, total))


def _lending(health_factor: float | None) -> list[Row]:
    return [{"chain": "c0", "protocols": [{"protocol": "morpho-blue", "hasPosition": True, "healthFactor": health_factor}]}]


_AT_LIMITS = (
    _priced("below-80", 7_999, 10_000, "$79.99 of $100: one cent below the limit"),
    _priced("at-80", 8_000, 10_000, "$80 of $100: on the limit, no penalty"),
    _priced("above-80", 8_001, 10_000, "$80.01 of $100: one cent above; 2026.11 starts later, at 80.05%"),
    _priced("at-80.05", 16_010, 20_000, "$160.10 of $200: 2026.11 rounds the share to three decimals and does not say which way"),
    _priced("above-80.05", 16_011, 20_000, "one cent more"),
    _priced("huge-above-80", 800_000_000_001, 1_000_000_000_000, "one cent above 80% of $10bn"),
)
# What a caller passes when something was not observed.
_MISSING = (
    Scenario("portfolio-not-read", "no portfolio, one lending position", {"portfolio": {"success": False}, "defiByChain": _lending(1.6)}),
    Scenario(
        "positions-not-listed",
        "$100 in total and no list of positions: scored as one position of 100%",
        {"portfolio": _portfolio(10_000, None), "defiByChain": []},
        _want(10_000, 10_000),
    ),
    Scenario(
        "position-without-price",
        "$70 of $100 is priced and one more position has no price: the share ignores it",
        {"portfolio": _portfolio(10_000, [7_000, None]), "defiByChain": []},
        _want(7_000, 10_000),
    ),
    Scenario("debt-without-health-factor", "a Morpho borrower whose health factor could not be read", {"portfolio": _portfolio(10_000, [5_000]), "defiByChain": _lending(None)}),
)


def _reading(value: int, known_at: str, revision: int) -> Row:
    named = {"id": f"r{revision}", "entity": "wallet", "field": "top_cents", "value": value, "unit": "USD-cent"}
    return named | {"as_of": "2026-03-01T00:00:00Z", "known_at": known_at, "source": "synthetic", "revision": revision}


def _corrected() -> list[Scenario]:
    """A price was published, then corrected three days later. A score for the first day may use only the first value."""
    readings, out = [_reading(8_000, "2026-03-01T00:01:00Z", 0), _reading(8_010, "2026-03-04T00:00:00Z", 1)], []
    for name, known_by in (("on-the-day", "2026-03-01T12:00:00Z"), ("after-the-correction", "2026-03-04T12:00:00Z")):
        found = as_known(readings, entity="wallet", field="top_cents", as_of="2026-03-01T12:00:00Z", known_by=known_by)
        top = found["value"] if found else 0
        out.append(_priced(f"revision-{name}", top, 10_000, f"1 March as known at {known_by}: ${top // 100}.{top % 100:02d} of $100"))
    return out


SCENARIOS = (*_AT_LIMITS, *_MISSING, *_corrected())


def run_scenarios(p: Product) -> list[Row]:
    """The product's score for each scenario and version."""
    rows = []
    for s in SCENARIOS:
        for model in VERSIONS:
            r = p.compute_wallet_score(deepcopy(s.input), model=model, now_ms=0)
            want = s.exact(model) if s.exact else None
            rows.append({"id": s.id, "model": model, "score": r["score"], "exact": want, "agrees": None if want is None else r["score"] == want, "coverage": r.get("coverage")})
    return rows


def version_migrations(rows: Sequence[Row]) -> list[Row]:
    """Portfolios whose score depends on the version. A score is comparable only with one of the same version."""
    score = {(r["id"], r["model"]): r["score"] for r in rows}
    names = dict.fromkeys(r["id"] for r in rows)
    return [{"id": n, **{m: score[n, m] for m in VERSIONS}} for n in names if len({score[n, m] for m in VERSIONS}) > 1]


def changed_under_one_version(before: Sequence[Row], after: Sequence[Row]) -> list[Row]:
    """Scores that differ between two commits under one version label: the method changed and its name did not."""
    old = {(r["id"], r["model"]): r["score"] for r in before}
    keyed = [(r, old[r["id"], r["model"]]) for r in after if (r["id"], r["model"]) in old]
    rows = [{"id": r["id"], "model": r["model"], "before": was, "after": r["score"]} for r, was in keyed if was != r["score"]]
    return sorted(rows, key=lambda r: order(r["id"] + r["model"]))


def minimal_ties(p: Product, *, max_cents: int) -> dict[str, Row | None]:
    """The smallest portfolio with a wrong band exactly on each limit, or None up to `max_cents`."""
    out: dict[str, Row | None] = {}
    for limit in LIMITS:
        out[str(limit)] = None
        for total in range(20, max_cents + 1, 20):
            top = total // 20 * (limit // 5)
            got, want = p.pillar_portfolio_health(portfolio(top, total, 1)), portfolio_pillar(top, total, 1)
            if got != want:
                out[str(limit)] = {"top_cents": top, "total_cents": total, "pillar": got, "exact": want}
                break
    return out
