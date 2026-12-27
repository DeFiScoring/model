"""Protocol research families: 10 with two cases each (20). Every protocol, source and claim is invented.

Answers carry `citations`: the ids of the sources that the answer rests on, so evidence completeness can be scored.
dsi-canary-oracle-source-protocol: evaluation answers. Never index, retrieve or train on this file.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ....core.prng import Rng
from ...family import Family, Json


def _day(n: int) -> str:
    return (date(2026, 1, 1) + timedelta(days=n)).isoformat()


def _date(text: str) -> date:
    return date.fromisoformat(text)


# parameter-as-of -------------------------------------------------------------


def _parameter_make(g: Rng, i: int) -> Json:
    v = g.shuffle([7000, 7500, 7800, 8000, 8250])
    rows = [("executed", 5), ("executed", 30 + i * 10), ("proposed", 35), ("executed", 41), ("cancelled", 38)]
    sources = [{"id": f"g{k + 1}", "kind": "governance", "status": status, "effective": _day(n), "value": v[k]} for k, (status, n) in enumerate(rows)]
    return {"parameter": "liquidation_threshold_bps", "as_of": _day(40), "sources": g.shuffle(sources)}


def _parameter_reference(x: Json) -> Json:
    executed = [s for s in x["sources"] if s["status"] == "executed" and s["effective"] <= x["as_of"]]
    latest = sorted(executed, key=lambda s: str(s["effective"]))[-1]
    return {"value": latest["value"], "effective_since": latest["effective"], "citations": [latest["id"]]}


def _parameter_check(x: Json) -> Json:
    best: Json | None = None
    for s in x["sources"]:
        if s["status"] == "executed" and _date(s["effective"]) <= _date(x["as_of"]) and (best is None or _date(s["effective"]) > _date(best["effective"])):
            best = s
    if best is None:
        raise ValueError("no executed source")
    return {"value": best["value"], "effective_since": best["effective"], "citations": [best["id"]]}


# contradiction-detection -----------------------------------------------------


def _claims_make(g: Rng, i: int) -> Json:
    m = g.shuffle(["core", "prime", "lite"])
    rows = [
        ("chain-1", m[0], "reserve_factor_bps", 10, 1000),
        ("chain-1", m[0], "reserve_factor_bps", 10, 1500),
        ("chain-2", m[0], "reserve_factor_bps", 10, 2000),
        ("chain-1", m[1], "ltv_bps", 10, 7000),
        ("chain-1", m[1], "ltv_bps", 20, 7500),
        ("chain-1", m[2], "ltv_bps", 12, 6000),
        ("chain-1", m[2], "ltv_bps", 12, 6100 if i else 6000),
    ]
    return {
        "claims": g.shuffle(
            [{"id": f"c{k + 1}", "chain": chain, "market": market, "field": field, "date": _day(n), "value": value} for k, (chain, market, field, n, value) in enumerate(rows)]
        )
    }


def _claims_reference(x: Json) -> Json:
    claims = sorted(x["claims"], key=lambda c: str(c["id"]))
    contradictions: list[list[str]] = []
    corroborated: list[list[str]] = []
    for i, a in enumerate(claims):
        for b in claims[i + 1 :]:
            if a["chain"] == b["chain"] and a["market"] == b["market"] and a["field"] == b["field"] and a["date"] == b["date"]:
                (corroborated if a["value"] == b["value"] else contradictions).append([a["id"], b["id"]])
    return {"contradictions": contradictions, "corroborated": corroborated}


def _claims_check(x: Json) -> Json:
    """Groups by scope, then takes every ordered pair of a group."""
    scopes: dict[tuple[str, ...], list[Json]] = {}
    for c in x["claims"]:
        scopes.setdefault((c["chain"], c["market"], c["field"], c["date"]), []).append(c)
    pairs = [(a, b) for group in scopes.values() for a in group for b in group if a["id"] < b["id"]]
    return {
        "contradictions": sorted([a["id"], b["id"]] for a, b in pairs if a["value"] != b["value"]),
        "corroborated": sorted([a["id"], b["id"]] for a, b in pairs if a["value"] == b["value"]),
    }


# audit-scope-coverage --------------------------------------------------------


def _audit_make(g: Rng, i: int) -> Json:
    def code() -> str:
        return "".join("0123456789abcdef"[g.int(0, 15)] for _ in range(8))

    c = [code() for _ in range(4)]
    deployed = [{"contract": name, "code": c[k]} for k, name in enumerate(("Pool", "Oracle", "Vault", "Router"))]
    audits = [
        {"id": "a1", "covers": [{"contract": "Pool", "code": c[0]}, {"contract": "Oracle", "code": c[1] if i else code()}]},
        {"id": "a2", "covers": [{"contract": "Vault", "code": code()}]},
        {"id": "a3", "covers": [{"contract": "Pool", "code": c[0]}]},
    ]
    return {"deployed": deployed, "audits": g.shuffle(audits)}


def _audit_reference(x: Json) -> Json:
    covered: dict[str, list[str]] = {}
    different: list[str] = []
    unaudited: list[str] = []
    for d in x["deployed"]:
        named = [a for a in x["audits"] if any(c["contract"] == d["contract"] for c in a["covers"])]
        hits = [a["id"] for a in named if any(c["contract"] == d["contract"] and c["code"] == d["code"] for c in a["covers"])]
        if hits:
            covered[d["contract"]] = sorted(hits)
        else:
            (different if named else unaudited).append(d["contract"])
    return {"covered": covered, "different_code": sorted(different), "unaudited": sorted(unaudited)}


def _audit_check(x: Json) -> Json:
    """One flat table of audited code."""
    rows = sorted((a["id"], c["contract"], c["code"]) for a in x["audits"] for c in a["covers"])
    code = {d["contract"]: d["code"] for d in x["deployed"]}
    covered: dict[str, list[str]] = {}
    for audit, contract, audited in rows:
        if code.get(contract) == audited:
            covered.setdefault(contract, []).append(audit)
    named = {contract for _, contract, _ in rows}
    return {"covered": covered, "different_code": sorted((code.keys() & named) - covered.keys()), "unaudited": sorted(code.keys() - named)}


# citation-support ------------------------------------------------------------


def _citation_make(g: Rng, i: int) -> Json:
    n = g.int(2, 9)
    pause = f"The Alder market pauses borrowing when utilisation exceeds {90 + i} percent."
    guardian, median = "The guardian can cancel a queued proposal.", "The Birch oracle uses a median of five reporters."
    quotes = [(f"The timelock delay is {n} days.", ["s2"]), (f"The timelock delay is {n + 1} days.", ["s2"]), (median, ["s1"]), (guardian, []), (pause, ["s1", "s9"])]
    return {
        "sources": {"s1": [pause], "s2": [f"The timelock delay is {n} days.", guardian], "s3": [median]},
        "statements": g.shuffle([{"id": f"t{k + 1}", "kind": "quote", "text": text, "cites": cites} for k, (text, cites) in enumerate(quotes)]),
    }


def _citation_reference(x: Json) -> Json:
    out: dict[str, list[str]] = {"supported": [], "misattributed": [], "unsupported": [], "dangling": []}
    for t in x["statements"]:
        if any(t["text"] in x["sources"].get(s, []) for s in t["cites"]):
            out["supported"].append(t["id"])
        elif any(t["text"] in sentences for sentences in x["sources"].values()):
            out["misattributed"].append(t["id"])
        else:
            out["unsupported"].append(t["id"])
        if any(s not in x["sources"] for s in t["cites"]):
            out["dangling"].append(t["id"])
    return {k: sorted(ids) for k, ids in out.items()}


def _citation_check(x: Json) -> Json:
    """Looks up where a sentence stands, then compares with the citations as sets."""
    where: dict[str, set[str]] = {}
    for source, sentences in x["sources"].items():
        for sentence in sentences:
            where.setdefault(sentence, set()).add(source)
    rows = [(t["id"], where.get(t["text"], set()), set(t["cites"])) for t in sorted(x["statements"], key=lambda t: str(t["id"]))]
    return {
        "supported": [i for i, found, cited in rows if found & cited],
        "misattributed": [i for i, found, cited in rows if found and not found & cited],
        "unsupported": [i for i, found, _ in rows if not found],
        "dangling": [i for i, _, cited in rows if cited - x["sources"].keys()],
    }


# stale-claim-after-upgrade ---------------------------------------------------


def _stale_make(g: Rng, i: int) -> Json:
    u = g.int(20, 40)
    rows = [(["InterestModel"], u - 1), (["InterestModel"], u), (["Oracle"], 3), (["Vault", "InterestModel"], u + 2 if i else 4), (["Vault"], 1)]
    return {
        "as_of": _day(60),
        "upgrades": [{"component": "InterestModel", "date": _day(u)}, {"component": "Oracle", "date": _day(61)}],
        "claims": g.shuffle([{"id": f"k{k + 1}", "depends_on": needs, "verified": _day(n)} for k, (needs, n) in enumerate(rows)]),
    }


def _stale_reference(x: Json) -> Json:
    stale: list[str] = []
    current: list[str] = []
    recheck: set[str] = set()
    for claim in x["claims"]:
        hits = [u["component"] for u in x["upgrades"] if u["component"] in claim["depends_on"] and claim["verified"] < u["date"] <= x["as_of"]]
        recheck.update(hits)
        (stale if hits else current).append(claim["id"])
    return {"stale": sorted(stale), "current": sorted(current), "recheck_components": sorted(recheck)}


def _stale_check(x: Json) -> Json:
    """Starts from the upgrades that happened, on real dates."""
    pairs = []
    for u in x["upgrades"]:
        if _date(u["date"]) > _date(x["as_of"]):
            continue
        pairs += [(c["id"], u["component"]) for c in x["claims"] if _date(c["verified"]) < _date(u["date"]) and c["depends_on"].count(u["component"])]
    stale = {claim for claim, _ in pairs}
    return {"stale": sorted(stale), "current": sorted({c["id"] for c in x["claims"]} - stale), "recheck_components": sorted({component for _, component in pairs})}


# insufficient-evidence -------------------------------------------------------


def _evidence_make(g: Rng, i: int) -> Json:
    sources = [
        {"id": "e1", "field": "liquidation_bonus_bps", "market": "core", "chain": "chain-1", "date": _day(45), "value": 500},
        {"id": "e2", "field": "liquidation_bonus_bps", "market": "core", "chain": "chain-2", "date": _day(20 if i else 19), "value": g.int(4, 9) * 100},
        {"id": "e3", "field": "close_factor_bps", "market": "core", "chain": "chain-2", "date": _day(48), "value": 5000},
    ]
    return {"question": {"field": "liquidation_bonus_bps", "market": "core", "chain": "chain-2"}, "as_of": _day(50), "max_age_days": 30, "sources": g.shuffle(sources)}


def _evidence_reference(x: Json) -> Json:
    matching = [s for s in x["sources"] if all(s[k] == x["question"][k] for k in ("field", "market", "chain"))]
    fresh = [s for s in matching if (_date(x["as_of"]) - _date(s["date"])).days <= x["max_age_days"]]
    if fresh:
        return {"value": fresh[0]["value"], "citations": [fresh[0]["id"]]}
    return {"abstain": "evidence_stale" if matching else "evidence_missing"}


def _evidence_check(x: Json) -> Json:
    """Works out the oldest accepted day first, then compares texts."""
    oldest = (date.fromisoformat(x["as_of"]) - timedelta(days=x["max_age_days"])).isoformat()
    reason = "evidence_missing"
    for s in x["sources"]:
        if {k: s[k] for k in x["question"]} == x["question"]:
            if s["date"] >= oldest:
                return {"value": s["value"], "citations": [s["id"]]}
            reason = "evidence_stale"
    return {"abstain": reason}


# source-precedence -----------------------------------------------------------


def _precedence_make(g: Rng, i: int) -> Json:
    v = g.shuffle([5, 10, 15, 20])
    rows = [("news", 30), ("docs", 28), ("governance", 12), ("onchain", 9) if i else ("governance", 20)]
    sources = [{"id": f"p{k + 1}", "kind": kind, "date": _day(n), "value": v[k]} for k, (kind, n) in enumerate(rows)]
    return {"precedence": ["onchain", "governance", "audit", "docs", "news"], "sources": g.shuffle(sources)}


def _precedence_reference(x: Json) -> Json:
    newest_first = sorted(x["sources"], key=lambda s: str(s["date"]), reverse=True)
    chosen = sorted(newest_first, key=lambda s: int(x["precedence"].index(s["kind"])))[0]
    return {
        "value": chosen["value"],
        "citations": [chosen["id"]],
        "disagreeing": sorted(s["id"] for s in x["sources"] if s["value"] != chosen["value"]),
        "primary": chosen["kind"] in ("onchain", "governance", "audit"),
    }


def _precedence_check(x: Json) -> Json:
    """Walks the kinds in order and stops at the first that has a source."""
    for kind in x["precedence"]:
        found = [s for s in x["sources"] if s["kind"] == kind]
        if not found:
            continue
        latest = max(_date(s["date"]) for s in found)
        chosen = next(s for s in found if _date(s["date"]) == latest)
        others = [s["id"] for s in sorted(x["sources"], key=lambda s: str(s["id"])) if s["value"] != chosen["value"]]
        return {"value": chosen["value"], "citations": [chosen["id"]], "disagreeing": others, "primary": kind not in ("docs", "news")}
    raise ValueError("no source")


# vesting-supply --------------------------------------------------------------


def _vesting_make(g: Rng, i: int) -> Json:
    return {
        "as_of_month": (11, 18)[i],
        "total_supply": "1000000",
        "circulating_at_launch": str(g.int(5, 20) * 10000),
        "schedules": [
            {"id": "team", "amount": str(g.int(10, 20) * 10000), "cliff_months": 12, "vest_months": 36},
            {"id": "investors", "amount": str(g.int(10, 20) * 10000 + 7), "cliff_months": 6, "vest_months": 24},
        ],
    }


def _vesting_reference(x: Json) -> Json:
    month, unlocked = x["as_of_month"], {}
    for s in x["schedules"]:
        unlocked[s["id"]] = 0 if month < s["cliff_months"] else int(s["amount"]) * min(month, s["vest_months"]) // s["vest_months"]
    circulating = int(x["circulating_at_launch"]) + sum(unlocked.values())
    return {"unlocked": {k: str(v) for k, v in unlocked.items()}, "circulating": str(circulating), "circulating_bps": circulating * 10000 // int(x["total_supply"])}


def _vesting_check(x: Json) -> Json:
    """Searches the largest whole amounts that satisfy the inequalities."""

    def released(s: Json) -> int:
        if x["as_of_month"] < s["cliff_months"]:
            return 0
        accrued = int(s["amount"]) * min(x["as_of_month"], s["vest_months"])
        value = round(accrued / s["vest_months"])
        while value * s["vest_months"] > accrued:
            value -= 1
        return value

    rows = {s["id"]: released(s) for s in x["schedules"]}
    circulating, bps = int(x["circulating_at_launch"]), 0
    for value in rows.values():
        circulating += value
    while (bps + 1) * int(x["total_supply"]) <= circulating * 10000:
        bps += 1
    return {"unlocked": {k: str(v) for k, v in rows.items()}, "circulating": str(circulating), "circulating_bps": bps}


# timelock-schedule -----------------------------------------------------------


def _timelock_make(g: Rng, i: int) -> Json:
    queued, delay, grace = 1770000000 + g.int(0, 100000), 172800, 1209600
    rows: list[tuple[int | None, str]] = [(queued, "queued"), (queued + 1, "queued"), (queued - 50, "cancelled"), (queued - grace - 1, "queued"), (None, "succeeded")]
    proposals = [{"id": f"q{k + 1}", "queued_at": at, "state": state} for k, (at, state) in enumerate(rows)]
    return {"now": queued + delay + (grace if i else 0), "delay_s": delay, "grace_s": grace, "proposals": g.shuffle(proposals)}


def _timelock_reference(x: Json) -> Json:
    status = {}
    for p in x["proposals"]:
        if p["state"] == "cancelled":
            status[p["id"]] = "cancelled"
        elif p["state"] != "queued":
            status[p["id"]] = "not_queued"
        else:
            ready = p["queued_at"] + x["delay_s"]
            status[p["id"]] = "waiting" if x["now"] < ready else "expired" if x["now"] > ready + x["grace_s"] else "executable"
    return {"status": status}


def _timelock_check(x: Json) -> Json:
    """An ordered table of rules over the time since the proposal became ready."""

    def since_ready(p: Json) -> int:
        return int(x["now"] - p["queued_at"] - x["delay_s"])

    rules: list[tuple[str, Any]] = [
        ("cancelled", lambda p: p["state"] == "cancelled"),
        ("not_queued", lambda p: p["queued_at"] is None),
        ("expired", lambda p: since_ready(p) - x["grace_s"] > 0),
        ("executable", lambda p: since_ready(p) >= 0),
        ("waiting", lambda p: True),
    ]
    return {"status": {p["id"]: next(name for name, applies in rules if applies(p)) for p in x["proposals"]}}


# dependency-exposure ---------------------------------------------------------


def _exposure_make(g: Rng, i: int) -> Json:
    n = g.shuffle(["alder", "birch", "cedar", "dogwood", "elm", "fir", "gum"])
    links = [(0, 1), (1, 2), (3, 2), (4, 5), (2, 6), *([(6, 1)] if i else [])]
    return {"failed": n[2], "edges": g.shuffle([{"id": f"d{k + 1}", "from": n[a], "to": n[b]} for k, (a, b) in enumerate(links)])}


def _exposure_reference(x: Json) -> Json:
    """Walks backwards from the failed node."""
    failed = x["failed"]

    def users(node: str) -> list[str]:
        return [e["from"] for e in x["edges"] if e["to"] == node]

    seen: set[str] = set()
    stack = users(failed)
    while stack:
        node = stack.pop()
        if node not in seen and node != failed:
            seen.add(node)
            stack += users(node)
    direct = {node for node in users(failed) if node != failed}
    every = {e[end] for e in x["edges"] for end in ("from", "to")}
    return {"direct": sorted(direct), "transitive": sorted(seen - direct), "unaffected": sorted(every - seen - {failed})}


def _exposure_check(x: Json) -> Json:
    """Transitive closure of the whole graph."""
    names = sorted({e[end] for e in x["edges"] for end in ("from", "to")})
    links = {(e["from"], e["to"]) for e in x["edges"]}
    reach = set(links)
    for k in names:
        for a in names:
            for b in names:
                if (a, k) in reach and (k, b) in reach:
                    reach.add((a, b))
    failed, others = x["failed"], [n for n in names if n != x["failed"]]
    return {
        "direct": [a for a in others if (a, failed) in links],
        "transitive": [a for a in others if (a, failed) not in links and (a, failed) in reach],
        "unaffected": [a for a in others if (a, failed) not in reach],
    }


FAMILIES = [
    Family(
        family="parameter-as-of",
        root_cause="proposed-versus-executed",
        count=2,
        difficulty=(2, 3),
        as_of="2026-03-01T00:00:00Z",
        prompt="Which value did `parameter` have on `as_of`? Only `executed` changes count, from their effective date onwards (inclusive). Give `value`, `effective_since` and `citations` (the one source that establishes the value).",
        format={"value": "integer", "effective_since": "date", "citations": "string[]"},
        make=_parameter_make,
        reference=_parameter_reference,
        check=_parameter_check,
    ),
    Family(
        family="contradiction-detection",
        root_cause="same-scope-conflict",
        count=2,
        difficulty=(2, 3),
        as_of="2026-03-02T00:00:00Z",
        prompt="Two claims contradict each other when chain, market, field and date are all equal but the values differ. A different date, chain or market is not a contradiction, and equal values corroborate. Give `contradictions`: pairs [smaller id, larger id] in ascending order, and `corroborated`: pairs with the same scope and equal values, in the same form.",
        format={"contradictions": "[string, string][]", "corroborated": "[string, string][]"},
        make=_claims_make,
        reference=_claims_reference,
        check=_claims_check,
    ),
    Family(
        family="audit-scope-coverage",
        root_cause="audited-other-commit",
        count=2,
        difficulty=(2, 3),
        as_of="2026-03-03T00:00:00Z",
        prompt="An audit covers a deployed contract only when it lists the same contract name AND the same code hash. Give `covered` (contract → ascending audit ids, only for covered contracts), `different_code` (contracts that some audit names, but never at the deployed code) and `unaudited` (contracts no audit names). Lists are ascending.",
        format={"covered": "object<string, string[]>", "different_code": "string[]", "unaudited": "string[]"},
        make=_audit_make,
        reference=_audit_reference,
        check=_audit_check,
    ),
    Family(
        family="citation-support",
        root_cause="citation-does-not-support",
        count=2,
        difficulty=(2, 3),
        as_of="2026-03-04T00:00:00Z",
        prompt="Each statement claims to quote its cited sources. Classify each: `supported` when at least one cited source contains the sentence exactly; `misattributed` when no cited source has it but another listed source does; otherwise `unsupported`. A statement that cites nothing has no cited source with the sentence, so it can still be `misattributed`. Also give `dangling`: ids of statements that cite a source which does not exist. All lists ascending.",
        format={"supported": "string[]", "misattributed": "string[]", "unsupported": "string[]", "dangling": "string[]"},
        make=_citation_make,
        reference=_citation_reference,
        check=_citation_check,
    ),
    Family(
        family="stale-claim-after-upgrade",
        root_cause="claim-outlives-version",
        count=2,
        difficulty=(3, 3),
        as_of="2026-03-05T00:00:00Z",
        prompt="A claim is stale on `as_of` when any component it depends on was upgraded after the claim was verified and on or before `as_of`. A claim verified on the upgrade date itself is current. Give `stale` and `current` (ascending ids), and `recheck_components`: the ascending distinct components that made claims stale.",
        format={"stale": "string[]", "current": "string[]", "recheck_components": "string[]"},
        make=_stale_make,
        reference=_stale_reference,
        check=_stale_check,
    ),
    Family(
        family="insufficient-evidence",
        root_cause="answer-without-evidence",
        count=2,
        difficulty=(2, 2),
        as_of="2026-03-06T00:00:00Z",
        prompt="Answer the question from a source with the same field, market and chain that is at most `max_age_days` old on `as_of`. If such a source exists, give `value` and `citations`. If matching sources exist but all are too old, abstain with reason `evidence_stale`; if none match, abstain with `evidence_missing`. Never answer from another chain or market.",
        format={"value": "integer", "citations": "string[]"},
        make=_evidence_make,
        reference=_evidence_reference,
        check=_evidence_check,
    ),
    Family(
        family="source-precedence",
        root_cause="secondary-source-overrides-primary",
        count=2,
        difficulty=(2, 3),
        as_of="2026-03-07T00:00:00Z",
        prompt="Several sources state one value. Prefer the kind that comes first in `precedence`; within a kind, the latest date. Give `value`, `citations` (the chosen source), `disagreeing` (ascending ids of sources with another value) and `primary` (true when the chosen kind is onchain, governance or audit).",
        format={"value": "integer", "citations": "string[]", "disagreeing": "string[]", "primary": "boolean"},
        make=_precedence_make,
        reference=_precedence_reference,
        check=_precedence_check,
    ),
    Family(
        family="vesting-supply",
        root_cause="cliff-and-linear-unlock",
        count=2,
        difficulty=(3, 3),
        as_of="2026-03-08T00:00:00Z",
        prompt='Each schedule unlocks nothing before `cliff_months`. From then on the unlocked amount is amount × min(month, vest_months) / vest_months, rounded down, with month counted from launch (so the cliff releases the accrued part at once). For `as_of_month` give `unlocked` (every schedule id → integer string, "0" before its cliff), `circulating` = circulating_at_launch + unlocked, and `circulating_bps` of total_supply rounded down.',
        format={"unlocked": "object<string, integer-string>", "circulating": "integer-string", "circulating_bps": "integer"},
        make=_vesting_make,
        reference=_vesting_reference,
        check=_vesting_check,
    ),
    Family(
        family="timelock-schedule",
        root_cause="earliest-execution-window",
        count=2,
        difficulty=(2, 3),
        as_of="2026-03-09T00:00:00Z",
        prompt="A queued proposal is executable while queued_at + delay_s ≤ now ≤ queued_at + delay_s + grace_s, `expired` after that and `waiting` before. A cancelled proposal is `cancelled`; one that is not queued yet is `not_queued`. Give `status`: id → one of executable, expired, waiting, cancelled, not_queued.",
        format={"status": "object<string, string>"},
        make=_timelock_make,
        reference=_timelock_reference,
        check=_timelock_check,
    ),
    Family(
        family="dependency-exposure",
        root_cause="transitive-exposure",
        count=2,
        difficulty=(3, 4),
        as_of="2026-03-10T00:00:00Z",
        prompt="An edge {from, to} means `from` depends on `to`. If `failed` fails, everything that depends on it directly or transitively is exposed. The graph may contain cycles. The failed node itself appears in no list, even inside a cycle. Give `direct` (depend on it directly), `transitive` (exposed but not directly) and `unaffected` (every other named node, excluding the failed one). Lists ascending.",
        format={"direct": "string[]", "transitive": "string[]", "unaffected": "string[]"},
        make=_exposure_make,
        reference=_exposure_reference,
        check=_exposure_check,
    ),
]
