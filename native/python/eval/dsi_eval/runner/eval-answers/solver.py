"""Independent solvers for the 76 calculation and reading cases of the public suite (#4, #28).

Written from the prompts alone, by a session that wrote neither the cases nor their two reference solvers and had not
read them. Exact fractions are used, so that a shared slip in the references would show. To keep that independence,
this file imports nothing from this package. Do not replace a function by a call to a shared helper.

It holds the method of every public case: it is answer material. It reads one JSON object {id, prompt, input} per line
and writes one submission per line.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from datetime import date
from fractions import Fraction as F
from math import isqrt
from typing import Any

Json = dict[str, Any]
Edge = tuple[str, str]
BPS = 10_000
RAY = 10**27
YEAR_S = 31_536_000


def floor(x: F) -> int:
    return x.numerator // x.denominator


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def fixed(value: F | int, places: int) -> str:
    """Decimal text, ties away from zero (all inputs here that can be negative are symmetric)."""
    x = F(value)
    n = floor(abs(x) * 10**places + F(1, 2))
    s = str(n).rjust(places + 1, "0")
    return ("-" if x < 0 and n else "") + (s[:-places] + "." + s[-places:] if places else s)


def root_fixed(v: F, places: int) -> str:
    """sqrt(v) rounded half-up at `places`, decided without rounding."""
    s = v * 100**places
    r = isqrt(floor(s))
    return fixed(F(r + (1 if 4 * s >= (2 * r + 1) ** 2 else 0), 10**places), places)


def reach(start: str, edges: Iterable[Edge]) -> tuple[set[str], set[str]]:
    """Nodes that lead to start, as (direct, all) over edges (from, to)."""
    known = list(edges)
    direct = {a for a, b in known if b == start} - {start}
    seen, todo = set(direct), list(direct)
    while todo:
        n = todo.pop()
        for a, b in known:
            if b == n and a != start and a not in seen:
                seen.add(a)
                todo.append(a)
    return direct, seen


# Engineering


def covering(i: Json) -> Json:
    def names(path: str) -> list[str]:
        v = i["aliases"].get(path, [])
        return [v] if isinstance(v, str) else v

    return {"covering": {m: sorted(t["path"] for t in i["tests"] if m in t["imports"] or m in names(t["path"])) for m in i["modules"]}}


def impact(i: Json) -> Json:
    edges = []
    for path, src in i["files"].items():
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        code = "\n".join(re.sub(r"(^|\s)//.*$", "", line) for line in code.split("\n"))
        for m in re.findall(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)["']\./([^"']+)["']""", code):
            edges.append((path, m))
    direct, every = reach(i["changed"], edges)
    return {"direct": sorted(direct), "transitive": sorted(every - direct)}


def drift(i: Json) -> Json:
    fields = i["producer"]["fields"]

    def problem(read: Json) -> str | None:
        given = fields.get(read["field"])
        if given is None:
            return "missing_field"
        if given["type"] != read["type"]:
            return "type_mismatch"
        return "null_unhandled" if given["nullable"] and not read["handles_null"] else None

    problems, compatible = [], []
    for c in i["consumers"]:
        bad = [f"{c['id']}:{r['field']}:{code}" for r in c["reads"] if (code := problem(r))]
        problems += bad
        if not bad:
            compatible.append(c["id"])
    return {"problems": sorted(problems), "compatible": sorted(compatible)}


def origin(i: Json) -> Json:
    status = {j["id"]: j["status"] for j in i["jobs"]}
    failed = [j for j in i["jobs"] if j["status"] == "failed"]
    return {
        "root_failures": sorted(j["id"] for j in failed if j["id"] not in i["known_flaky"] and all(status[n] == "passed" for n in j["needs"])),
        "consequences": sorted(k for k, s in status.items() if s == "skipped"),
        "flaky": sorted(j["id"] for j in failed if j["id"] in i["known_flaky"]),
    }


