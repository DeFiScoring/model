#!/usr/bin/env python3
"""Second, independent lending reference (standard library only).

Reads {"profile": id, "snapshot": {...}} JSON lines on stdin and writes one
result per line. It shares no code with src/domain/lending. The integer side
is written as rounded rationals (fractions.Fraction), not as mulDiv calls, so
a shared slip in the integer formulas would show up as a disagreement.
"""
import json, sys
from datetime import datetime
from fractions import Fraction as F
from math import floor, ceil

def nearest_up(x): return floor(x + F(1, 2))
def solidity_half_up(a, b):  # (a + floor(b/2)) // b, integer a and b
    return (a + b // 2) // b
RELEASE = {  # (index rounding collateral, debt, debt value, truncate weighted threshold, count zero-threshold)
    "aave-v3.3": (nearest_up, nearest_up, floor, True, False), "aave-v3.4": (nearest_up, nearest_up, floor, True, False),
    "aave-v3.5": (floor, ceil, ceil, False, False), "aave-v3.6": (floor, ceil, ceil, False, True), "aave-v3.7": (floor, ceil, ceil, False, True)}
def ts(s): return datetime.fromisoformat(s.replace("Z", "+00:00"))
def show(x): return None if x is None else (str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}")

def usable(price, now, age):
    if price.get("status") != "observed" or int(price["value"]) <= 0: return False
    seen, known = ts(price["observed_at"]), ts(price["known_at"])
    return seen <= known <= now and (now - seen).total_seconds() <= age

def account(acct, now, age, base, rel):
    c_ix, d_ix, d_val, trunc, zero = rel
    C = A = D = F(0); ci = di = 0; wl = wv = 0
    for l in acct["legs"]:
        s = int(l["scaled_balance"])
        if s == 0 or (l["side"] == "collateral" and not l["enabled_as_collateral"]): continue
        if not usable(l["price"], now, age): return {"account_id": acct["account_id"], "undetermined": True}
        ix, unit, px = F(int(l["index_ray"]), 10**27), 10 ** l["decimals"], int(l["price"]["value"])
        v = s * ix * px / unit / base
        if l["side"] == "debt":
            D += v; di += d_val(F(d_ix(s * ix) * px, unit))
        else:
            lt, ltv = l["liquidation_threshold_bps"], l["ltv_bps"]
            C += v; A += v * F(lt, 10000)
            if lt or zero:
                b = floor(F(c_ix(s * ix) * px, unit)); ci += b; wl += b * lt; wv += b * ltv
    avg = floor(F(wl, ci)) if ci else 0; av = floor(F(wv, ci)) if ci else 0
    if di == 0: hf = None
    elif trunc: hf = solidity_half_up(nearest_up(F(ci * avg, 10000)) * 10**18, di)
    else: hf = solidity_half_up(wl * 10**18, di) // 10000
    power = (nearest_up if trunc else floor)(F(ci * av, 10000))
    return {"account_id": acct["account_id"], "undetermined": False,
            "health_factor": show(A / D) if D else None, "ltv": show(D / C) if C else None, "buffer": show(A - D),
            "fixed": {"total_collateral_base": str(ci), "total_debt_base": str(di), "avg_liquidation_threshold_bps": str(avg), "avg_ltv_bps": str(av),
                      "health_factor_wad": None if hf is None else str(hf), "available_borrows_base": str(max(0, power - di))}}

for line in sys.stdin:
    if not line.strip(): continue
    q = json.loads(line); s = q["snapshot"]
    print(json.dumps(sorted((account(a, ts(s["as_of"]), s["max_price_age_seconds"], 10 ** s["base_currency"]["decimals"], RELEASE[q["profile"]]) for a in s["accounts"]), key=lambda r: r["account_id"])))
