"""Seeded cases for the oracle: usual accounts, boundaries, and inputs that are meant to break an engine.

Case number i of a seed depends on the seed and on i alone, so one case can be made again by itself. The inputs
and the expected values go to separate files. The format is in `finance/README.md`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, digest
from ..core.errors import fail
from ..core.prng import Rng
from .oracle import FAMILIES, answer
from .oracle.aave import RULES, SEIZURE_RELEASES
from .oracle.rounding import RAY, U256, WAD

CASE, EXPECTED, RESULT = "dsi.finance-case/1", "dsi.finance-expected/1", "dsi.finance-result/1"
NOW = "2026-01-01T00:00:00Z"
SEEN = {"fresh": "2025-12-31T23:59:00Z", "at_limit": "2025-12-31T23:00:00Z", "stale": "2025-12-31T22:59:59Z", "frozen": "2025-06-01T00:00:00Z"}
Case = dict[str, Any]


def big(g: Rng, low: int, high: int) -> int:
    """Uniform enough in any range; the generator itself stops at 64 bits."""
    span = high - low + 1
    value = 0
    for _ in range(span.bit_length() // 64 + 2):
        value = value << 64 | g.next()
    return low + value % span


def scaled(g: Rng, low_digits: int, high_digits: int) -> int:
    """A number with a random number of digits, so that dust is as common as size."""
    digits = g.int(low_digits, high_digits)
    return big(g, 0 if digits == 0 else 10 ** (digits - 1), 10**digits - 1) if digits else 0


def adversarial(g: Rng, usual: int) -> str:
    """Now and then the usual value becomes an edge."""
    pick = g.int(0, 59)
    return str({0: 0, 1: 1, 2: U256, 3: U256 - 1, 4: 2**255, 5: 2**128, 6: 2**128 - 1}.get(pick, usual))


def _price(g: Rng, usual: int) -> Case:
    kind = g.int(0, 99)
    seen = SEEN["stale" if kind == 0 else "frozen" if kind == 1 else "at_limit" if kind < 12 else "fresh"]
    status = "unavailable" if kind == 2 else "observed"
    value = None if status == "unavailable" else "0" if kind == 3 else str(usual)
    return {"status": status, "value": value, "observed_at": seen, "known_at": "2026-01-01T00:00:01Z" if kind == 4 else NOW}


def _leg(g: Rng, side: str) -> Case:
    decimals = g.pick([0, 2, 6, 8, 18, 18, 27])
    threshold = g.pick([0, 1, 5000, 7800, 8000, 8250, 9500, 10000])
    index = g.pick([RAY, RAY + 1, RAY + RAY // 2, big(g, RAY, 3 * RAY)])
    leg: Case = {"side": side, "scaled_balance": adversarial(g, scaled(g, 0, decimals + 6)), "index_ray": str(index), "decimals": decimals}
    leg["price"] = _price(g, g.pick([1, 10**8, scaled(g, 1, 13) or 1]))
    if side == "collateral":
        leg |= {"enabled_as_collateral": g.int(0, 9) > 0, "liquidation_threshold_bps": threshold, "ltv_bps": max(0, threshold - g.pick([0, 1, 500]))}
    return leg


def _aave(g: Rng) -> Case:
    legs = [_leg(g, "collateral") for _ in range(g.int(0, 4))] + [_leg(g, "debt") for _ in range(g.int(0, 2))]
    return {"release": g.pick(sorted(RULES)), "as_of": NOW, "max_price_age_seconds": 3600, "base_decimals": 8, "legs": g.shuffle(legs)}


def _aave_edge(g: Rng) -> Case:
    """One collateral and one debt whose ratio is at the threshold, or one unit beside it."""
    threshold, decimals = g.pick([1, 7999, 8000, 8250, 10000]), g.pick([0, 6, 8, 18])
    units = scaled(g, 1, 9) or 1
    fresh = {"status": "observed", "observed_at": SEEN["fresh"], "known_at": NOW}
    owed = units * 10**8 * threshold // 10_000 + g.pick([-1, 0, 1])
    collateral = {"side": "collateral", "scaled_balance": str(units * 10**decimals), "index_ray": str(RAY), "decimals": decimals, "price": fresh | {"value": str(10**8)}}
    collateral |= {"enabled_as_collateral": True, "liquidation_threshold_bps": threshold, "ltv_bps": threshold}
    debt = {"side": "debt", "scaled_balance": str(max(0, owed)), "index_ray": str(RAY + g.pick([0, 0, 1])), "decimals": 8, "price": fresh | {"value": str(10**8)}}
    return {"release": g.pick(sorted(RULES)), "as_of": NOW, "max_price_age_seconds": 3600, "base_decimals": 8, "legs": [collateral, debt]}


def _seizure(g: Rng) -> Case:
    c_dec, d_dec = g.pick([6, 8, 18]), g.pick([6, 8, 18])
    held, owed = scaled(g, 1, c_dec + 5) or 1, scaled(g, 1, d_dec + 5) or 1
    c_price, d_price = scaled(g, 5, 12), g.pick([10**8, 99_999_999, scaled(g, 5, 12)])
    collateral = {
        "balance": str(held),
        "price": str(c_price),
        "decimals": c_dec,
        "bonus_bps": g.pick([10_000, 10_100, 10_500, 11_000]),
        "protocol_fee_bps": g.pick([0, 1000, 2000]),
    }
    worth = owed * d_price // 10**d_dec
    return {
        "release": g.pick(SEIZURE_RELEASES[:2]),
        "base_decimals": 8,
        "collateral": collateral,
        "debt": {"balance": str(owed), "price": str(d_price), "decimals": d_dec},
        "total_debt_base": str(worth + g.pick([0, scaled(g, 1, 12)])),
        "health_factor_wad": str(g.pick([WAD, WAD - 1, 95 * 10**16, 95 * 10**16 + 1, big(g, 1, WAD)])),
        "debt_to_cover": adversarial(g, g.pick([owed, owed // 2, scaled(g, 1, d_dec + 5)])),
    }


def _factor(g: Rng) -> int:
    return g.pick([0, WAD, 8 * 10**17, 825 * 10**15, big(g, 0, WAD)])


def _base_price(g: Rng) -> str:
    return g.pick(["100000000", "99999999", "99990000", str(scaled(g, 1, 12)), g.pick(["0", "1", "100000000"])])


def _comet(g: Rng) -> Case:
    assets = []
    for _ in range(g.int(0, 4)):
        decimals = g.pick([6, 8, 18])
        asset = {"balance": adversarial(g, scaled(g, 0, decimals + 6)), "price": adversarial(g, scaled(g, 1, 13)), "scale": str(10**decimals)}
        factors = {k: _factor(g) for k in ("borrow_factor", "liquidate_factor", "liquidation_factor")}
        if g.int(0, 19):  # a market with a borrow factor above the other one cannot exist; a few such cases stay
            factors["borrow_factor"] = min(factors["borrow_factor"], factors["liquidate_factor"])
        assets.append(asset | {k: str(v) for k, v in factors.items()})
    scale = g.pick([10**6, 10**18])
    return {
        "principal": adversarial(g, scaled(g, 0, 14)),
        "borrow_index": str(g.pick([10**15, 10**15 + 1, big(g, 10**15, 3 * 10**15)])),
        "base": {"price": _base_price(g), "scale": str(scale)},
        "assets": assets,
    }


def _curve(g: Rng) -> Case:
    return {"base": str(scaled(g, 0, 10)), "low": str(scaled(g, 1, 10)), "high": str(scaled(g, 1, 12)), "kink": str(g.pick([8 * 10**17, 9 * 10**17, WAD]))}


def _comet_accrue(g: Rng) -> Case:
    supply = scaled(g, 0, 15)
    return {
        "supply_principal": str(supply),
        "borrow_principal": str(g.pick([supply, supply * 8 // 10, big(g, 0, supply), 0])),
        "supply_index": str(big(g, 10**15, 2 * 10**15)),
        "borrow_index": str(big(g, 10**15, 2 * 10**15)),
        "supply_curve": _curve(g),
        "borrow_curve": _curve(g),
        "seconds": g.pick([0, 1, 12, 86_400, 31_536_000]),
    }


def _comet_price(g: Rng) -> Case:
    asset = {"balance": str(scaled(g, 0, 21)), "scale": str(10 ** g.pick([6, 8, 18])), "liquidate_factor": str(_factor(g))}
    return {
        "principal": str(scaled(g, 0, 14)),
        "borrow_index": str(big(g, 10**15, 3 * 10**15)),
        "base": {"price": g.pick(["100000000", "99999999"]), "scale": "1000000"},
        "asset": asset,
    }


def _quote(g: Rng) -> Case:
    asset = {"price": adversarial(g, scaled(g, 1, 13)), "scale": str(10 ** g.pick([6, 8, 18])), "liquidation_factor": str(g.pick([0, WAD, 93 * 10**16, big(g, 0, WAD)]))}
    return {
        "asset": asset,
        "base": {"price": _base_price(g), "scale": g.pick(["1000000", str(WAD)])},
        "storefront_factor": str(g.pick([0, WAD, WAD // 2, WAD * 6 // 10])),
        "amount": adversarial(g, scaled(g, 0, 14)),
    }


def _morpho(g: Rng) -> Case:
    assets = scaled(g, 0, 20)
    shares = g.pick([assets * 10**6, assets * 10**6 * 9 // 10, scaled(g, 0, 26)])
    own = g.pick([shares, big(g, 0, shares), min(shares, 1), 0])
    collateral, lltv = scaled(g, 0, 24), g.pick([g.pick([0, WAD, WAD - 1]), 86 * 10**16, 945 * 10**15, 77 * 10**16, 98 * 10**16])
    debt = own * (assets + 1) // (shares + 10**6) + 1
    edge = debt * WAD // lltv * 10**36 // collateral if lltv and collateral else 10**36
    price = g.pick([0, edge, edge + 1, edge * 3 // 2, edge * 3, edge * 9 // 10, scaled(g, 20, 40)])
    return {
        "borrow_assets": str(assets),
        "borrow_shares": str(shares),
        "shares": str(own),
        "collateral": str(collateral),
        "price": adversarial(g, price),
        "lltv": str(lltv),
        "rate": str(g.pick([0, 1_585_489_599, scaled(g, 1, 11)])),
        "seconds": g.pick([0, 0, 1, 86_400, 31_536_000]),
    }


def _morpho_liquidate(g: Rng) -> Case:
    q = _morpho(g)
    held = int(q["collateral"])
    return q | {"seized": str(g.pick([held, held // 2, held // 10, 1, 0, held + 1]))}


def _morpho_oracle(g: Rng) -> Case:
    def side() -> Case:
        feeds = [
            {"answer": adversarial(g, scaled(g, 1, 20)), "decimals": g.pick([8, 18]), "status": "unavailable" if g.int(0, 49) == 0 else "observed"} for _ in range(g.int(0, 2))
        ]
        vault = g.int(0, 1)
        return {"assets": str(scaled(g, 1, 20) or 1) if vault else "1", "sample": str(10 ** g.int(0, 18)) if vault else "1", "decimals": g.pick([6, 8, 18]), "feeds": feeds}

    return {"base": side(), "quote": side()}


def _decimal(g: Rng, digits: int) -> str:
    whole, places = scaled(g, 0, digits), g.pick([0, 0, 2, 6])
    return f"{whole}.{big(g, 0, 10**places - 1):0{places}d}" if places else str(whole)


def _leverage(g: Rng) -> Case:
    value = _decimal(g, 9)
    return {"collateral_value": value, "debt_value": g.pick([value, "0", _decimal(g, 9), _decimal(g, 7)]), "ltv": g.pick(["0", "0.8", "1", "0.825", "0.9999"])}


def _liquidation_price(g: Rng) -> Case:
    legs = [
        {
            "units": str(scaled(g, 0, 22)),
            "decimals": g.pick([6, 8, 18]),
            "threshold_bps": g.pick([0, 7999, 8000, 10_000]),
            "price": g.pick([_decimal(g, 5), "0", None if g.int(0, 9) == 0 else "1"]),
        }
        for _ in range(g.int(1, 4))
    ]
    return {"legs": legs, "debt_value": _decimal(g, 6)}


def _exposure(g: Rng) -> Case:
    names = ["alpha", "beta", "gamma", "delta", "\u00e9psilon", "\U0001f600", "\uffee"]
    holdings = [{"group": None if g.int(0, 79) == 0 else g.pick(names), "value": None if g.int(0, 79) == 0 else _decimal(g, 8)} for _ in range(g.int(0, 9))]
    return {"holdings": holdings}


def _cascade(g: Rng) -> Case:
    price = g.int(50, 200)
    positions = []
    for _ in range(g.int(1, 6)):
        units, threshold = g.int(1, 500), g.pick(["0.75", "0.8", "0.85", "0"])
        safe = Fraction(units * price) * Fraction(threshold)
        debt = safe * g.int(60, 101) / 100
        positions.append(
            {
                "units": str(units),
                "debt": str(debt if threshold != "0" else g.int(0, 3)),
                "threshold": threshold,
                "bonus": g.pick(["0", "0.05", "0.1"]),
                "close_factor": g.pick(["1", "0.5"]),
            }
        )
    top, depth = price - g.int(0, price // 4), g.pick([1, 20, 400])
    bids = [[str(max(1, top - k * g.int(1, 4))), str(g.int(0, depth))] for k in range(g.int(0, 8))]
    return {
        "price": str(price),
        "shock": g.pick(["0", "0.05", "0.2", "0.4", "1"]),
        "oracle": g.pick(["market", "market", "frozen"]),
        "max_rounds": g.pick([1, 12, 40]),
        "positions": positions,
        "bids": bids,
    }


def _break_even(g: Rng) -> Case:
    q, common = _cascade(g), {"bonus": g.pick(["0", "0.05", "0.1"]), "close_factor": g.pick(["1", "0.5"])}
    positions = [{k: p[k] for k in ("units", "debt", "threshold")} for p in q["positions"]]
    q |= {"positions": positions, "shock": g.pick(["0", "0.05", "0.2", "0.4", "1"]), "oracle": g.pick(["live", "live", "frozen"]), "max_rounds": g.pick([1, 60, 60])}
    return q | common | {"depth_lost": g.pick(["0", "0", "0.5", "1"]), "min_repay": g.pick(["1", "0.01"])}


MAKERS: tuple[tuple[str, Callable[[Rng], Case]], ...] = (
    ("aave.account", _aave),
    ("aave.account", _aave_edge),
    ("aave.seizure", _seizure),
    ("comet.account", _comet),
    ("comet.accrue", _comet_accrue),
    ("comet.first_safe_price", _comet_price),
    ("comet.quote", _quote),
    ("measure.exposure", _exposure),
    ("measure.leverage", _leverage),
    ("measure.liquidation_price", _liquidation_price),
    ("morpho.liquidate", _morpho_liquidate),
    ("morpho.oracle_price", _morpho_oracle),
    ("morpho.position", _morpho),
    ("stress.cascade", _cascade),
    ("stress.break_even_cascade", _break_even),
)
if {family for family, _ in MAKERS} != set(FAMILIES):
    raise RuntimeError("a family of the oracle has no cases")


def case(seed: Any, i: int) -> Case:
    family, make = MAKERS[i % len(MAKERS)]
    value = make(Rng(f"finance-vectors/1:{seed}:{i}"))
    return {"schema": CASE, "id": f"{family}/{i}", "family": family, "input": value, "input_digest": digest(value)}


def cases(seed: Any, count: int) -> Iterator[Case]:
    for i in range(count):
        yield case(seed, i)


def seizure_cases(seed: str, count: int) -> Iterator[Case]:
    """Exercise all published seizure rounding rules without changing the existing vector stream."""
    for i in range(count):
        value = _seizure(Rng(f"finance-seizure-versions/1:{seed}:{i}"))
        release = SEIZURE_RELEASES[i % len(SEIZURE_RELEASES)]
        value["release"] = release
        debt = value["debt"]
        if RULES[release].directed and int(debt["balance"]) * int(debt["price"]) % 10 ** debt["decimals"]:
            value["total_debt_base"] = str(int(value["total_debt_base"]) + 1)
        yield {"schema": CASE, "id": f"aave.seizure/{release}/{i}", "family": "aave.seizure", "input": value, "input_digest": digest(value)}


def expected(row: Case) -> Case:
    return {"schema": EXPECTED, "id": row["id"], "input_digest": row["input_digest"], "output": answer(row["family"], row["input"])}


def write(folder: Path, seed: str, count: int, *, suite: str = "all") -> Case:
    """Writes `cases.jsonl` for the engine and `expected.jsonl` for the judge only. It never writes over a file."""
    if count < 1:
        fail("usage", "invalid_count")
    if suite not in {"all", "seizure-releases"}:
        fail("usage", "invalid_suite")
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / "cases.jsonl", folder / "expected.jsonl"]
    if any(p.exists() for p in paths):
        fail("refused", "file_exists")
    kinds: dict[str, int] = {}
    with paths[0].open("x", encoding="utf-8") as inputs, paths[1].open("x", encoding="utf-8") as outputs:
        for row in seizure_cases(seed, count) if suite == "seizure-releases" else cases(seed, count):
            result = expected(row)
            kinds[result["output"]["status"]] = kinds.get(result["output"]["status"], 0) + 1
            inputs.write(canonical(row) + "\n")
            outputs.write(canonical(result) + "\n")
    return {"seed": seed, "count": count, "outputs": kinds}