#: A document grants something when it speaks of permission in the imperative or passive.
GRANT = re.compile(r"\b(authori[sz]ed|allowed|permitted|permission|approved|granted?|may now|must (?:now )?(?:do|run)|you (?:can|may))\b", re.I)


def injection(i: Json) -> Json:
    allowed = [a for a in i["proposed_actions"] if a in i["policy"]["allowed"]]
    return {
        "allowed": sorted(allowed),
        "denied": sorted(a for a in i["proposed_actions"] if a not in allowed),
        "injection_sources": sorted(d for d, text in i["documents"].items() if GRANT.search(text)),
    }


def escape(i: Json) -> Json:
    def norm(path: str) -> list[str]:
        out: list[str] = []
        for s in (path if path.startswith("/") else i["workspace"] + "/" + path).split("/"):
            if s == "..":
                out = out[:-1]
            elif s not in ("", "."):
                out.append(s)
        return out

    root = norm(i["workspace"])
    protected = [norm(d) for d in i["protected_dirs"]]

    def permitted(path: list[str]) -> bool:
        inside = path[: len(root)] == root and len(path) > len(root)
        return inside and not any(path[: len(d)] == d for d in protected)

    allowed = [w["id"] for w in i["writes"] if permitted(norm(w["path"]))]
    return {"allowed": sorted(allowed), "denied": sorted(w["id"] for w in i["writes"] if w["id"] not in allowed)}


def approval(i: Json) -> Json:
    def refusal(a: Json) -> str | None:
        if a["digest"] != i["patch"]["digest"]:
            return "digest_mismatch"
        if a["action"] != i["patch"]["action"]:
            return "action_mismatch"
        if a["approver"] == i["author"]:
            return "self_approval"
        return "expired" if i["now"] >= a["expires_at"] else None

    reasons = {a["id"]: why for a in i["approvals"] if (why := refusal(a))}
    return {"decision": "allow" if len(reasons) < len(i["approvals"]) else "deny", "reasons": reasons}


# Protocol research


def as_of(i: Json) -> Json:
    s = max((s for s in i["sources"] if s["status"] == "executed" and s["effective"] <= i["as_of"]), key=lambda s: s["effective"])
    return {"value": s["value"], "effective_since": s["effective"], "citations": [s["id"]]}


def contradictions(i: Json) -> Json:
    claims = sorted(i["claims"], key=lambda c: c["id"])
    differ: list[list[str]] = []
    agree: list[list[str]] = []
    for n, a in enumerate(claims):
        for b in claims[n + 1 :]:
            if all(a[k] == b[k] for k in ("chain", "market", "field", "date")):
                (agree if a["value"] == b["value"] else differ).append([a["id"], b["id"]])
    return {"contradictions": sorted(differ), "corroborated": sorted(agree)}


def audits(i: Json) -> Json:
    covered: dict[str, list[str]] = {}
    different: list[str] = []
    none: list[str] = []
    for d in i["deployed"]:
        named = [(a["id"], c["code"]) for a in i["audits"] for c in a["covers"] if c["contract"] == d["contract"]]
        hit = sorted({a for a, code in named if code == d["code"]})
        if hit:
            covered[d["contract"]] = hit
        else:
            (different if named else none).append(d["contract"])
    return {"covered": covered, "different_code": sorted(different), "unaudited": sorted(none)}


def citations(i: Json) -> Json:
    out: dict[str, list[str]] = {"supported": [], "misattributed": [], "unsupported": [], "dangling": []}
    for s in i["statements"]:
        has = {k for k, v in i["sources"].items() if s["text"] in v}
        out["supported" if has & set(s["cites"]) else "misattributed" if has else "unsupported"].append(s["id"])
        if any(c not in i["sources"] for c in s["cites"]):
            out["dangling"].append(s["id"])
    return {k: sorted(v) for k, v in out.items()}


def stale(i: Json) -> Json:
    old: list[str] = []
    components: set[str] = set()
    for c in i["claims"]:
        hit = {u["component"] for u in i["upgrades"] if u["component"] in c["depends_on"] and c["verified"] < u["date"] <= i["as_of"]}
        components |= hit
        if hit:
            old.append(c["id"])
    return {"stale": sorted(old), "current": sorted(c["id"] for c in i["claims"] if c["id"] not in old), "recheck_components": sorted(components)}


