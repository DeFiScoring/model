"""A stand-in for `lending_trace` in tests. It uses the evaluator's own formulas, so it says nothing about the Rust code.

The word after the shebang line is replaced by the test: it is the fault that this copy makes.
"""

SOURCE = """#!{python}
import json, sys, time
sys.path.insert(0, {root!r})
from dsi_eval.finance.oracle import comet, morpho
fault = {fault!r}


def answer(kind, q):
    if kind == "comet":
        names = {{"borrow_factor": "borrowFactor", "liquidate_factor": "liquidateFactor", "liquidation_factor": "liquidationFactor"}}
        assets = [{{**{{k: a[k] for k in ("balance", "price", "scale")}}, **{{k: a[v] for k, v in names.items()}}}} for a in q["assets"]]
        a = comet.account({{"principal": q["principal"], "borrow_index": q["borrowIndex"], "base": q["base"], "assets": assets}})
        out = {{"debt": a["debt"], "debtValue": a["debt_value"], "collateral": a["collateral_value"], "borrowing": a["borrow_limit"],
                "liquidation": a["liquidation_limit"], "liquidatable": a["liquidatable"], "capacity": a["capacity"]}}
        if a["absorb"] is not None:
            out["absorb"] = {{"credit": a["absorb"]["credit_value"], "supplied": a["absorb"]["supplied"], "shortfall": a["absorb"]["shortfall"]}}
        return out
    m, wad = q["market"], 10**18
    assets = morpho.accrued(int(m["borrowAssets"]), 0 if fault == "no_interest" else int(q["rate"]), int(q["seconds"]))
    debt = morpho.Totals(assets, int(m["borrowShares"])).owed(int(q["position"]["shares"]))
    limit = int(q["position"]["collateral"]) * int(q["price"]) // 10**36 * int(m["lltv"]) // wad
    return {{"borrowAssets": str(assets), "debt": str(debt), "limit": str(limit), "liquidatable": limit < debt, "capacity": str(max(0, limit - debt))}}


rows = [answer(*json.loads(line)) for line in sys.stdin]
if fault == "hang":
    time.sleep(60)
if fault == "exit":
    sys.exit(3)
if fault == "debt_down":
    rows[-1]["debt"] = str(int(rows[-1]["debt"]) - 1)
if fault == "verdict":
    rows[-1]["liquidatable"] = not rows[-1]["liquidatable"]
if fault == "truth_as_number":
    rows[-1]["liquidatable"] = int(rows[-1]["liquidatable"])
if fault == "plain_number":
    rows[-1]["debt"] = int(rows[-1]["debt"])
if fault == "field_missing":
    del rows[-1]["debt"]
if fault == "capacity":
    rows[-1]["capacity"] = str(int(rows[-1]["capacity"]) + 1)
if fault == "absorb":
    rows[1]["absorb"]["shortfall"] = 0
if fault == "unexpected_money":
    rows[-1]["shortfall"] = "1"
if fault == "refused":
    rows[-1]["error"] = "x"
if fault == "a_list":
    rows[-1] = ["debt"]
if fault == "misordered":
    rows.reverse()
if fault == "short":
    rows.pop()
if fault == "long":
    rows.append(rows[-1])
text = "".join(json.dumps(r, separators=(",", ":"), sort_keys=True) + "\\n" for r in rows)
if fault == "empty":
    text = ""
if fault == "cut":
    text = text[:-1]
if fault == "not_json":
    text = "x\\n" * len(rows)
if fault == "flood":
    text = "x" * 5_000_000
sys.stdout.write(text)
"""
