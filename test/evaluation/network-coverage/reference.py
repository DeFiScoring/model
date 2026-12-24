"""Second implementation of the coverage arithmetic, on Python fractions.

It shares no code with coverage.mjs. It reads jobs on stdin and prints the
fields that carry arithmetic or selection. Run it with `python3 -I`.
"""
import json
import sys
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction


def shown(x):
    with localcontext() as c:
        c.prec = 200
        d = Decimal((x * 10**12).numerator) / Decimal((x * 10**12).denominator)
        whole = int(d.to_integral_value(rounding=ROUND_HALF_EVEN))
    return {"exact": f"{x.numerator}/{x.denominator}", "decimal": f"{whole // 10**12}.{whole % 10**12:012d}"}


def current(snapshot, q):
    best = {}
    for r in snapshot["rows"]:
        if r["effective_at"] <= q["as_of"] and r["first_known_at"] <= q["known_by"]:
            old = best.get(r["asset_id"])
            if old is None or (r["effective_at"], r["revision"]) > (old["effective_at"], old["revision"]):
                best[r["asset_id"]] = r
    return list(best.values())


def cohort(rows, scenarios):
    if not rows:
        return {"reason": "empty_cohort"}
    if any(r["market_cap"]["status"] == "missing" for r in rows):
        return {"reason": "missing_market_cap"}
    cap = {r["asset_id"]: Fraction(r["market_cap"]["value"]) for r in rows}
    total = sum(cap.values())
    if total == 0:
        return {"reason": "zero_denominator"}
    out = []
    for s in scenarios:
        on = [r for r in rows if r["home_network"] != "unknown" and (r["home_network"] in s["networks"] or r["family"] in s["families"])]
        lost = sum(cap[r["asset_id"]] for r in rows if r["home_network"] == "unknown")
        got = sum(cap[r["asset_id"]] for r in on)
        out.append({"id": s["id"], "assets": len(on), "share": shown(Fraction(got) / total), "at_most": shown(Fraction(got + lost) / total)})
    return {"scenarios": out}


def answer(job):
    rows, sc = current(job["snapshot"], job["query"]), job["query"]["scenarios"]
    return {
        "native": cohort([r for r in rows if r["asset_class"].startswith("native_")], sc),
        "all": cohort(rows, sc),
        "without_claims": cohort([r for r in rows if r["asset_class"] not in ("wrapped", "liquid_staking")], sc),
    }


json.dump([answer(j) for j in json.load(sys.stdin)], sys.stdout)
