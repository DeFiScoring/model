#!/usr/bin/env python3
"""Second implementation of the protocol mechanics (standard library only).

Shares no code with src/domain/risk/mechanics. Written from the rules as exact
fractions, or as a search where the rule is "the least input that is enough".
"""
import json, sys
from fractions import Fraction as F
from math import ceil, floor, isqrt

def show(x): x = F(x); return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"
def out(x, a, b): eff = F(x) * F(997, 1000); return floor(F(b) - F(a) * b / (a + eff))
def enough(y, a, b):
    exact = (F(a) * b / (b - y) - a) / F(997, 1000)
    return floor(exact) + 1

def swap(q):
    x, a, b, y = (int(q[k]) for k in "xaby"); o = out(x, a, b)
    return [o, enough(y, a, b) if y < b else -1, floor((1 - F(o, x) / F(b, a)) * 10**6)]
def pool(q):
    a, b, x, y = (int(q[k]) for k in "abxy"); A, B = a + 2000, b + 2000; s = isqrt(A * B)
    return [s - 1000, floor(min(F(x + 10**9 * a, A), F(y + 10**9 * b, B)) * s), isqrt(a)]
def vault(q):
    a, s, o, x = (int(q[k]) for k in "asox"); rate = F(s + 10**o, a + 1); d = floor(x * rate)
    return [d, ceil(x / rate), ceil(x * rate) if x <= a and d < s else -1, floor(s / rate)]
def stake(q): a, b, x = (int(q[k]) for k in "abx"); return [floor(x * F(b, a)), floor(x * F(a, b)), ceil(x * F(a, b))]
def peg(q): n = int(q["x"]) * 10**(18 - int(q["d"])); fee = floor(F(int(q["fee"]), 10**18) * n); return [n - fee, n + fee]
def run(q):
    S, L, I, f, D = (F(q[k]) for k in ("supply", "liquid", "illiquid", "fire_discount", "demand")); most = L + I * (1 - f); paid = min(D, most)
    sold = max(F(0), paid - L) / (1 - f) if f < 1 else F(0); loss = sold * f; left = L + I - paid - loss
    return [show(paid), show(loss), show(left / (S - paid)) if S > paid else None]
def ltv(q):
    v = lambda x: F(int(x["units"]), 10**int(x["decimals"])) * F(int(x["price"]), 10**int(x["price_decimals"])); c, d = q["c"], q["debt"]
    room = v(c) * F(c["factor"]) - v(d); one = v({**d, "units": 1}); return [show(v(d) / v(c)), max(0, floor(room / one))]
def factors(q):
    def lost(names): return sum(F(p["value"]) * min(F(1), sum(F(p["factors"][n]) * F(q["sh"][n]) for n in names)) for p in q["pos"])
    return [show(lost("fg")), show(max(lost("f"), lost("g")))]
R = dict(swap=swap, pool=pool, vault=vault, stake=stake, peg=peg, run=run, ltv=ltv, factors=factors)
json.dump([[x if x is None or isinstance(x, str) else str(x) for x in R[k](q)] for k, q in json.load(sys.stdin)], sys.stdout)
