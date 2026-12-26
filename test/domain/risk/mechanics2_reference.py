#!/usr/bin/env python3
"""Second implementation of the later mechanics (standard library only).

Shares no code with src/domain/risk/mechanics. The stable pool is solved by
halving the invariant equation itself and not by the iteration of the source,
so both agree only up to the rounding of that iteration.
"""
import json, sys
from fractions import Fraction as F
from math import ceil, floor, isqrt

I = lambda q, ks: (int(q[k]) for k in ks)
def excess(xs, A, D):  # k S + D - k D - D^(n+1) / (n^n prod x), falling in D. The stored A is A n^(n-1) of the paper, so k = A n
    n = len(xs); k = A * n; p = 1
    for x in xs: p *= x
    return k * sum(xs) + D - k * D - F(D**(n + 1), n**n * p)
def halve(f, low, high):  # greatest whole number at which f >= 0
    while high - low > 1:
        m = (low + high) // 2
        if f(m) >= 0: low = m
        else: high = m
    return low
def stable(q):
    xs = [int(x) * 10**(18 - d) for x, d in zip(q["balances"], q["decimals"])]; A = F(int(q["amp"]), 100); dx = int(q["dx"]) * 10**(18 - q["decimals"][0])
    D = halve(lambda d: excess(xs, A, d), 0, 2 * sum(xs)); ys = xs[:]; ys[0] += dx
    def left(y): ys[1] = y; return -excess(ys, A, D)
    y = halve(left, 1, 2 * xs[1]) + 1
    return [D, xs[1] - y]
def ranged(q):
    L, a, b, p = I(q, ["L", "lower", "upper", "p"]); p = min(max(p, a), b); Q = 2**96
    return [floor(F(floor(F(L * Q * (b - p), b)), p)), floor(F(L * (p - a), Q))]
def growth(q):
    a, b, s, k = I(q, "absk"); now, then = isqrt(a * b), isqrt(k)
    # the protocol should own 1/6 of the growth: m / (s + m) = (1 - then/now) / 6
    if k == 0 or now <= then: return [0]
    part = (1 - F(then, now)) / 6; return [floor(s * part / (1 - part))]
def fees(q):
    a, s, o, x, i, e = I(q, ["a", "s", "o", "x", "entry", "exit"]); rate = F(s + 10**o, a + 1); B = 10000
    pay = floor(F(x * B, B + i)); net = floor(floor(x / rate) * F(B, B + e))
    return [floor(pay * rate), net if x <= s and floor(x / rate) <= a else -1, ceil((x + ceil(F(x * e, B))) * rate) if x + ceil(F(x * e, B)) <= a and ceil((x + ceil(F(x * e, B))) * rate) <= s else -1]
def queue(q):
    rate, budget, limit = I(q, ["rate", "budget", "limit"]); out = []
    for r in q["requests"]:
        amount, shares = int(r["amount"]), int(r["shares"]); paid = floor(F(shares * rate, 10**27)) if floor(F(amount * 10**27, shares)) > rate else amount
        if r["at"] > limit or paid > budget: break
        budget -= paid; out.append(paid)
    return out + [budget]
def depend(q):
    names = sorted({x for l in q["links"] for x in l} | {h["asset"] for h in q["holdings"]}); reach = {(a, b): False for a in names for b in names}
    for a, b in q["links"]: reach[a, b] = True
    for k in names:
        for a in names:
            for b in names: reach[a, b] = reach[a, b] or (reach[a, k] and reach[k, b])
    rows = [(n, sum(int(h["value"]) for h in q["holdings"] if h["asset"] != n and reach[h["asset"], n])) for n in names if any(h["asset"] != n and reach[h["asset"], n] for h in q["holdings"])]
    return [f"{n}={v}" for n, v in sorted(rows, key=lambda r: (-r[1], r[0]))]
R = dict(stable=stable, ranged=ranged, growth=growth, fees=fees, queue=queue, depend=depend)
json.dump([[x if isinstance(x, str) else str(x) for x in R[k](q)] for k, q in json.load(sys.stdin)], sys.stdout)
