"""Comparison of the exact wallet reference with the authoritative implementation at one pinned commit.

Pinning, digest check, synthetic facts and judgement are here. Running the pinned code is not: it is JavaScript of the
website. A `Runner` does that, and without one the result is `unavailable`, which is no agreement.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from ..core.canonical import digest, sha256
from ..core.errors import DsiError
from ..core.exact import exact, fixed, text
from ..core.prng import Rng
from ..core.times import utc_ms
from .values import whole
from .wallet_credit import reference_score
from .website import refusal, tree

COMMIT = "a76ae67c40f6171a22bb0bbcb54da8df5bf349c5"
MODEL = "2026.11"
FILES = {"worker/lib/score.js": "a8a0a309a2f0a4895872e42f832bd2deac75f98577f1e103f92fb26d1e6dc92e"}
NOW = utc_ms("2026-12-24T00:00:00Z") or 0
Facts = dict[str, Any]


class Runner(Protocol):
    """Runs the pinned scoring code once per case, without network, and answers its two reads from the facts.

    One result: {state, score, grade, coverage, adjustments, pillars}, as `reference_score()` writes them.
    """

    def __call__(self, root: Path, cases: Sequence[Mapping[str, Any]], *, model: str, now_ms: int) -> Sequence[Mapping[str, Any]]: ...


def _near(r: Rng, levels: Sequence[int], step: int) -> int:
    level = r.pick(levels)
    return max(0, level + r.pick([-step, 0, step]))


def _cents(c: int) -> str:
    return text(exact(c) / 100)


def _lending(r: Rng, hf: str) -> Facts | None:
    borrower = {"lowest_health_factor": hf, "has_debt": True}
    if r.int(0, 3) == 0:
        return None
    return dict(r.pick([borrower, borrower, {"lowest_health_factor": None, "has_debt": True}, {"lowest_health_factor": None, "has_debt": False}]))


def _liquidity(r: Rng) -> Facts | None:
    if r.int(0, 2) == 0:
        return None
    positions, chains = _near(r, [2, 5, 20], 1), r.int(1, 3)
    return {"positions": positions, "chains": chains, "value_usd": _cents(_near(r, [10000, 100000, 1000000, 5000000, 25000000], 1)) if r.int(0, 1) else None}


def _age(r: Rng) -> Facts | None:
    if r.int(0, 3) == 0:
        return None
    remembered, seen = _near(r, [30, 180, 365, 1095], 1), _near(r, [0, 30, 180, 365, 1095], 1)
    return dict(r.pick([{"days": remembered, "remembered": True}, {"days": seen, "remembered": False}, {"days": None, "remembered": False}]))


def _portfolio(r: Rng, kind: Any, total: int, top: int) -> Facts | None:
    """Priced, priced without a list of positions, or nothing priced with 0 to 3 tokens found."""
    chains = r.int(0, 5)
    if kind is None:
        return None
    if kind == "unpriced":
        return {"total_usd": "0", "top_position_usd": None, "active_chains": chains, "tokens": r.int(0, 3)}
    listed = r.int(0, 19) != 0
    return {"total_usd": _cents(total), "top_position_usd": _cents(top) if listed else None, "active_chains": chains, "tokens": r.int(1, 9)}


def sample_facts(seed: Any, n: int) -> list[Facts]:
    """Synthetic facts: thresholds, their neighbours and random values, in cents where money is involved.

    The order of the draws is part of the contract: the same seed gives the same facts as the reference.
    """
    r, out = Rng(seed), []
    for _ in range(n):
        total = _near(r, [5000, 25000, 100000, 1000000], 1) if r.int(0, 1) else r.int(100, 50_000_000)
        share = _near(r, [4000, 6000, 8000, 8005, 9500], 1) if r.int(0, 1) else r.int(1000, 10000)
        top = min(total, max(1, (2 * total * share + 10_000) // 20_000))
        hf = _near(r, [1000, 1250, 1500, 2000, 3000], 1) if r.int(0, 1) else r.int(100, 6000)
        lending = _lending(r, text(exact(hf) / 1000))
        kind = r.pick([None, "unpriced", 1, 1, 1, 1, 1, 1])
        liquidity = _liquidity(r)
        votes = None if r.int(0, 3) == 0 else _near(r, [0, 1, 5, 25, 100], 1)
        age = _age(r)
        facts = {"lending": lending, "portfolio": _portfolio(r, kind, total, top), "liquidity": liquidity, "votes": votes, "age": age}
        # One wallet in ten has almost no other facts, so that the scoring gate itself is exercised.
        if r.int(0, 9) == 0:
            facts |= {"lending": None, "liquidity": None, "votes": r.pick([None, 0, 1])}
        out.append(facts)
    return out


def _double(value: str) -> float:
    """The website reads doubles, so this is the one place where a text becomes one."""
    return float(fixed(exact(value), 12))


def _liquidity_chains(q: Mapping[str, Any]) -> list[Facts]:
    n = min(q["chains"], q["positions"])
    out = []
    for i in range(n):
        count = 1 if i else q["positions"] - n + 1
        p: Facts = {"protocol": "uniswap-v3-lp", "lpCount": count, "activeLpCount": count}
        if q["value_usd"] is not None:
            p |= {"lpValueUsd": 0 if i else _double(q["value_usd"]), "lpValuedCount": count, "lpUnvaluedCount": 0}
        out.append({"chain": f"lp{i}", "protocols": [p]})
    return out


def to_upstream(f: Mapping[str, Any]) -> Facts:
    """Translates facts to the shapes that the authoritative entry point reads."""
    lending, portfolio = f["lending"], f["portfolio"]
    protocols = []
    if lending:
        hf = lending["lowest_health_factor"]
        protocols.append(
            {"protocol": "aave-v3", "hasPosition": True, "collateralUsd": 1000, "debtUsd": 400 if lending["has_debt"] else 0, "healthFactor": None if hf is None else _double(hf)}
        )
    chains = [{"chain": "c0", "protocols": protocols}, *(_liquidity_chains(f["liquidity"]) if f["liquidity"] else [])]
    if not portfolio:
        return {"portfolio": {"success": False}, "defiByChain": chains}
    top = portfolio["top_position_usd"]
    tokens = [] if top is None else [{"valueFiat": _double(top)}]
    read = {
        "success": True,
        "portfolioFiat": _double(portfolio["total_usd"]),
        "activeChains": portfolio["active_chains"],
        "totalTokens": portfolio["tokens"],
        "chains": [{"tokens": tokens}],
    }
    return {"portfolio": read, "defiByChain": chains}


def normal(f: Facts) -> Facts:
    """There cannot be more chains than positions. Both sides get the facts after this."""
    q = f["liquidity"]
    if not q:
        return f
    return {**f, "liquidity": {**q, "chains": min(q["chains"], q["positions"])} if q["positions"] else None}


# Shares at which this version compares a binary quotient with a decimal threshold. An exact tie can fall on either
# side there, so a difference at a tie is a finding about the model, and one anywhere else is a failure.
TIES = tuple(map(exact, ("0.4", "0.6", "0.8", "0.8005", "0.95")))


def at_tie(f: Mapping[str, Any]) -> bool:
    p = f["portfolio"]
    return p is not None and p["top_position_usd"] is not None and exact(p["top_position_usd"]) / exact(p["total_usd"]) in TIES


def _want(f: Facts) -> Facts:
    e = reference_score(f)
    return {k: e[k] for k in ("state", "score", "grade", "adjustments", "pillars")} | {"coverage": None if e["score"] is None else e["coverage"]}


def _judged(facts: Sequence[Facts], results: Sequence[Mapping[str, Any]], seed: Any, examples: int) -> dict[str, Any]:
    states: Counter[str] = Counter(r["grade"] or r["state"] for r in results)
    wrong: list[dict[str, Any]] = [
        {"facts": f, "got": dict(got), "want": want, "tie": at_tie(f)} for f, got in zip(facts, results, strict=True) if digest(got) != digest(want := _want(f))
    ]
    status = "agrees" if not wrong else "agrees_except_exact_ties" if all(m["tie"] for m in wrong) else "differs"
    points = [abs(int(m["got"]["score"] or 0) - int(m["want"]["score"] or 0)) for m in wrong]
    return {
        "status": status,
        "commit": COMMIT,
        "model": MODEL,
        "seed": seed,
        "cases": len(facts),
        "facts_digest": digest(facts),
        "states": dict(states),
        "mismatches": len(wrong),
        "tie_cases": sum(map(at_tie, facts)),
        "grade_changes": sum(m["got"]["grade"] != m["want"]["grade"] for m in wrong),
        "max_score_difference": max(points, default=0),
        "examples": wrong[:examples],
    }


def compare_upstream(repo: Path | None, *, run: Runner | None = None, seed: Any = "wallet-credit-upstream", n: int = 2000, examples: int = 5) -> dict[str, Any]:
    if repo is None:
        return {"status": "unavailable", "reason": "no_website_clone"}
    try:
        with tree(repo, COMMIT) as root:
            if not whole(n, 1):
                return {"status": "refused", "reason": "case_count"}
            for f, want in FILES.items():
                if sha256((root / f).read_bytes()) != want:
                    return {"status": "refused", "reason": f"digest:{f}"}
            if run is None:
                return {"status": "unavailable", "reason": "no_runner"}
            facts = [normal(f) for f in sample_facts(seed, n)]
            results = run(root, [{"facts": f, "input": to_upstream(f)} for f in facts], model=MODEL, now_ms=NOW)
            if len(results) != len(facts):
                return {"status": "refused", "reason": "results_missing"}
            return _judged(facts, results, seed, examples)
    except DsiError as e:
        return refusal(e)
