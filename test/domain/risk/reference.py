"""Second references, chosen to share no method with the JavaScript code.
Clearing: try every default set and keep the greatest consistent payment
vector. Estimators: the standard library. Reads JSON lines, writes JSON lines."""
import json, math, statistics, sys
from fractions import Fraction as F
from itertools import combinations

def solve(A, b):
    n = len(b); M = [r[:] + [v] for r, v in zip(A, b)]
    for c in range(n):
        p = next((i for i in range(c, n) if M[i][c] != 0), None)
        if p is None: return None
        M[c], M[p] = M[p], M[c]
        for i in range(c + 1, n):
            f = M[i][c] / M[c][c]
            M[i] = [x - f * y for x, y in zip(M[i], M[c])]
    x = [F(0)] * n
    for i in reversed(range(n)): x[i] = (M[i][n] - sum(M[i][j] * x[j] for j in range(i + 1, n))) / M[i][i]
    return x

def clearing(j):
    names = j["nodes"]; n = len(names); e = [F(j["assets"][x]) for x in names]; L = [[F(0)] * n for _ in names]
    for o in j["owes"]: L[names.index(o["from"])][names.index(o["to"])] += F(o["amount"])
    due = [sum(r) for r in L]; best = None
    for k in range(n + 1):
        for D in combinations(range(n), k):
            if any(due[i] == 0 for i in D): continue
            rest = [i for i in range(n) if i not in D]
            A = [[F(int(a == b)) - L[b][a] / due[b] for b in D] for a in D]
            x = solve(A, [e[i] + sum(L[r][i] for r in rest) for i in D]) if D else []
            if x is None: continue
            p = due[:]
            for i, v in zip(D, x): p[i] = v
            got = [e[i] + sum(p[r] * L[r][i] / due[r] for r in range(n) if due[r]) for i in range(n)]
            if all(p[i] >= 0 and p[i] == min(due[i], got[i]) for i in range(n)) and (best is None or all(a >= b for a, b in zip(p, best))): best = p
    return {x: str(v) for x, v in zip(names, best)}

def stats(j):
    p = [float(F(x)) for x in j["prices"]]; r = [math.log(b / a) for a, b in zip(p, p[1:])]; q = [F(x) for x in j["prices"]]
    y = [math.sin(7 * i) for i in range(len(r))]; n = len(r)
    losses = sorted(1 - b / a for a, b in zip(q, q[1:])); level = F(j["level"]); mass = n * (1 - level); left = mass; total = F(0)
    for v in reversed(losses):
        w = min(F(1), left); total += w * v; left -= w
        if left == 0: break
    return {"sd": statistics.stdev(r), "drawdown": str(max(1 - q[b] / q[a] for a in range(len(q)) for b in range(a, len(q)))),
            "corr": statistics.correlation(r, y), "shortfall": str(total / mass),
            "var": str(min(v for v in losses if F(sum(1 for w in losses if w <= v), n) >= level)),
            "cdf": [statistics.NormalDist().cdf(z / 4) for z in range(-28, 29)],
            "poisson": [math.exp(-3.7) * sum(3.7 ** i / math.factorial(i) for i in range(k + 1)) for k in range(12)],
            "binom": [sum(math.comb(40, i) * 0.07 ** i * 0.93 ** (40 - i) for i in range(k + 1)) for k in range(41)]}

for line in sys.stdin:
    j = json.loads(line); print(json.dumps(clearing(j["input"]) if j["kind"] == "clearing" else stats(j["input"])))
