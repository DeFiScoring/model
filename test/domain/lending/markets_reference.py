#!/usr/bin/env python3
"""Second implementation of the Comet and Morpho references (standard library only).

Reads one JSON list of [kind, input] and writes one result for each. It shares
no code with src/domain/lending and is written as rounded fractions, so a
shared slip in an integer formula shows up as a disagreement.
"""
import json, sys
from fractions import Fraction as F
from math import ceil, floor

W, IX = 10**18, 10**15
def ints(o): return {k: ints(v) if isinstance(v, dict) else [ints(x) for x in v] if isinstance(v, list) else int(v) for k, v in o.items()}

def room(p, can):
    """Searches for the largest new loan that the contract's own check accepts, step by step."""
    ix, price, scale = p["borrowIndex"], p["base"]["price"], p["base"]["scale"]; debt = floor(F(p["principal"] * ix, IX))
    def allowed(x): return floor(F(floor(F(ceil(F((debt + x) * IX, ix)) * ix, IX)) * price, scale)) <= can
    if not allowed(1): return 0
    low, high = 1, 2
    while allowed(high): low, high = high, high * 2
    while high - low > 1:
        mid = (low + high) // 2
        if allowed(mid): low = mid
        else: high = mid
    return low

def comet(p):
    debt = floor(F(p["principal"] * p["borrowIndex"], IX)); owed = floor(F(debt * p["base"]["price"], p["base"]["scale"]))
    values = [(floor(F(a["balance"] * a["price"], a["scale"])), a) for a in p["assets"]]
    can, liq = (sum(floor(F(v * a[f], W)) for v, a in values) for f in ("borrowFactor", "liquidateFactor"))
    bad = p["principal"] > 0 and liq < owed
    out = dict(debt=debt, debtValue=owed, collateral=sum(v for v, _ in values), borrowing=can, liquidation=liq, liquidatable=bad, capacity=room(p, can))
    if bad:
        credit = sum(floor(F(v * a["liquidationFactor"], W)) for v, a in values); left = floor(F(credit * p["base"]["scale"], p["base"]["price"])) - debt
        out["absorb"] = dict(credit=credit, supplied=max(0, left), shortfall=max(0, -left))
    return out

def comet_accrue(q):
    m, t = q["market"], q["seconds"]
    s, b = floor(F(m["supplyBase"] * m["supplyIndex"], IX)), floor(F(m["borrowBase"] * m["borrowIndex"], IX)); u = floor(F(b * W, s)) if s else 0
    def rate(c): return c["base"] + (floor(F(c["low"] * u, W)) if u <= c["kink"] else floor(F(c["low"] * c["kink"], W)) + floor(F(c["high"] * (u - c["kink"]), W)))
    return dict(utilization=u, supplyIndex=m["supplyIndex"] + floor(F(m["supplyIndex"] * rate(m["supply"]) * t, W)), borrowIndex=m["borrowIndex"] + floor(F(m["borrowIndex"] * rate(m["borrow"]) * t, W)))

def quote(q):
    a, lf = q["asset"], q["asset"]["liquidationFactor"]
    d = floor(F(q["storeFrontFactor"] * (W - lf), W)); price = floor(F(a["price"] * (W - d), W))
    return floor(F(floor(F(q["base"]["price"] * q["amount"] * a["scale"], price)), q["base"]["scale"]))

def morpho(q):
    m, p, price, x = q["market"], q["position"], q["price"], q["rate"] * q["seconds"]
    two = floor(F(x * x, 2 * W)); assets = m["borrowAssets"] + floor(F(m["borrowAssets"] * (x + two + floor(F(two * x, 3 * W))), W)); shares = m["borrowShares"]
    each = lambda a, s: F(a + 1, s + 10**6)
    debt = ceil(p["shares"] * each(assets, shares)); limit = floor(F(floor(F(p["collateral"] * price, 10**36)) * m["lltv"], W))
    out = dict(borrowAssets=assets, debt=debt, limit=limit, liquidatable=p["shares"] > 0 and limit < debt, capacity=max(0, limit - debt))
    if out["liquidatable"] and p["collateral"]:
        factor = min(floor(F(W * W, W - floor(F(3 * (W - m["lltv"]), 10)))), 115 * W // 100); take = max(1, p["collateral"] // q["part"])
        pay = ceil(F(ceil(F(ceil(F(take * price, 10**36)) * W, factor))) / each(assets, shares)); repaid = ceil(pay * each(assets, shares))
        if pay > p["shares"]: out["liquidate"] = "exceeds_position"
        else:
            left, a2, s2, lost = p["shares"] - pay, max(0, assets - repaid), shares - pay, 0
            if take == p["collateral"]: lost = min(a2, ceil(left * each(a2, s2))); left = 0
            out["liquidate"] = dict(repaid=repaid, repaidShares=pay, badDebt=lost, shares=left)
    return out

def oracle(q):
    """The price in whole units first, then the scale, so it does not follow the order of the contract."""
    def side(s): 
        n = F(s["assets"], s["sample"] * 10**s["decimals"])
        for f in s["feeds"]: n *= F(f["answer"], 10**f["decimals"])
        return n
    b, k = q["base"], q["quote"]; exact = side(b) / side(k) * 10**36; power = 36 + k["decimals"] + sum(f["decimals"] for f in k["feeds"]) - b["decimals"] - sum(f["decimals"] for f in b["feeds"])
    top, low = b["assets"], k["assets"]
    for f in b["feeds"]: top *= f["answer"]
    for f in k["feeds"]: low *= f["answer"]
    return dict(price=floor(F(floor(F(10**power * k["sample"], b["sample"])) * top, low)), n=exact.numerator, d=exact.denominator)

RUN = dict(oracle=oracle, comet=comet, comet_accrue=comet_accrue, quote=quote, morpho=morpho)
def text(x): return {k: text(v) for k, v in x.items()} if isinstance(x, dict) else x if isinstance(x, (bool, str)) or x is None else str(x)
print(json.dumps([text(RUN[k](ints(v))) for k, v in json.load(sys.stdin)]))