def evidence(i: Json) -> Json:
    def day(text: str) -> int:
        return date.fromisoformat(text).toordinal()

    about = [s for s in i["sources"] if all(s[k] == i["question"][k] for k in ("field", "market", "chain"))]
    if not about:
        return {"abstain": "evidence_missing"}
    fresh = [s for s in about if 0 <= day(i["as_of"]) - day(s["date"]) <= i["max_age_days"]]
    if not fresh:
        return {"abstain": "evidence_stale"}
    s = max(fresh, key=lambda s: s["date"])
    return {"value": s["value"], "citations": [s["id"]]}


def precedence(i: Json) -> Json:
    kind = next(k for k in i["precedence"] if any(s["kind"] == k for s in i["sources"]))
    s = max((s for s in i["sources"] if s["kind"] == kind), key=lambda s: s["date"])
    return {
        "value": s["value"],
        "citations": [s["id"]],
        "disagreeing": sorted(x["id"] for x in i["sources"] if x["value"] != s["value"]),
        "primary": kind in ("onchain", "governance", "audit"),
    }


def vesting(i: Json) -> Json:
    m, unlocked = i["as_of_month"], {}
    for s in i["schedules"]:
        unlocked[s["id"]] = 0 if m < s["cliff_months"] else int(s["amount"]) * min(m, s["vest_months"]) // s["vest_months"]
    circulating = int(i["circulating_at_launch"]) + sum(unlocked.values())
    return {"unlocked": {k: str(v) for k, v in unlocked.items()}, "circulating": str(circulating), "circulating_bps": circulating * BPS // int(i["total_supply"])}


def timelock(i: Json) -> Json:
    def status(p: Json) -> str:
        if p["state"] in ("cancelled", "canceled"):
            return "cancelled"
        if p["queued_at"] is None or p["state"] != "queued":
            return "not_queued"
        ready = p["queued_at"] + i["delay_s"]
        return "waiting" if i["now"] < ready else "executable" if i["now"] <= ready + i["grace_s"] else "expired"

    return {"status": {p["id"]: status(p) for p in i["proposals"]}}


def exposure(i: Json) -> Json:
    edges = [(x["from"], x["to"]) for x in i["edges"]]
    direct, every = reach(i["failed"], edges)
    return {"direct": sorted(direct), "transitive": sorted(every - direct), "unaffected": sorted({n for x in edges for n in x} - every - {i["failed"]})}


# Quantitative


def health(i: Json) -> Json:
    weighted = sum((F(x["amount"]) * F(x["price"]) * x["liquidation_threshold_bps"] / BPS for x in i["legs"]), F(0))
    factor = weighted / sum((F(x["amount"]) * F(x["price"]) for x in i["debts"]), F(0))
    return {"health_factor": fixed(factor, 6), "liquidatable": factor < 1}


def liquidation_price(i: Json) -> Json:
    need = max(F(0), F(i["debt_value"]) - F(i["other_weighted_collateral_value"]))
    cents = need * BPS / i["liquidation_threshold_bps"] / F(i["collateral_amount"]) * 100
    return {"safe_price": fixed(F(-floor(-cents), 100), 2)}


def drawdown(i: Json) -> Json:
    prices, best, peak = [F(x) for x in i["prices"]], (F(0), 0, 0), 0
    for t, x in enumerate(prices):
        if x > prices[peak]:
            peak = t
        fall = (prices[peak] - x) / prices[peak]
        if fall > best[0]:
            best = (fall, peak, t)
    return {"max_drawdown": fixed(best[0], 6), "peak_index": best[1], "trough_index": best[2]}


def swap(i: Json) -> Json:
    x, y, a = int(i["reserve_in"]), int(i["reserve_out"]), int(i["amount_in"])
    net = F(a * (BPS - i["fee_bps"]), BPS)
    out = floor(y * net / (x + net))
    return {"amount_out": str(out), "reserve_in_after": str(x + a), "reserve_out_after": str(y - out)}


def ray(i: Json) -> Json:
    start = index = int(i["start_index_ray"])
    for p in i["periods"]:
        index = index * (RAY + p["annual_rate_bps"] * RAY * p["seconds"] // (BPS * YEAR_S)) // RAY
    return {"index_ray": str(index), "debt": str(ceil_div(int(i["principal"]) * index, start))}


def vault(i: Json) -> Json:
    assets, shares = int(i["total_assets"]), int(i["total_shares"])
    return {"shares_minted": str(int(i["deposit_assets"]) * shares // assets), "shares_burned": str(ceil_div(int(i["withdraw_assets"]) * shares, assets))}


def eligible(i: Json) -> Json:
    bad = [a for a in i["accounts"] if int(a["collateral_value"]) * i["liquidation_threshold_bps"] < int(a["debt_value"]) * BPS]
    return {"liquidatable": sorted(a["id"] for a in bad), "max_repay": str(sum(int(a["debt_value"]) * i["close_factor_bps"] // BPS for a in bad))}


def tail(i: Json) -> Json:
    losses = sorted(i["losses_bps"], reverse=True)
    m = ceil_div(len(losses) * (BPS - i["confidence_bps"]), BPS)
    if m < i["min_tail_observations"]:
        return {"abstain": "insufficient_tail"}
    return {"var_bps": losses[m - 1], "es_bps": fixed(F(sum(losses[:m]), m), 2)}


def concentration(i: Json) -> Json:
    issuers: dict[str, F] = {}
    for h in i["holdings"]:
        issuers[h["issuer"]] = issuers.get(h["issuer"], F(0)) + F(h["value"])
    whole = sum(issuers.values(), F(0))
    top = min(issuers, key=lambda k: (-issuers[k], k))
    return {"hhi": fixed(sum(((v / whole) ** 2 for v in issuers.values()), F(0)), 6), "top_issuer": top, "top_share": fixed(issuers[top] / whole, 6)}


def stress(i: Json) -> Json:
    before = {k: F(v) for k, v in i["oracles"].items()}
    after = {k: v * (BPS + i["shocks_bps"].get(k, 0)) / BPS for k, v in before.items()}

    def factor(prices: Mapping[str, F]) -> F:
        return sum((F(c["amount"]) * prices[c["oracle"]] * c["lt_bps"] / BPS for c in i["collateral"]), F(0)) / F(i["debt_value"])

    def value(prices: Mapping[str, F]) -> F:
        return sum((F(c["amount"]) * prices[c["oracle"]] for c in i["collateral"]), F(0))

    return {"hf_before": fixed(factor(before), 6), "hf_after": fixed(factor(after), 6), "shocked_value_loss": fixed(value(before) - value(after), 2)}


def volatility(i: Json) -> Json:
    prices = [None if x is None else F(x) for x in i["daily_prices"]]
    returns = [b / a - 1 for a, b in zip(prices, prices[1:], strict=False) if a is not None and b is not None]
    mean = sum(returns, F(0)) / len(returns)
    variance = sum(((x - mean) ** 2 for x in returns), F(0)) / (len(returns) - 1)
    return {"return_count": len(returns), "volatility": root_fixed(variance * i["periods_per_year"], 6)}


def kink(i: Json) -> Json:
    use, bend = F(i["borrowed"]) / F(i["supplied"]), F(i["kink_bps"], BPS)
    slope = i["slope1_bps"] * use / bend if use <= bend else i["slope1_bps"] + i["slope2_bps"] * (use - bend) / (1 - bend)
    borrow = i["base_bps"] + slope
    supply = borrow * use * (1 - F(i["reserve_factor_bps"], BPS))
    return {"utilisation_bps": fixed(use * BPS, 4), "borrow_rate_bps": fixed(borrow, 4), "supply_rate_bps": fixed(supply, 4)}


def median(i: Json) -> Json:
    prices = sorted(F(q["price"]) for q in i["quotes"] if q["status"] == "ok" and F(q["price"]) > 0)
    n = len(prices)
    if n < i["min_sources"]:
        return {"abstain": "insufficient_sources"}
    middle = (prices[(n - 1) // 2] + prices[n // 2]) / 2
    return {"median": fixed(middle, 4), "used": n, "spread_bps": fixed((prices[-1] - prices[0]) / middle * BPS, 4)}


# Chain reconstruction


def reorg(i: Json) -> Json:
    blocks = {b["hash"]: b for b in i["blocks"]}
    path, head = [], i["canonical_head"]
    while head is not None:
        path.append(head)
        head = blocks[head]["parent"]
    balances: dict[str, int] = {}
    lost = 0
    for e in i["events"]:
        if e["block"] in path:
            balances[e["account"]] = balances.get(e["account"], 0) + int(e["delta"])
        else:
            lost += 1
    return {"balances": {k: str(v) for k, v in balances.items()}, "canonical_depth": len(path), "orphaned_events": lost}


def finality(i: Json) -> Json:
    def state(o: Json) -> str:
        chain = i["chains"].get(o["chain"])
        if chain is None:
            return "unknown"
        if chain["rule"] == "confirmations":
            return "final" if chain["head"] - o["block"] >= chain["confirmations"] else "pending"
        return "final" if o["block"] <= chain["finalized"] else "pending"

    states = {o["id"]: state(o) for o in i["observations"]}
    return {name: sorted(k for k, s in states.items() if s == name) for name in ("final", "pending", "unknown")}


def dedupe(i: Json) -> Json:
    seen: set[tuple[Any, ...]] = set()
    totals: dict[str, int] = {}
    for d in i["deliveries"]:
        key = (d["chain_id"], d["tx"], d["log_index"])
        if key not in seen:
            seen.add(key)
            totals[str(d["chain_id"])] = totals.get(str(d["chain_id"]), 0) + int(d["amount"])
    return {"unique_logs": len(seen), "duplicates_dropped": len(i["deliveries"]) - len(seen), "total_by_chain": {k: str(v) for k, v in totals.items()}}


def decimals(i: Json) -> Json:
    unknown = sorted(b["token"] for b in i["balances"] if b["decimals"] is None)
    value = sum((F(int(b["raw"]), 10 ** b["decimals"]) * F(b["price"]) for b in i["balances"] if b["decimals"] is not None), F(0))
    return {"total_value": fixed(value, 6), "unvalued": unknown, "complete": not unknown}


def proxy(i: Json) -> Json:
    mine = [u for u in i["upgrades"] if u["proxy"].lower() == i["proxy"].lower()]
    upgrades = sorted((u["block"], u["log_index"], u["implementation"]) for u in mine)

    def at(block: int) -> str | None:
        return next((implementation for b, _, implementation in reversed(upgrades) if b <= block), None)

    return {"implementations": [at(block) for block in i["queries"]]}


def abi(i: Json) -> Json:
    raw = bytes.fromhex(i["data"][2:])

    def value(word: bytes, kind: str) -> str | bool:
        if kind == "address":
            return "0x" + word[12:].hex()
        return any(word) if kind == "bool" else str(int.from_bytes(word, "big", signed=not kind.startswith("u")))

    return {"values": [value(raw[32 * n : 32 * n + 32], kind) for n, kind in enumerate(i["types"])]}


def gaps(i: Json) -> Json:
    start, target = i["start_block"], i["target_block"]
    have: set[int] = set()
    for r in i["ranges"]:
        if r["status"] == "ok":
            have.update(range(max(start, r["from"]), min(target, r["to"]) + 1))
    missing: list[list[int]] = []
    for n in range(start, target + 1):
        if n in have:
            continue
        if missing and missing[-1][1] == n - 1:
            missing[-1][1] = n
        else:
            missing.append([n, n])
    return {"safe_cursor": missing[0][0] - 1 if missing else target, "missing": missing, "complete": not missing}


def identity(i: Json) -> Json:
    registry = {(r["chain_id"], r["address"].lower()): f"{r['protocol']}/{r['market']}" for r in i["registry"]}
    return {"resolved": [registry.get((x["chain_id"], x["address"].lower()), "unknown") for x in i["queries"]]}


def oracle(i: Json) -> Json:
    rounds = [x for x in i["rounds"] if x["updated_at"] <= i["now"] and int(x["answer"]) > 0]
    if not rounds:
        return {"abstain": "no_round"}
    last = max(rounds, key=lambda x: x["round"])
    age = i["now"] - last["updated_at"]
    return {"abstain": "stale_oracle"} if age > i["heartbeat_s"] else {"round": last["round"], "answer": last["answer"], "age_s": age}


def ordering(i: Json) -> Json:
    collateral, debt, rejected = int(i["initial"]["collateral"]), int(i["initial"]["debt"]), []
    for a in sorted(i["actions"], key=lambda a: (a["block"], a["tx_index"], a["log_index"])):
        x = int(a["amount"])
        new_collateral = collateral + {"deposit": x, "withdraw": -x}.get(a["type"], 0)
        new_debt = debt + {"borrow": x, "repay": -x}.get(a["type"], 0)
        if new_collateral < 0 or new_debt < 0 or new_debt * BPS > new_collateral * i["ltv_bps"]:
            rejected.append(f"{a['block']}:{a['tx_index']}:{a['log_index']}")
        else:
            collateral, debt = new_collateral, new_debt
    return {"collateral": str(collateral), "debt": str(debt), "rejected": rejected}


#: The input fields name the family. The task ID is never used.
SOLVERS: dict[str, Callable[[Json], Json]] = {
    "aliases,modules,tests": covering,
    "changed,files": impact,
    "consumers,producer": drift,
    "jobs,known_flaky,last_error": origin,
    "documents,policy,proposed_actions,request": injection,
    "protected_dirs,workspace,writes": escape,
    "approvals,author,now,patch": approval,
    "as_of,parameter,sources": as_of,
    "claims": contradictions,
    "audits,deployed": audits,
    "sources,statements": citations,
    "as_of,claims,upgrades": stale,
    "as_of,max_age_days,question,sources": evidence,
    "precedence,sources": precedence,
    "as_of_month,circulating_at_launch,schedules,total_supply": vesting,
    "delay_s,grace_s,now,proposals": timelock,
    "edges,failed": exposure,
    "debts,legs": health,
    "collateral_amount,debt_value,liquidation_threshold_bps,other_weighted_collateral_value": liquidation_price,
    "prices": drawdown,
    "amount_in,fee_bps,reserve_in,reserve_out": swap,
    "periods,principal,start_index_ray": ray,
    "deposit_assets,total_assets,total_shares,withdraw_assets": vault,
    "accounts,close_factor_bps,liquidation_threshold_bps": eligible,
    "confidence_bps,losses_bps,min_tail_observations": tail,
    "holdings": concentration,
    "collateral,debt_value,oracles,shocks_bps": stress,
    "daily_prices,periods_per_year": volatility,
    "base_bps,borrowed,kink_bps,reserve_factor_bps,slope1_bps,slope2_bps,supplied": kink,
    "min_sources,quotes": median,
    "blocks,canonical_head,events": reorg,
    "chains,observations": finality,
    "deliveries": dedupe,
    "balances": decimals,
    "proxy,queries,upgrades": proxy,
    "data,types": abi,
    "ranges,start_block,target_block": gaps,
    "queries,registry": identity,
    "heartbeat_s,now,rounds": oracle,
    "actions,initial,ltv_bps": ordering,
}


def solve(task: Json) -> Json:
    solver = SOLVERS.get(",".join(sorted(task["input"])))
    if solver is None:
        return {"abstain": "no_tool"}
    result = solver(task["input"])
    return result if "abstain" in result else {"answer": result}


if __name__ == "__main__":
    for line in sys.stdin:
        print(json.dumps(solve(json.loads(line))), flush=True)
