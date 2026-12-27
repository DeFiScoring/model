"""Asks the old JavaScript the questions of the oracle and brings its answers into the oracle's words.

Written after the answers of the oracle were hashed (see `FROZEN` in `test_oracle.py`). Only the exported
functions are called. An old function that refuses gives {"status": "unknown" or "refused", "reason": its code}.
"""

from dsi_eval.core.exact import exact
from tests import legacy

LENDING, RISK = "src/domain/lending/", "src/domain/risk/"
_INPUT_FAULTS = {"index_below_one", "ltv_above_threshold", "bad_index", "bad_factor", "inconsistent_market", "bad_scale"}


def big(value):
    return {"$big": str(value)}


def plain(value):
    """BigInt and rational texts as text."""
    if isinstance(value, dict):
        return value["$big"] if "$big" in value else {k: plain(v) for k, v in value.items()}
    return [plain(v) for v in value] if isinstance(value, list) else value


def aave_call(q):
    legs = [leg | {"leg_id": f"l{i}"} for i, leg in enumerate(q["legs"])]
    snapshot = {"schema": "dsi-lending-snapshot/1", "as_of": q["as_of"], "max_price_age_seconds": q["max_price_age_seconds"]}
    snapshot |= {"base_currency": {"decimals": q["base_decimals"]}, "accounts": [{"account_id": "a", "legs": legs}]}
    return {"module": LENDING + "position.mjs", "export": "reconstruct", "args": [snapshot, q["release"]]}


def aave_result(_, got):
    a = got["accounts"][0]
    if a["health_state"] == "undetermined":
        return {"status": "unknown", "reason": a["unpriced"][0]["reason"]}
    e, f = a["exact"], a["fixed"]
    return ok(
        exact_health_factor=e["health_factor"],
        exact_ltv=e["ltv"],
        exact_buffer=e["buffer"],
        total_collateral_base=f["total_collateral_base"],
        total_debt_base=f["total_debt_base"],
        average_threshold_bps=f["avg_liquidation_threshold_bps"],
        average_ltv_bps=f["avg_ltv_bps"],
        health_factor_wad=f["health_factor_wad"],
        available_borrows_base=f["available_borrows_base"],
        liquidatable=a["liquidation_eligible"],
    )


def ok(**value):
    return {"status": "ok", "value": value}


def comet_position(q):
    names = {
        "balance": "balance",
        "price": "price",
        "scale": "scale",
        "borrow_factor": "borrowFactor",
        "liquidate_factor": "liquidateFactor",
        "liquidation_factor": "liquidationFactor",
    }
    assets = [{new: big(a[old]) for old, new in names.items()} for a in q["assets"]]
    return {"principal": big(q["principal"]), "borrowIndex": big(q["borrow_index"]), "base": {k: big(v) for k, v in q["base"].items()}, "assets": assets}


def comet_call(q):
    return {"module": LENDING + "comet.mjs", "export": "account", "args": [comet_position(q)]}


def comet_result(_, a):
    names = ("debt", "debtValue", "collateral", "borrowing", "liquidation", "liquidatable", "capacity")
    ours = ("debt", "debt_value", "collateral_value", "borrow_limit", "liquidation_limit", "liquidatable", "capacity")
    return ok(**{o: a[n] for o, n in zip(ours, names, strict=True)})


def curve(c):
    return {k: big(v) for k, v in c.items()}


def accrue_call(q):
    market = {"supplyIndex": big(q["supply_index"]), "borrowIndex": big(q["borrow_index"]), "supplyBase": big(q["supply_principal"]), "borrowBase": big(q["borrow_principal"])}
    return {"module": LENDING + "comet.mjs", "export": "accrue", "args": [market | {"supply": curve(q["supply_curve"]), "borrow": curve(q["borrow_curve"])}, big(q["seconds"])]}


def quote_call(q):
    asset = {"price": big(q["asset"]["price"]), "scale": big(q["asset"]["scale"]), "liquidationFactor": big(q["asset"]["liquidation_factor"])}
    base = {k: big(v) for k, v in q["base"].items()}
    return {
        "module": LENDING + "comet.mjs",
        "export": "quote",
        "args": [{"amount": big(q["amount"]), "base": base, "asset": asset, "storeFrontFactor": big(q["storefront_factor"])}],
    }


def market(q):
    return {"borrowAssets": big(q["borrow_assets"]), "borrowShares": big(q["borrow_shares"]), "lltv": big(q["lltv"])}


def morpho_accrue(q):
    return {"module": LENDING + "morpho.mjs", "export": "accrue", "args": [market(q), big(q["rate"]), big(q["seconds"])]}


def oracle_call(q):
    def side(s):
        return {
            "decimals": s["decimals"],
            "feeds": [{"answer": big(f["answer"]), "decimals": f["decimals"]} for f in s["feeds"]],
            "vault": {"sample": big(s["sample"]), "assets": big(s["assets"])},
        }

    return {"module": LENDING + "morpho-oracle.mjs", "export": "oraclePrice", "args": [side(q["base"]), side(q["quote"])]}


def cascade_call(q):
    accounts = [{"id": f"p{i:03d}", "collateral": {"x": {"quantity": p["units"], "threshold": p["threshold"]}}, "debt": p["debt"]} for i, p in enumerate(q["positions"])]
    asset = {"price": q["price"], "oracle": "o", "bids": [{"price": p, "size": s} for p, s in q["bids"]]}
    scenario = {"assets": {"x": asset}, "oracles": {"o": q["oracle"]}, "accounts": accounts, "liquidations_paused": False}
    scenario |= {"shock": {"prices": {"x": q["shock"]}, "depth_lost": q["depth_lost"]}, **{k: q[k] for k in ("close_factor", "bonus", "max_rounds", "min_repay")}}
    return {"module": RISK + "cascade.mjs", "export": "cascade", "args": [scenario]}


