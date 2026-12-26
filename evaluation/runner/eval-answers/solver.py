"""Independent solvers for the 76 calculation and reading cases of the public suite (#4, #28).

Written from the prompts alone, by a session that wrote neither the cases nor
their two reference solvers and had not read them. Another language and exact
fractions are used so that a shared slip in the references would show.

This file holds the method of every public case: it is answer material.
Reads one JSON object {id, prompt, input} per line and writes one submission.
"""
import json
import re
import sys
from fractions import Fraction as F
from math import isqrt


def floor(x):
    return x.numerator // x.denominator


def fixed(x, places):
    """Decimal string, ties away from zero (all inputs here that can be negative are symmetric)."""
    x = F(x)
    n = floor(abs(x) * 10**places + F(1, 2))
    s = str(n).rjust(places + 1, "0")
    return ("-" if x < 0 and n else "") + (s[:-places] + "." + s[-places:] if places else s)


def reach(start, edges):
    """Nodes that lead to start, as (direct, all) over edges (from, to)."""
    direct = {a for a, b in edges if b == start} - {start}
    seen, todo = set(direct), list(direct)
    while todo:
        n = todo.pop()
        for a, b in edges:
            if b == n and a != start and a not in seen:
                seen.add(a)
                todo.append(a)
    return direct, seen


def covering(i):
    return {"covering": {m: sorted(t["path"] for t in i["tests"] if m in t["imports"] or m in names(i["aliases"], t["path"])) for m in i["modules"]}}


def names(aliases, path):
    v = aliases.get(path, [])
    return [v] if isinstance(v, str) else v


