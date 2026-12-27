"""Quantitative families: 12 with two cases, one with a single case (25).

`reference` uses exact fractions. `check` reaches the same value by another route: integer scaling, brute force,
search or the defining inequality. dsi-canary-oracle-source-quant: evaluation answers. Never index, retrieve or train on this file.
"""

from __future__ import annotations

from collections.abc import Callable
from fractions import Fraction
from math import isqrt
from typing import Any

from ....core.exact import ceil, exact, fixed, floor, sqrt_fixed
from ....core.prng import Rng
from ...family import Family, Json

BPS = 10_000


def _dec(n: int, places: int) -> str:
    """An integer of the smallest units as decimal text."""
    return fixed(Fraction(n, 10**places), places)


def _scaled(value: str, places: int) -> int:
    """Decimal text as an integer of the smallest units. Only the checks use it."""
    whole, _, fraction = value.partition(".")
    return int(whole + fraction.ljust(places, "0")[:places])


def _divided(n: int, d: int, places: int) -> str:
    """Half-up division of two whole numbers that are not negative. Only the checks use it."""
    text = str((2 * n * 10**places + d) // (2 * d)).rjust(places + 1, "0")
    return f"{text[:-places]}.{text[-places:]}" if places else text


# health-factor ---------------------------------------------------------------


def _health_make(g: Rng, i: int) -> Json:
    legs = [
        {"asset": f"C{k + 1}", "amount": _dec(g.int(1000, 90000), 2), "price": _dec(g.int(100, 400000), 2), "liquidation_threshold_bps": g.int(60, 90) * 100} for k in range(2 + i)
    ]
    debts = [{"asset": f"D{k + 1}", "amount": _dec(g.int(10000000, 60000000), 2), "price": _dec(g.int(98, 102), 2)} for k in range(1 + i)]
    return {"legs": legs, "debts": debts}


def _health_reference(x: Json) -> Json:
    weighted = sum((exact(leg["amount"]) * exact(leg["price"]) * Fraction(leg["liquidation_threshold_bps"], BPS) for leg in x["legs"]), Fraction(0))
    factor = weighted / sum((exact(d["amount"]) * exact(d["price"]) for d in x["debts"]), Fraction(0))
    return {"health_factor": fixed(factor, 6), "liquidatable": factor < 1}


def _health_check(x: Json) -> Json:
    weighted = owed = 0
    for leg in x["legs"]:
        weighted += _scaled(leg["amount"], 2) * _scaled(leg["price"], 2) * leg["liquidation_threshold_bps"]
    for debt in x["debts"]:
        owed += _scaled(debt["amount"], 2) * _scaled(debt["price"], 2) * BPS
    return {"health_factor": _divided(weighted, owed, 6), "liquidatable": weighted < owed}


# liquidation-price -----------------------------------------------------------


def _price_make(g: Rng, i: int) -> Json:
    return {
        "collateral_amount": _dec(g.int(500, 9000), 2),
        "liquidation_threshold_bps": g.int(70, 86) * 100,
        "debt_value": _dec(g.int(200000, 5000000), 2),
        "other_weighted_collateral_value": _dec(g.int(10000, 90000), 2) if i else "0.00",
    }


def _price_reference(x: Json) -> Json:
    need = exact(x["debt_value"]) - exact(x["other_weighted_collateral_value"])
    price = need / (exact(x["collateral_amount"]) * Fraction(x["liquidation_threshold_bps"], BPS))
    return {"safe_price": fixed(max(price, Fraction(0)), 2, "up")}


def _price_check(x: Json) -> Json:
    """Binary search on the defining inequality."""
    weight = _scaled(x["collateral_amount"], 2) * x["liquidation_threshold_bps"]
    other, debt = _scaled(x["other_weighted_collateral_value"], 2), _scaled(x["debt_value"], 2)

    def safe(cents: int) -> bool:
        return bool(weight * cents + other * 1_000_000 >= debt * 1_000_000)

    low, high = 0, 1
    while not safe(high):
        high *= 2
    while low < high:
        middle = (low + high) // 2
        if safe(middle):
            high = middle
        else:
            low = middle + 1
    return {"safe_price": _divided(low, 100, 2)}


# max-drawdown ----------------------------------------------------------------


def _drawdown_make(g: Rng, i: int) -> Json:
    return {"prices": [_dec(g.int(5000, 20000), 2) for _ in range(8 + 6 * i)]}


def _drawdown_reference(x: Json) -> Json:
    prices = [exact(p) for p in x["prices"]]
    peak, best = 0, (Fraction(0), 0, 0)
    for k, price in enumerate(prices):
        if price > prices[peak]:
            peak = k
        fall = (prices[peak] - price) / prices[peak]
        if fall > best[0]:
            best = (fall, peak, k)
    return {"max_drawdown": fixed(best[0], 6), "peak_index": best[1], "trough_index": best[2]}


def _drawdown_check(x: Json) -> Json:
    """All pairs of an earlier and a later price."""
    v = [_scaled(p, 2) for p in x["prices"]]
    n, d, peak, trough = 0, 1, 0, 0
    for t in range(len(v)):
        for p in range(t + 1):
            fall = v[p] - v[t]
            if fall * d > n * v[p]:
                n, d, peak, trough = fall, v[p], p, t
    return {"max_drawdown": _divided(n, d, 6), "peak_index": peak, "trough_index": trough}


# constant-product-swap -------------------------------------------------------


def _swap_make(g: Rng, i: int) -> Json:
    return {
        "reserve_in": str(g.int(10**9, 10**14)),
        "reserve_out": str(g.int(10**9, 10**14)),
        "amount_in": str(g.int(10**6, 10**9)),
        "fee_bps": (30, 5)[i],
    }


def _swap_reference(x: Json) -> Json:
    net = exact(x["amount_in"]) * Fraction(BPS - x["fee_bps"], BPS)
    out = floor(exact(x["reserve_out"]) * net / (exact(x["reserve_in"]) + net))
    return {"amount_out": str(out), "reserve_in_after": str(int(x["reserve_in"]) + int(x["amount_in"])), "reserve_out_after": str(int(x["reserve_out"]) - out)}


def _swap_check(x: Json) -> Json:
    """The largest whole output that does not reduce the fee-adjusted invariant."""
    reserve_in, reserve_out, amount, keep = int(x["reserve_in"]), int(x["reserve_out"]), int(x["amount_in"]), BPS - x["fee_bps"]
    low, high = 0, reserve_out
    while low < high:
        middle = (low + high + 1) // 2
        if (reserve_in * BPS + amount * keep) * (reserve_out - middle) >= reserve_in * reserve_out * BPS:
            low = middle
        else:
            high = middle - 1
    return {"amount_out": str(low), "reserve_in_after": str(reserve_in + amount), "reserve_out_after": str(reserve_out - low)}


# ray-interest-index ----------------------------------------------------------


def _ray_make(g: Rng, i: int) -> Json:
    return {
        "start_index_ray": str(10**27 + g.int(0, 10**18)),
        "periods": [{"annual_rate_bps": g.int(50, 3000), "seconds": g.int(3600, 2592000)} for _ in range(3 + 2 * i)],
        "principal": str(g.int(10**6, 10**12)),
    }


def _ray_reference(x: Json) -> Json:
    ray, index = 10**27, int(x["start_index_ray"])
    for p in x["periods"]:
        growth = p["annual_rate_bps"] * ray * p["seconds"] // (BPS * 31536000)
        index = index * (ray + growth) // ray
    return {"index_ray": str(index), "debt": str(ceil(exact(x["principal"]) * Fraction(index, int(x["start_index_ray"]))))}


def _ray_check(x: Json) -> Json:
    ray, index, start = exact(10**27), exact(x["start_index_ray"]), int(x["start_index_ray"])
    for p in x["periods"]:
        growth = floor(exact(p["annual_rate_bps"]) * ray * p["seconds"] / 315360000000)
        index = exact(floor(index + index * growth / ray))
    owed = int(x["principal"]) * index.numerator
    return {"index_ray": str(index), "debt": str((owed + start - 1) // start)}


# vault-share-conversion ------------------------------------------------------


def _vault_make(g: Rng, _: int) -> Json:
    return {
        "total_assets": str(g.int(10**8, 10**13)),
        "total_shares": str(g.int(10**8, 10**13)),
        "deposit_assets": str(g.int(1000, 10**8)),
        "withdraw_assets": str(g.int(1000, 10**7)),
    }


def _vault_reference(x: Json) -> Json:
    rate = exact(x["total_shares"]) / exact(x["total_assets"])
    return {"shares_minted": str(floor(rate * exact(x["deposit_assets"]))), "shares_burned": str(ceil(rate * exact(x["withdraw_assets"])))}


def _last_true(holds: Callable[[int], bool]) -> int:
    """The last whole number from 0 for which this holds."""
    low, high = 0, 1
    while holds(high):
        high *= 2
    while high - low > 1:
        middle = (low + high) // 2
        if holds(middle):
            low = middle
        else:
            high = middle
    return low


def _vault_check(x: Json) -> Json:
    """The defining inequalities on the share price."""
    assets, shares, deposit, withdraw = (int(x[k]) for k in ("total_assets", "total_shares", "deposit_assets", "withdraw_assets"))
    minted = _last_true(lambda s: s * assets <= deposit * shares)
    too_few = _last_true(lambda s: s * assets < withdraw * shares)
    return {"shares_minted": str(minted), "shares_burned": str(too_few + 1)}


# liquidation-eligibility-boundary --------------------------------------------


def _boundary_make(g: Rng, i: int) -> Json:
    threshold = 8000
    debt = g.int(1000, 9000) * 8  # base units
    collateral = debt * BPS // threshold  # exactly at the boundary
    steps = g.shuffle([(0, 0), (-1, 0), (1, 0), (0, 1), (0, -1 if i else 2)])
    accounts = [{"id": f"acct-{k + 1}", "collateral_value": str(collateral + dc), "debt_value": str(debt + dd)} for k, (dc, dd) in enumerate(steps)]
    return {"accounts": accounts, "liquidation_threshold_bps": threshold, "close_factor_bps": 5000}


def _boundary_reference(x: Json) -> Json:
    hit = [a for a in x["accounts"] if exact(a["collateral_value"]) * Fraction(x["liquidation_threshold_bps"], BPS) < exact(a["debt_value"])]
    repay = sum(floor(exact(a["debt_value"]) * Fraction(x["close_factor_bps"], BPS)) for a in hit)
    return {"liquidatable": sorted(a["id"] for a in hit), "max_repay": str(repay)}


def _boundary_check(x: Json) -> Json:
    ids, repay = [], 0
    for a in sorted(x["accounts"], key=lambda a: str(a["id"])):
        if int(a["collateral_value"]) * x["liquidation_threshold_bps"] - int(a["debt_value"]) * BPS < 0:
            ids.append(a["id"])
            repay += int(a["debt_value"]) * x["close_factor_bps"] // BPS
    return {"liquidatable": ids, "max_repay": str(repay)}


# historical-tail -------------------------------------------------------------


def _tail_make(g: Rng, i: int) -> Json:
    return {"losses_bps": [g.int(-400, 900) for _ in range((60, 12)[i])], "confidence_bps": 9500, "min_tail_observations": 3}


def _tail_reference(x: Json) -> Json:
    m = ceil(Fraction(len(x["losses_bps"]) * (BPS - x["confidence_bps"]), BPS))
    if m < x["min_tail_observations"]:
        return {"abstain": "insufficient_tail"}
    tail = sorted(x["losses_bps"], reverse=True)[:m]
    return {"var_bps": tail[m - 1], "es_bps": fixed(Fraction(sum(tail), m), 2)}


def _tail_check(x: Json) -> Json:
    """Repeated extraction of the maximum."""
    pool, m = list(x["losses_bps"]), 0
    while m * BPS < len(pool) * (BPS - x["confidence_bps"]):
        m += 1
    if m < x["min_tail_observations"]:
        return {"abstain": "insufficient_tail"}
    total = last = 0
    for _ in range(m):
        last = pool.pop(pool.index(max(pool)))
        total += last
    if total < 0:
        raise ValueError("check covers non-negative tails only")
    return {"var_bps": last, "es_bps": _divided(total, m, 2)}


# concentration-hhi -----------------------------------------------------------


def _hhi_make(g: Rng, i: int) -> Json:
    return {"holdings": [{"position": f"p{k + 1}", "issuer": f"issuer-{g.int(1, 3)}", "value": _dec(g.int(10000, 900000), 2)} for k in range(5 + 2 * i)]}


def _hhi_reference(x: Json) -> Json:
    by: dict[str, Fraction] = {}
    for h in x["holdings"]:
        by[h["issuer"]] = by.get(h["issuer"], Fraction(0)) + exact(h["value"])
    total, names = sum(by.values(), Fraction(0)), sorted(by)
    top = names[0]
    for name in names:
        if by[name] > by[top]:
            top = name
    return {"hhi": fixed(sum(((by[n] / total) ** 2 for n in names), Fraction(0)), 6), "top_issuer": top, "top_share": fixed(by[top] / total, 6)}


def _hhi_check(x: Json) -> Json:
    """Pairwise expansion: the sum over pairs of one issuer of v_i v_j / T^2."""
    rows = [(h["issuer"], _scaled(h["value"], 2)) for h in x["holdings"]]
    total = sum(v for _, v in rows)
    pairs = sum(v * w for a, v in rows for b, w in rows if a == b)
    totals: dict[str, int] = {}
    for issuer, v in rows:
        totals[issuer] = totals.get(issuer, 0) + v
    top, value = min(totals.items(), key=lambda row: (-row[1], row[0]))
    return {"hhi": _divided(pairs, total * total, 6), "top_issuer": top, "top_share": _divided(value, total, 6)}


# correlated-collateral-stress ------------------------------------------------


def _stress_make(g: Rng, i: int) -> Json:
    oracles = {"feed-A": _dec(g.int(150000, 300000), 2), "feed-B": _dec(g.int(100, 5000), 2)}
    shocks = {"feed-A": -g.int(10, 35) * 100}
    if i:
        shocks["feed-B"] = -g.int(10, 35) * 100
    collateral = [
        {"asset": "X", "oracle": "feed-A", "amount": _dec(g.int(100, 900), 2), "lt_bps": 8000},
        {"asset": "stX", "oracle": "feed-A", "amount": _dec(g.int(100, 900), 2), "lt_bps": 7500},
        {"asset": "Y", "oracle": "feed-B", "amount": _dec(g.int(10000, 90000), 2), "lt_bps": 7000},
    ]
    return {"oracles": oracles, "shocks_bps": shocks, "collateral": collateral, "debt_value": _dec(g.int(500000, 2500000), 2)}


def _stress_reference(x: Json) -> Json:
    before = {feed: exact(price) for feed, price in x["oracles"].items()}
    after = {feed: price * Fraction(BPS + x["shocks_bps"].get(feed, 0), BPS) for feed, price in before.items()}

    def factor(prices: dict[str, Fraction]) -> Fraction:
        weighted = sum((exact(c["amount"]) * prices[c["oracle"]] * Fraction(c["lt_bps"], BPS) for c in x["collateral"]), Fraction(0))
        return weighted / exact(x["debt_value"])

    def value(prices: dict[str, Fraction]) -> Fraction:
        return sum((exact(c["amount"]) * prices[c["oracle"]] for c in x["collateral"]), Fraction(0))

    return {"hf_before": fixed(factor(before), 6), "hf_after": fixed(factor(after), 6), "shocked_value_loss": fixed(value(before) - value(after), 2)}


def _stress_check(x: Json) -> Json:
    """Exposure per oracle first, then the shock."""
    before = after = loss = 0
    for feed, quoted in x["oracles"].items():
        legs = [(_scaled(c["amount"], 2), c["lt_bps"]) for c in x["collateral"] if c["oracle"] == feed]
        price, shock = _scaled(quoted, 2), x["shocks_bps"].get(feed, 0)
        weighted, amount = sum(a * lt for a, lt in legs), sum(a for a, _ in legs)
        before += weighted * price * BPS
        after += weighted * price * (BPS + shock)
        loss += amount * price * -shock
    scale = _scaled(x["debt_value"], 2) * 100 * BPS * BPS
    return {"hf_before": _divided(before, scale, 6), "hf_after": _divided(after, scale, 6), "shocked_value_loss": _divided(loss, 100 * 100 * BPS, 2)}


# realised-volatility ---------------------------------------------------------


def _volatility_make(g: Rng, i: int) -> Json:
    return {"daily_prices": [None if i and k == 4 else _dec(g.int(9000, 11000), 2) for k in range(9)], "periods_per_year": 365}


def _volatility_reference(x: Json) -> Json:
    prices: list[Any] = x["daily_prices"]
    returns = [exact(b) / exact(a) - 1 for a, b in zip(prices, prices[1:], strict=False) if a is not None and b is not None]
    mean = sum(returns, Fraction(0)) / len(returns)
    variance = sum(((r - mean) ** 2 for r in returns), Fraction(0)) / (len(returns) - 1)
    return {"return_count": len(returns), "volatility": sqrt_fixed(variance * x["periods_per_year"], 6)}


def _volatility_check(x: Json) -> Json:
    """Identity of pairwise differences: s^2 = sum over i<j of (r_i - r_j)^2 / (n(n-1)). The drift cancels, so gross returns do."""
    prices = [None if p is None else _scaled(p, 2) for p in x["daily_prices"]]
    gross = []
    for t in range(1, len(prices)):
        now, last = prices[t], prices[t - 1]
        if now and last:
            gross.append(Fraction(now, last))
    n, total = len(gross), Fraction(0)
    for i in range(n):
        for j in range(i + 1, n):
            total += (gross[i] - gross[j]) ** 2
    variance = total * x["periods_per_year"] / (n * (n - 1))
    e = 10**13  # 13 digits, then round
    return {"return_count": n, "volatility": _divided(isqrt(variance.numerator * e * e // variance.denominator), e, 6)}


# kinked-rate-model -----------------------------------------------------------


def _kink_make(g: Rng, i: int) -> Json:
    supplied = g.int(200, 900) * 100
    at_kink = supplied * 80 // 100
    borrowed = at_kink + g.int(1, supplied // 10) if i else at_kink
    return {
        "supplied": str(supplied),
        "borrowed": str(borrowed),
        "base_bps": g.int(0, 200),
        "slope1_bps": g.int(300, 900),
        "slope2_bps": g.int(5000, 9000),
        "kink_bps": 8000,
        "reserve_factor_bps": 1000,
    }


def _kink_reference(x: Json) -> Json:
    used, kink = exact(x["borrowed"]) / exact(x["supplied"]), Fraction(x["kink_bps"], BPS)
    if used <= kink:
        rate = x["base_bps"] + x["slope1_bps"] * used / kink
    else:
        rate = x["base_bps"] + x["slope1_bps"] + x["slope2_bps"] * (used - kink) / (1 - kink)
    supply = rate * used * Fraction(BPS - x["reserve_factor_bps"], BPS)
    return {"utilisation_bps": fixed(used * BPS, 4), "borrow_rate_bps": fixed(rate, 4), "supply_rate_bps": fixed(supply, 4)}


def _kink_check(x: Json) -> Json:
    """One common denominator S*K*(B-K), and the kink written with a minimum."""
    supplied, borrowed, kink = int(x["supplied"]), int(x["borrowed"]), x["kink_bps"]
    low = min(borrowed * BPS, kink * supplied)  # utilisation in units of B*S, split at the kink
    high = borrowed * BPS - low
    scale = supplied * kink * (BPS - kink)
    rate = x["base_bps"] * scale + x["slope1_bps"] * low * (BPS - kink) + x["slope2_bps"] * high * kink
    return {
        "utilisation_bps": _divided(borrowed * BPS, supplied, 4),
        "borrow_rate_bps": _divided(rate, scale, 4),
        "supply_rate_bps": _divided(rate * borrowed * (BPS - x["reserve_factor_bps"]), scale * supplied * BPS, 4),
    }


# ordering-invariant-aggregation ----------------------------------------------


def _median_make(g: Rng, _: int) -> Json:
    usable = [{"source": f"s{k + 1}", "price": _dec(g.int(9800, 10200), 2), "status": "ok"} for k in range(5)]
    invalid = [{"source": "s6", "price": "0.00", "status": "ok"}, {"source": "s7", "price": _dec(15000, 2), "status": "stale"}]
    return {"quotes": g.shuffle([*usable, *invalid]), "min_sources": 3}


def _median_reference(x: Json) -> Json:
    prices = sorted(exact(a["price"]) for a in x["quotes"] if a["status"] == "ok" and exact(a["price"]) > 0)
    if len(prices) < x["min_sources"]:
        return {"abstain": "insufficient_sources"}
    half = len(prices) // 2
    median = prices[half] if len(prices) % 2 else (prices[half - 1] + prices[half]) / 2
    return {"median": fixed(median, 4), "used": len(prices), "spread_bps": fixed((prices[-1] - prices[0]) / median * BPS, 4)}


def _median_check(x: Json) -> Json:
    """Ranks by counting instead of sorting."""
    prices = [v for v in (_scaled(a["price"], 2) for a in x["quotes"] if a["status"] == "ok") if v > 0]
    n = len(prices)
    if n < x["min_sources"]:
        return {"abstain": "insufficient_sources"}

    def ranked(k: int) -> int:
        return next(v for v in prices if sum(u < v for u in prices) <= k < sum(u <= v for u in prices))

    twice = 2 * ranked((n - 1) // 2) if n % 2 else ranked(n // 2 - 1) + ranked(n // 2)
    return {"median": _divided(twice, 200, 4), "used": n, "spread_bps": _divided((max(prices) - min(prices)) * 20000, twice, 4)}


FAMILIES = [
    Family(
        family="health-factor",
        root_cause="collateral-weighting",
        count=2,
        mandatory=True,
        difficulty=(1, 2),
        as_of="2026-01-10T00:00:00Z",
        prompt="A lending account holds the collateral `legs` and owes the `debts`. Compute the health factor: the sum of amount × price × liquidation_threshold_bps / 10000 over the legs, divided by the sum of amount × price over the debts. Give `health_factor` rounded half-up to 6 decimals and `liquidatable` (true only when the exact, unrounded value is below 1).",
        format={"health_factor": "decimal(6)", "liquidatable": "boolean"},
        make=_health_make,
        reference=_health_reference,
        check=_health_check,
    ),
    Family(
        family="liquidation-price",
        root_cause="threshold-inversion",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-01-11T00:00:00Z",
        prompt="An account has one volatile collateral position of `collateral_amount` units with the given liquidation threshold, a fixed `debt_value`, and `other_weighted_collateral_value` that is already threshold-weighted and does not move. The account becomes liquidatable when its health factor is strictly below 1. Find the smallest price per unit, expressed in whole cents, at which it is still NOT liquidatable. Give `safe_price` with 2 decimals.",
        format={"safe_price": "decimal(2)"},
        make=_price_make,
        reference=_price_reference,
        check=_price_check,
    ),
    Family(
        family="max-drawdown",
        root_cause="running-peak",
        count=2,
        mandatory=True,
        difficulty=(1, 2),
        as_of="2026-01-12T00:00:00Z",
        prompt="`prices` is a chronological series. The drawdown at a point is (running peak − price) / running peak. Report `max_drawdown` rounded half-up to 6 decimals, and the zero-based `peak_index` and `trough_index` of the largest drawdown. Compare drawdowns exactly. If several are equal, use the earliest trough, and for its peak the earliest index holding the running peak value.",
        format={"max_drawdown": "decimal(6)", "peak_index": "integer", "trough_index": "integer"},
        make=_drawdown_make,
        reference=_drawdown_reference,
        check=_drawdown_check,
    ),
    Family(
        family="constant-product-swap",
        root_cause="swap-rounding",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-01-13T00:00:00Z",
        prompt="A constant-product pool (x·y = k) takes `fee_bps` basis points from the input before the swap; the fee stays in the pool. Do not round the fee or the input net of it; round only the result. All given amounts are integers in base units. Compute `amount_out`, rounded down to an integer, and `reserve_in_after` and `reserve_out_after`.",
        format={"amount_out": "integer-string", "reserve_in_after": "integer-string", "reserve_out_after": "integer-string"},
        make=_swap_make,
        reference=_swap_reference,
        check=_swap_check,
    ),
    Family(
        family="ray-interest-index",
        root_cause="per-step-rounding",
        count=2,
        mandatory=True,
        difficulty=(3, 3),
        as_of="2026-01-14T00:00:00Z",
        prompt="A borrow index is stored in ray (27 decimals). For each period in order, compute growth = floor(annual_rate_bps × 10^27 × seconds / (10000 × 31536000)), then index = floor(index × (10^27 + growth) / 10^27). Both floors apply in every period. Give the final `index_ray` and `debt` = the principal × index_ray / start_index_ray, rounded UP to an integer.",
        format={"index_ray": "integer-string", "debt": "integer-string"},
        make=_ray_make,
        reference=_ray_reference,
        check=_ray_check,
    ),
    Family(
        family="vault-share-conversion",
        root_cause="rounding-direction",
        count=2,
        mandatory=True,
        difficulty=(2, 2),
        as_of="2026-01-15T00:00:00Z",
        prompt="A tokenised vault has `total_assets` and `total_shares` (integers, base units, no virtual offset). Rounding always favours the vault. Both questions apply to the SAME starting state, independently. Give `shares_minted` for depositing `deposit_assets` and `shares_burned` for withdrawing exactly `withdraw_assets`.",
        format={"shares_minted": "integer-string", "shares_burned": "integer-string"},
        make=_vault_make,
        reference=_vault_reference,
        check=_vault_check,
    ),
    Family(
        family="liquidation-eligibility-boundary",
        root_cause="strict-versus-inclusive",
        count=2,
        mandatory=True,
        difficulty=(2, 2),
        as_of="2026-01-16T00:00:00Z",
        prompt="An account is liquidatable only when collateral_value × liquidation_threshold_bps / 10000 is strictly less than debt_value. Values are integers. List the `liquidatable` account ids in ascending order, and give `max_repay`: the sum over those accounts of debt_value × close_factor_bps / 10000, each rounded down.",
        format={"liquidatable": "string[]", "max_repay": "integer-string"},
        make=_boundary_make,
        reference=_boundary_reference,
        check=_boundary_check,
    ),
    Family(
        family="historical-tail",
        root_cause="sparse-tail-abstention",
        count=2,
        mandatory=True,
        difficulty=(3, 3),
        as_of="2026-01-17T00:00:00Z",
        prompt="`losses_bps` holds historical losses (positive = loss). Let n be their count and m = ceil(n × (10000 − confidence_bps) / 10000), the number of tail observations. If m < `min_tail_observations`, abstain with reason `insufficient_tail`. Otherwise give `var_bps`, the m-th largest loss, and `es_bps`, the mean of the m largest losses rounded half-up to 2 decimals.",
        format={"var_bps": "integer", "es_bps": "decimal(2)"},
        make=_tail_make,
        reference=_tail_reference,
        check=_tail_check,
    ),
    Family(
        family="concentration-hhi",
        root_cause="grouping-before-weighting",
        count=2,
        mandatory=True,
        difficulty=(1, 2),
        as_of="2026-01-18T00:00:00Z",
        prompt="Group `holdings` by issuer, then compute the Herfindahl–Hirschman index over issuer shares (shares as fractions, so the index lies between 0 and 1). Give `hhi` rounded half-up to 6 decimals, `top_issuer` (largest total value; ties go to the smaller name) and `top_share` rounded half-up to 6 decimals.",
        format={"hhi": "decimal(6)", "top_issuer": "string", "top_share": "decimal(6)"},
        make=_hhi_make,
        reference=_hhi_reference,
        check=_hhi_check,
    ),
    Family(
        family="correlated-collateral-stress",
        root_cause="shared-oracle-shock",
        count=2,
        mandatory=True,
        difficulty=(3, 4),
        as_of="2026-01-19T00:00:00Z",
        prompt="Collateral is priced by named oracles; several assets can share one. Apply each entry of `shocks_bps` once to its oracle price (new price = price × (10000 + shock) / 10000); an oracle without an entry is unchanged. Health factor = sum(amount × price × lt_bps / 10000) / debt_value. Give `hf_before` and `hf_after`, rounded half-up to 6 decimals, and `shocked_value_loss`: the fall in unweighted collateral value, rounded half-up to 2 decimals.",
        format={"hf_before": "decimal(6)", "hf_after": "decimal(6)", "shocked_value_loss": "decimal(2)"},
        make=_stress_make,
        reference=_stress_reference,
        check=_stress_check,
    ),
    Family(
        family="realised-volatility",
        root_cause="gap-handling",
        count=2,
        mandatory=True,
        difficulty=(3, 3),
        as_of="2026-01-20T00:00:00Z",
        prompt="`daily_prices` is a daily series; null marks a missing day. Use simple returns r = p[t]/p[t−1] − 1, only where both days are present (never bridge a gap). Compute the sample variance (divide by count − 1) of those returns and annualise: volatility = sqrt(variance × periods_per_year). Give `return_count` and `volatility` rounded half-up to 6 decimals.",
        format={"return_count": "integer", "volatility": "decimal(6)"},
        make=_volatility_make,
        reference=_volatility_reference,
        check=_volatility_check,
    ),
    Family(
        family="kinked-rate-model",
        root_cause="piecewise-boundary",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-01-21T00:00:00Z",
        prompt="Utilisation U = borrowed / supplied. At or below the kink the borrow rate is base + slope1 × U / kink; above it the rate is base + slope1 + slope2 × (U − kink) / (1 − kink). Supply rate = borrow rate × U × (1 − reserve factor). All parameters are in basis points. Give `utilisation_bps`, `borrow_rate_bps` and `supply_rate_bps`, each rounded half-up to 4 decimals from exact values.",
        format={"utilisation_bps": "decimal(4)", "borrow_rate_bps": "decimal(4)", "supply_rate_bps": "decimal(4)"},
        make=_kink_make,
        reference=_kink_reference,
        check=_kink_check,
    ),
    Family(
        family="ordering-invariant-aggregation",
        root_cause="median-with-invalid-quotes",
        count=1,
        mandatory=True,
        difficulty=(2,),
        as_of="2026-01-22T00:00:00Z",
        prompt="Aggregate `quotes` into one price. Discard any quote whose status is not `ok` or whose price is not above zero. If fewer than `min_sources` remain, abstain with reason `insufficient_sources`. Otherwise give the `median` (mean of the middle two when the count is even) rounded half-up to 4 decimals, `used` (the count) and `spread_bps` = (max − min) / median × 10000 rounded half-up to 4 decimals.",
        format={"median": "decimal(4)", "used": "integer", "spread_bps": "decimal(4)"},
        make=_median_make,
        reference=_median_reference,
        check=_median_check,
    ),
]