def range_of(raw):
    """The old shortfall in the format of an engine's answer."""
    ends = raw.get("bounds") or {"lower": raw["value"], "upper": raw["value"]}
    return {"value": raw["value"], "lower": ends["lower"], "upper": ends["upper"], "left_out": raw["left_out"]}


def cascade_result(_, a):
    x, debt = a["assets"]["x"], a["debt"]
    return ok(
        state=a["state"],
        units_sold=x["sold"],
        debt_repaid=debt["repaid"],
        debt_left=debt["remaining"],
        oracle_price=x["oracle_price"],
        depth_left=x["depth_left"],
        joint_sale_shortfall=a["stuck"]["joint_sale_shortfall"],
        shortfall=range_of(a["shortfall"]),
    )


def exposure_call(q):
    groups = {}
    for row in q["holdings"]:
        groups[row["group"]] = groups.get(row["group"], 0) + exact(row["value"])
    return {"module": RISK + "exposure.mjs", "export": "concentration", "args": [[str(v) for v in groups.values()]]}


def exposure_result(_, a):
    return ok(hhi=a["lower"], hhi_upper=a["upper"]) if a["state"] == "estimated" else {"status": "unknown", "reason": a["reason"]}


def leverage_call(q):
    """The old function takes units and an integer price; every value here has at most six decimals."""

    def side(value):
        return [{"units": big(int(exact(value) * 10**6)), "decimals": 6, "price": big(1), "price_decimals": 0}]

    return {"module": RISK + "mechanics/portfolio.mjs", "export": "loanToValue", "args": [side(q["collateral_value"]), side(q["debt_value"])]}


def refused(error):
    code = error["code"] or error["message"]
    return {"status": "refused" if code in _INPUT_FAULTS else "unknown", "reason": code}


_ONE_CALL = {
    "aave.account": (aave_call, aave_result),
    "comet.account": (comet_call, comet_result),
    "comet.accrue": (accrue_call, lambda _, a: ok(supply_index=a["supplyIndex"], borrow_index=a["borrowIndex"])),
    "stress.break_even_cascade": (cascade_call, cascade_result),
    "measure.exposure": (exposure_call, exposure_result),
    "measure.leverage": (leverage_call, lambda _, a: ok(ltv=a["ratio"], solvent=a["state"] != "under_water" and a["state"] != "debt_without_collateral")),
    "comet.quote": (quote_call, lambda _, a: ok(collateral=a)),
    "morpho.oracle_price": (oracle_call, lambda _, a: ok(price=a["price"], exact_price=a["exact"])),
}


def _morpho(rows):
    """The old code adds interest in a call of its own, so there are two rounds of calls."""
    states = legacy.call([morpho_accrue(r["input"]) for r in rows], timeout=600)
    calls, keep = [], []
    for row, state in zip(rows, states, strict=True):
        if "error" in state:
            continue
        q = row["input"]
        args = [{"shares": big(q["shares"]), "collateral": big(q["collateral"])}, state["ok"], big(q["price"])]
        name = "position" if row["family"] == "morpho.position" else "liquidate"
        calls.append({"module": LENDING + "morpho.mjs", "export": name, "args": args if name == "position" else [*args, {"seize": big(q["seized"])}]})
        keep.append((row, state["ok"]))
    out = {r["id"]: refused(s["error"]) for r, s in zip(rows, states, strict=True) if "error" in s}
    for (row, state), got in zip(keep, legacy.call(calls, timeout=600), strict=True):
        out[row["id"]] = _morpho_result(row, state, plain(got["ok"])) if "ok" in got else _morpho_refusal(got["error"])
    return out


def _morpho_refusal(error):
    outcome = {"exceeds_position": "exceeds_position", "one_amount_required": "inconsistent_input"}.get(error["code"])
    return ok(outcome=outcome) if outcome else refused(error)


def _morpho_result(row, state, a):
    if row["family"] == "morpho.position":
        return ok(borrow_assets=plain(state)["borrowAssets"], debt=a["debt"], limit=a["limit"], liquidatable=a["liquidatable"], headroom=a["capacity"])
    if not a["liquidated"]:
        return ok(outcome="healthy")
    return ok(
        outcome="liquidated", repaid_shares=a["repaidShares"], repaid_assets=a["repaid"], collateral_left=a["collateral"], shares_left=a["shares"], bad_debt_assets=a["badDebt"]
    )


def unread(row):
    """Inputs that the old functions cannot express: they take read values only, and a feed answer that is negative on chain
    (above the largest int256) is a normal number for them. The oracle refuses it.
    """
    q = row["input"]
    if row["family"] == "measure.exposure":
        return any(h["group"] is None or h["value"] is None for h in q["holdings"])
    return row["family"] == "morpho.oracle_price" and any(f["status"] != "observed" or int(f["answer"]) > 2**255 - 1 for s in q.values() for f in s["feeds"])


def answers(rows):
    """{case id: answer} of the old code. Families without an old counterpart are left out."""
    out = _morpho([r for r in rows if r["family"] in ("morpho.position", "morpho.liquidate")])
    direct = [r for r in rows if r["family"] in _ONE_CALL and not unread(r)]
    for row, got in zip(direct, legacy.call([_ONE_CALL[r["family"]][0](r["input"]) for r in direct], timeout=600), strict=True):
        out[row["id"]] = _ONE_CALL[row["family"]][1](row["input"], plain(got["ok"])) if "ok" in got else refused(got["error"])
    return out