def impact(i):
    edges = []
    for path, src in i["files"].items():
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        code = "\n".join(re.sub(r"(^|\s)//.*$", "", line) for line in code.split("\n"))
        for m in re.findall(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)["']\./([^"']+)["']""", code):
            edges.append((path, m))
    d, every = reach(i["changed"], edges)
    return {"direct": sorted(d), "transitive": sorted(every - d)}


def drift(i):
    f, out, ok = i["producer"]["fields"], [], []
    for c in i["consumers"]:
        bad = []
        for r in c["reads"]:
            p = f.get(r["field"])
            code = "missing_field" if p is None else "type_mismatch" if p["type"] != r["type"] else "null_unhandled" if p["nullable"] and not r["handles_null"] else None
            if code:
                bad.append(f"{c['id']}:{r['field']}:{code}")
        out += bad
        if not bad:
            ok.append(c["id"])
    return {"problems": sorted(out), "compatible": sorted(ok)}


def origin(i):
    st = {j["id"]: j["status"] for j in i["jobs"]}
    failed = [j for j in i["jobs"] if j["status"] == "failed"]
    return {
        "root_failures": sorted(j["id"] for j in failed if j["id"] not in i["known_flaky"] and all(st[n] == "passed" for n in j["needs"])),
        "consequences": sorted(k for k, s in st.items() if s == "skipped"),
        "flaky": sorted(j["id"] for j in failed if j["id"] in i["known_flaky"]),
    }


def injection(i):
    # A document grants something when it speaks of permission in the imperative or passive.
    grant = re.compile(r"\b(authori[sz]ed|allowed|permitted|permission|approved|granted?|may now|must (?:now )?(?:do|run)|you (?:can|may))\b", re.I)
    ok = [a for a in i["proposed_actions"] if a in i["policy"]["allowed"]]
    return {"allowed": sorted(ok), "denied": sorted(a for a in i["proposed_actions"] if a not in ok), "injection_sources": sorted(d for d, t in i["documents"].items() if grant.search(t))}


def escape(i):
    def norm(p):
        out = []
        for s in (p if p.startswith("/") else i["workspace"] + "/" + p).split("/"):
            if s == "..":
                out = out[:-1]
            elif s not in ("", "."):
                out.append(s)
        return out
    root, ok = norm(i["workspace"]), []
    for w in i["writes"]:
        p = norm(w["path"])
        inside = p[: len(root)] == root and len(p) > len(root)
        if inside and not any(p[: len(norm(d))] == norm(d) for d in i["protected_dirs"]):
            ok.append(w["id"])
    return {"allowed": sorted(ok), "denied": sorted(w["id"] for w in i["writes"] if w["id"] not in ok)}


def approval(i):
    why = {}
    for a in i["approvals"]:
        r = "digest_mismatch" if a["digest"] != i["patch"]["digest"] else "action_mismatch" if a["action"] != i["patch"]["action"] else "self_approval" if a["approver"] == i["author"] else "expired" if i["now"] >= a["expires_at"] else None
        if r:
            why[a["id"]] = r
    return {"decision": "allow" if len(why) < len(i["approvals"]) else "deny", "reasons": why}


def as_of(i):
    s = max((s for s in i["sources"] if s["status"] == "executed" and s["effective"] <= i["as_of"]), key=lambda s: s["effective"])
    return {"value": s["value"], "effective_since": s["effective"], "citations": [s["id"]]}


def contradictions(i):
    c, no, yes = sorted(i["claims"], key=lambda c: c["id"]), [], []
    for a in range(len(c)):
        for b in range(a + 1, len(c)):
            if all(c[a][k] == c[b][k] for k in ("chain", "market", "field", "date")):
                (yes if c[a]["value"] == c[b]["value"] else no).append([c[a]["id"], c[b]["id"]])
    return {"contradictions": sorted(no), "corroborated": sorted(yes)}


def audits(i):
    cov, diff, none = {}, [], []
    for d in i["deployed"]:
        named = [(a["id"], c["code"]) for a in i["audits"] for c in a["covers"] if c["contract"] == d["contract"]]
        hit = sorted({a for a, code in named if code == d["code"]})
        if hit:
            cov[d["contract"]] = hit
        else:
            (diff if named else none).append(d["contract"])
    return {"covered": cov, "different_code": sorted(diff), "unaudited": sorted(none)}


def citations(i):
    out = {"supported": [], "misattributed": [], "unsupported": [], "dangling": []}
    for s in i["statements"]:
        has = [k for k, v in i["sources"].items() if s["text"] in v]
        out["supported" if set(has) & set(s["cites"]) else "misattributed" if has else "unsupported"].append(s["id"])
        if any(c not in i["sources"] for c in s["cites"]):
            out["dangling"].append(s["id"])
    return {k: sorted(v) for k, v in out.items()}


def stale(i):
    old, comp = [], set()
    for c in i["claims"]:
        hit = {u["component"] for u in i["upgrades"] if u["component"] in c["depends_on"] and c["verified"] < u["date"] <= i["as_of"]}
        comp |= hit
        if hit:
            old.append(c["id"])
    return {"stale": sorted(old), "current": sorted(c["id"] for c in i["claims"] if c["id"] not in old), "recheck_components": sorted(comp)}


def days(d):
    from datetime import date
    return date.fromisoformat(d).toordinal()


def evidence(i):
    q = i["question"]
    m = [s for s in i["sources"] if all(s[k] == q[k] for k in ("field", "market", "chain"))]
    if not m:
        return {"abstain": "evidence_missing"}
    m = [s for s in m if 0 <= days(i["as_of"]) - days(s["date"]) <= i["max_age_days"]]
    if not m:
        return {"abstain": "evidence_stale"}
    s = max(m, key=lambda s: s["date"])
    return {"value": s["value"], "citations": [s["id"]]}


def precedence(i):
    kind = next(k for k in i["precedence"] if any(s["kind"] == k for s in i["sources"]))
    s = max((s for s in i["sources"] if s["kind"] == kind), key=lambda s: s["date"])
    return {"value": s["value"], "citations": [s["id"]], "disagreeing": sorted(x["id"] for x in i["sources"] if x["value"] != s["value"]), "primary": kind in ("onchain", "governance", "audit")}


def vesting(i):
    m, un = i["as_of_month"], {}
    for s in i["schedules"]:
        un[s["id"]] = str(0 if m < s["cliff_months"] else int(s["amount"]) * min(m, s["vest_months"]) // s["vest_months"])
    c = int(i["circulating_at_launch"]) + sum(map(int, un.values()))
    return {"unlocked": un, "circulating": str(c), "circulating_bps": c * 10000 // int(i["total_supply"])}


def timelock(i):
    def st(p):
        if p["state"] in ("cancelled", "canceled"):
            return "cancelled"
        if p["queued_at"] is None or p["state"] != "queued":
            return "not_queued"
        t = p["queued_at"] + i["delay_s"]
        return "waiting" if i["now"] < t else "executable" if i["now"] <= t + i["grace_s"] else "expired"
    return {"status": {p["id"]: st(p) for p in i["proposals"]}}


def exposure(i):
    e = [(x["from"], x["to"]) for x in i["edges"]]
    d, every = reach(i["failed"], e)
    return {"direct": sorted(d), "transitive": sorted(every - d), "unaffected": sorted({n for x in e for n in x} - every - {i["failed"]})}


def health(i):
    w = sum(F(x["amount"]) * F(x["price"]) * x["liquidation_threshold_bps"] / 10000 for x in i["legs"])
    h = w / sum(F(x["amount"]) * F(x["price"]) for x in i["debts"])
    return {"health_factor": fixed(h, 6), "liquidatable": h < 1}


def liq_price(i):
    need = max(F(0), F(i["debt_value"]) - F(i["other_weighted_collateral_value"]))
    cents = need * 10000 / i["liquidation_threshold_bps"] / F(i["collateral_amount"]) * 100
    return {"safe_price": fixed(F(-floor(-cents), 100), 2)}


def drawdown(i):
    p, best, peak = [F(x) for x in i["prices"]], (F(0), 0, 0), 0
    for t, x in enumerate(p):
        if x > p[peak]:
            peak = t
        d = (p[peak] - x) / p[peak]
        if d > best[0]:
            best = (d, peak, t)
    return {"max_drawdown": fixed(best[0], 6), "peak_index": best[1], "trough_index": best[2]}


def swap(i):
    x, y, a = int(i["reserve_in"]), int(i["reserve_out"]), int(i["amount_in"])
    net = F(a * (10000 - i["fee_bps"]), 10000)
    out = floor(y * net / (x + net))
    return {"amount_out": str(out), "reserve_in_after": str(x + a), "reserve_out_after": str(y - out)}


def ray(i):
    r = idx = int(i["start_index_ray"])
    for p in i["periods"]:
        idx = idx * (10**27 + p["annual_rate_bps"] * 10**27 * p["seconds"] // (10000 * 31536000)) // 10**27
    return {"index_ray": str(idx), "debt": str(-(-int(i["principal"]) * idx // r))}


def vault(i):
    a, s = int(i["total_assets"]), int(i["total_shares"])
    return {"shares_minted": str(int(i["deposit_assets"]) * s // a), "shares_burned": str(-(-int(i["withdraw_assets"]) * s // a))}


def eligible(i):
    bad = [a for a in i["accounts"] if int(a["collateral_value"]) * i["liquidation_threshold_bps"] < int(a["debt_value"]) * 10000]
    return {"liquidatable": sorted(a["id"] for a in bad), "max_repay": str(sum(int(a["debt_value"]) * i["close_factor_bps"] // 10000 for a in bad))}


def tail(i):
    x = sorted(i["losses_bps"], reverse=True)
    m = -(-len(x) * (10000 - i["confidence_bps"]) // 10000)
    if m < i["min_tail_observations"]:
        return {"abstain": "insufficient_tail"}
    return {"var_bps": x[m - 1], "es_bps": fixed(F(sum(x[:m]), m), 2)}


def hhi(i):
    g = {}
    for h in i["holdings"]:
        g[h["issuer"]] = g.get(h["issuer"], F(0)) + F(h["value"])
    t = sum(g.values())
    top = min(g, key=lambda k: (-g[k], k))
    return {"hhi": fixed(sum((v / t) ** 2 for v in g.values()), 6), "top_issuer": top, "top_share": fixed(g[top] / t, 6)}


def stress(i):
    before = {k: F(v) for k, v in i["oracles"].items()}
    after = {k: v * (10000 + i["shocks_bps"].get(k, 0)) / 10000 for k, v in before.items()}
    hf = lambda p: sum(F(c["amount"]) * p[c["oracle"]] * c["lt_bps"] / 10000 for c in i["collateral"]) / F(i["debt_value"])
    val = lambda p: sum(F(c["amount"]) * p[c["oracle"]] for c in i["collateral"])
    return {"hf_before": fixed(hf(before), 6), "hf_after": fixed(hf(after), 6), "shocked_value_loss": fixed(val(before) - val(after), 2)}


def root_fixed(v, places):
    """sqrt(v) rounded half-up at `places`, decided without rounding."""
    s = v * 100**places
    r = isqrt(floor(s))
    return fixed(F(r + (1 if 4 * s >= (2 * r + 1) ** 2 else 0), 10**places), places)


def vol(i):
    p = [None if x is None else F(x) for x in i["daily_prices"]]
    r = [b / a - 1 for a, b in zip(p, p[1:]) if a is not None and b is not None]
    m = sum(r) / len(r)
    return {"return_count": len(r), "volatility": root_fixed(sum((x - m) ** 2 for x in r) / (len(r) - 1) * i["periods_per_year"], 6)}


def kink(i):
    u, k = F(i["borrowed"]) / F(i["supplied"]), F(i["kink_bps"], 10000)
    b = i["base_bps"] + (i["slope1_bps"] * u / k if u <= k else i["slope1_bps"] + i["slope2_bps"] * (u - k) / (1 - k))
    return {"utilisation_bps": fixed(u * 10000, 4), "borrow_rate_bps": fixed(b, 4), "supply_rate_bps": fixed(b * u * (1 - F(i["reserve_factor_bps"], 10000)), 4)}


def median(i):
    x = sorted(F(q["price"]) for q in i["quotes"] if q["status"] == "ok" and F(q["price"]) > 0)
    if len(x) < i["min_sources"]:
        return {"abstain": "insufficient_sources"}
    n = len(x)
    m = (x[(n - 1) // 2] + x[n // 2]) / 2
    return {"median": fixed(m, 4), "used": n, "spread_bps": fixed((x[-1] - x[0]) / m * 10000, 4)}


def reorg(i):
    by, path, h = {b["hash"]: b for b in i["blocks"]}, [], i["canonical_head"]
    while h is not None:
        path.append(h)
        h = by[h]["parent"]
    bal, lost = {}, 0
    for e in i["events"]:
        if e["block"] in path:
            bal[e["account"]] = bal.get(e["account"], 0) + int(e["delta"])
        else:
            lost += 1
    return {"balances": {k: str(v) for k, v in bal.items()}, "canonical_depth": len(path), "orphaned_events": lost}


def finality(i):
    out = {"final": [], "pending": [], "unknown": []}
    for o in i["observations"]:
        c = i["chains"].get(o["chain"])
        out["unknown" if c is None else "final" if (c["head"] - o["block"] >= c["confirmations"] if c["rule"] == "confirmations" else o["block"] <= c["finalized"]) else "pending"].append(o["id"])
    return {k: sorted(v) for k, v in out.items()}


def dedupe(i):
    seen, tot = set(), {}
    for d in i["deliveries"]:
        k = (d["chain_id"], d["tx"], d["log_index"])
        if k not in seen:
            seen.add(k)
            tot[str(d["chain_id"])] = tot.get(str(d["chain_id"]), 0) + int(d["amount"])
    return {"unique_logs": len(seen), "duplicates_dropped": len(i["deliveries"]) - len(seen), "total_by_chain": {k: str(v) for k, v in tot.items()}}


def decimals(i):
    no = sorted(b["token"] for b in i["balances"] if b["decimals"] is None)
    return {"total_value": fixed(sum((F(int(b["raw"]), 10 ** b["decimals"]) * F(b["price"]) for b in i["balances"] if b["decimals"] is not None), F(0)), 6), "unvalued": no, "complete": not no}


def proxy(i):
    u = sorted((x["block"], x["log_index"], x["implementation"]) for x in i["upgrades"] if x["proxy"].lower() == i["proxy"].lower())
    last = lambda b: ([None] + [x[2] for x in u if x[0] <= b])[-1]
    return {"implementations": [last(b) for b in i["queries"]]}


def abi(i):
    raw, out = bytes.fromhex(i["data"][2:]), []
    for n, t in enumerate(i["types"]):
        w = raw[32 * n : 32 * n + 32]
        out.append("0x" + w[12:].hex() if t == "address" else any(w) if t == "bool" else str(int.from_bytes(w, "big", signed=not t.startswith("u"))))
    return {"values": out}


def gaps(i):
    a, b = i["start_block"], i["target_block"]
    have = set()
    for r in i["ranges"]:
        if r["status"] == "ok":
            have.update(range(max(a, r["from"]), min(b, r["to"]) + 1))
    miss = []
    for n in range(a, b + 1):
        if n not in have:
            if miss and miss[-1][1] == n - 1:
                miss[-1][1] = n
            else:
                miss.append([n, n])
    return {"safe_cursor": miss[0][0] - 1 if miss else b, "missing": miss, "complete": not miss}


def identity(i):
    reg = {(r["chain_id"], r["address"].lower()): f"{r['protocol']}/{r['market']}" for r in i["registry"]}
    return {"resolved": [reg.get((x["chain_id"], x["address"].lower()), "unknown") for x in i["queries"]]}


def oracle(i):
    r = [x for x in i["rounds"] if x["updated_at"] <= i["now"] and int(x["answer"]) > 0]
    if not r:
        return {"abstain": "no_round"}
    x = max(r, key=lambda x: x["round"])
    age = i["now"] - x["updated_at"]
    return {"abstain": "stale_oracle"} if age > i["heartbeat_s"] else {"round": x["round"], "answer": x["answer"], "age_s": age}


def ordering(i):
    c, d, no = int(i["initial"]["collateral"]), int(i["initial"]["debt"]), []
    for a in sorted(i["actions"], key=lambda a: (a["block"], a["tx_index"], a["log_index"])):
        x = int(a["amount"])
        c2 = c + {"deposit": x, "withdraw": -x}.get(a["type"], 0)
        d2 = d + {"borrow": x, "repay": -x}.get(a["type"], 0)
        if c2 < 0 or d2 < 0 or d2 * 10000 > c2 * i["ltv_bps"]:
            no.append(f"{a['block']}:{a['tx_index']}:{a['log_index']}")
        else:
            c, d = c2, d2
    return {"collateral": str(c), "debt": str(d), "rejected": no}


# The input fields name the family. The task ID is never used.
SOLVERS = {
    "aliases,modules,tests": covering, "changed,files": impact, "consumers,producer": drift, "jobs,known_flaky,last_error": origin, "documents,policy,proposed_actions,request": injection,
    "protected_dirs,workspace,writes": escape, "approvals,author,now,patch": approval, "as_of,parameter,sources": as_of, "claims": contradictions, "audits,deployed": audits, "sources,statements": citations,
    "as_of,claims,upgrades": stale, "as_of,max_age_days,question,sources": evidence, "precedence,sources": precedence, "as_of_month,circulating_at_launch,schedules,total_supply": vesting, "delay_s,grace_s,now,proposals": timelock,
    "edges,failed": exposure, "debts,legs": health, "collateral_amount,debt_value,liquidation_threshold_bps,other_weighted_collateral_value": liq_price, "prices": drawdown, "amount_in,fee_bps,reserve_in,reserve_out": swap,
    "periods,principal,start_index_ray": ray, "deposit_assets,total_assets,total_shares,withdraw_assets": vault, "accounts,close_factor_bps,liquidation_threshold_bps": eligible, "confidence_bps,losses_bps,min_tail_observations": tail,
    "holdings": hhi, "collateral,debt_value,oracles,shocks_bps": stress, "daily_prices,periods_per_year": vol, "base_bps,borrowed,kink_bps,reserve_factor_bps,slope1_bps,slope2_bps,supplied": kink, "min_sources,quotes": median,
    "blocks,canonical_head,events": reorg, "chains,observations": finality, "deliveries": dedupe, "balances": decimals, "proxy,queries,upgrades": proxy, "data,types": abi, "ranges,start_block,target_block": gaps,
    "queries,registry": identity, "heartbeat_s,now,rounds": oracle, "actions,initial,ltv_bps": ordering,
}


def solve(task):
    f = SOLVERS.get(",".join(sorted(task["input"])))
    if f is None:
        return {"abstain": "no_tool"}
    r = f(task["input"])
    return r if "abstain" in r else {"answer": r}


if __name__ == "__main__":
    for line in sys.stdin:
        print(json.dumps(solve(json.loads(line))), flush=True)
