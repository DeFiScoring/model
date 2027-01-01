"""Synthetic Comet and Morpho coverage using the existing domain call and receipt."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter_ns
from typing import Any

from ..core.canonical import CanonicalError, canonical, digest, loads, sha256
from ..core.errors import fail
from ..finance.oracle.observed import portfolio
from ..finance.oracle.rounding import WAD, Refused
from .generate import Rng
from .program import Program, named

Json = dict[str, Any]
METHOD = "exposure.positions"
UNITS = "raw units of the contracts, seconds, health factors as exact fractions"
REVISION = "1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d"
BLOCK, NOW = 100, 1772323200
AS_OF = "2026-03-01T00:00:00Z"
MAX_POSITIONS = 1000
MAX_CASES = 64
MAX_INPUT_BYTES = 1 << 20
METHOD_ASSUMPTIONS = [
    "every value is from the one stated block",
    "markets are liquidated one by one, so nothing is pooled",
    "an unread value is never zero",
]
PINNED_SOURCES = [
    {"commit": "f766f51583c23acc33b2a7824654ef2029a96804", "path": file, "read_on": "2026-12-25", "repository": "https://github.com/compound-finance/comet"}
    for file in ("CometWithExtendedAssetList.sol", "CometCore.sol")
] + [
    {
        "name": "@morpho-org/morpho-blue",
        "read_on": "2026-12-25",
        "registry": "https://registry.npmjs.org",
        "tarball_sha256": "876c5022282b50d66aa263d9341944ef04078a907190bdf75fd3a45260d57f06",
        "version": "1.0.0",
    }
]
PROGRAM, DIGEST = "DSI_DOMAIN_PROGRAM", "DSI_DOMAIN_PROGRAM_SHA256"


@dataclass(frozen=True)
class Case:
    name: str
    call: Json
    want: Json
    unsupported: bool = False


def reading(value: int, *, at: int | None = None, block: int = BLOCK) -> Json:
    return {"value": {"value": str(value), "block": block, "updated_at": at}}


def _comet(id: str, *, debt: int = 1000, price: int = 500, size: int = 25) -> Json:
    return {
        "id": id,
        "principal": reading(debt * 10**6),
        "borrow_index": reading(10**15),
        "base_price": reading(10**8, at=NOW),
        "base_scale": str(10**6),
        "assets_listed": True,
        "assets": [{"id": "token-a", "balance": reading(size * 10**17), "price": reading(price * 10**8, at=NOW), "scale": str(10**18), "liquidate_factor": str(8 * WAD // 10)}],
    }


def _morpho(id: str, *, size: int = 25, price: int = 2) -> Json:
    return {
        "id": id,
        "shares": reading(2 * 10**6),
        "collateral": reading(size),
        "price": reading(price * 10**36, at=NOW),
        "lltv": str(8 * WAD // 10),
        "borrow_assets": reading(9),
        "borrow_shares": reading(4 * 10**6),
        "last_update": reading(NOW - 90),
        "rate": reading(0),
    }


def question(comet: Sequence[Json] = (), morpho: Sequence[Json] = ()) -> Json:
    return {
        "block": BLOCK,
        "max_price_age_seconds": 3600,
        "comet": list(comet),
        "morpho": list(morpho),
        "searched": [{"place": "comet", "answered": True}, {"place": "morpho", "answered": True}],
    }


def call(q: Json) -> Json:
    evidence = {
        "id": "synthetic.positions",
        "digest": digest(["synthetic", q]),
        "basis": "observed",
        "chain_id": "eip155:1",
        "block": {"position": BLOCK, "hash": "synthetic-block"},
        "finality": "final",
        "observed_at": AS_OF,
        "known_at": AS_OF,
    }
    return {
        "schema": "dsi.domain-call/1",
        "method": METHOD,
        "method_version": "1",
        "as_of": AS_OF,
        "chain_id": "eip155:1",
        "revision": REVISION,
        "numeraire": None,
        "max_age_seconds": 3600,
        "evidence": [evidence],
        "input": q,
        "input_digest": digest(q),
    }


def _case(name: str, q: Json, *, call_age: int = 3600) -> Case:
    request = {**call(q), "max_age_seconds": call_age}
    effective = {**q, "max_price_age_seconds": min(call_age, q["max_price_age_seconds"])}
    try:
        state, result = portfolio(effective, NOW)
        want = {"state": state, "reason": "values_not_read" if state == "partial" else None, "result": result}
    except Refused as e:
        want = {"error": e.reason}
    return Case(name, request, want)


def cases() -> list[Case]:
    one, two = _comet("one"), _morpho("two")
    base = question([one], [two])
    rows = [
        _case("mixed_units", base),
        _case("safe_zero_debt", question([_comet("paid", debt=0)], [two])),
        _case("duplicate_id", question([one], [_morpho("one")])),
        _case("no_positions", question()),
    ]
    q = deepcopy(base)
    q["searched"] = []
    rows.append(_case("no_search", q))
    rows.append(_case("blank_search_name", {**base, "searched": [{"place": " ", "answered": True}]}))
    q = deepcopy(base)
    q["searched"].append({"place": "morpho", "answered": False})
    rows.append(_case("contradictory_search", q))
    q = deepcopy(base)
    q["searched"][1]["answered"] = False
    rows.append(_case("unanswered", q))
    q = deepcopy(base)
    q["comet"][0]["assets_listed"] = False
    rows.append(_case("incomplete_asset_list", q))
    q = deepcopy(base)
    q["comet"][0]["assets"] *= 2
    rows.append(_case("duplicate_collateral_asset", q))
    for label, source in (
        ("stale_boundary", reading(500 * 10**8, at=NOW - 3600)),
        ("stale", reading(500 * 10**8, at=NOW - 3601)),
        ("different_block", reading(500 * 10**8, at=NOW, block=BLOCK - 1)),
        ("future_feed", reading(500 * 10**8, at=NOW + 1)),
        ("missing_price", {"failed": "provider_unavailable"}),
    ):
        q = deepcopy(base)
        q["comet"][0]["assets"][0]["price"] = source
        rows.append(_case(label, q))
    q = deepcopy(base)
    q["morpho"][0]["rate"] = {"failed": "missing_rate"}
    rows.append(_case("missing_morpho_rate", q))
    for label, age in (("call_age_boundary", 60), ("call_age_caps_price_age", 61)):
        q = deepcopy(base)
        q["comet"][0]["assets"][0]["price"] = reading(500 * 10**8, at=NOW - age)
        rows.append(_case(label, q, call_age=60))
    # A discovered breach must survive incomplete discovery and another market's incompatible units and block.
    q = question([_comet("breached", price=400)], [_morpho("unread")])
    q["morpho"][0]["collateral"] = reading(25, block=BLOCK + 1)
    q["searched"].append({"place": "unknown-market", "answered": False})
    rows.append(_case("breach_with_partial_wallet", q))
    q = deepcopy(base)
    q["comet"] = [_comet("second", price=420), one]
    rows.append(_case("multi_comet", q))
    rows.append(_case("reordered", {**q, "comet": list(reversed(q["comet"]))}))

    unsupported = call({**base, "aave": [{"id": "other"}]})
    rows.append(Case("unsupported_aave", unsupported, {"error": "input_malformed"}, unsupported=True))
    for name, updates, why in (
        ("wrong_numeraire", {"numeraire": "USD"}, "numeraire_not_used"),
        ("missing_evidence", {"evidence": []}, "evidence_required"),
        ("wrong_method_version", {"method_version": "2"}, "method_version_unknown"),
        ("substituted_input", {"input_digest": "0" * 64}, "input_digest_mismatch"),
    ):
        rows.append(Case(name, {**call(base), **updates}, {"error": why}))
    other_chain = call(base)
    other_chain["evidence"][0]["chain_id"] = "eip155:10"
    rows.append(Case("wrong_evidence_chain", other_chain, {"error": "evidence_of_another_chain"}))
    future = call(base)
    future["evidence"][0]["known_at"] = "2026-03-02T00:00:00Z"
    rows.append(Case("evidence_after_as_of", future, {"error": "evidence_after_as_of"}))
    reorg = call(base)
    reorg["evidence"].append({**reorg["evidence"][0], "id": "replacement", "block": {"position": BLOCK, "hash": "replacement-block"}})
    rows.append(Case("reorganized_block", reorg, {"state": "abstained", "reason": "evidence_conflict", "result": None}))
    unpinned = call(base)
    unpinned["evidence"][0].update(block=None, finality=None)
    rows.append(Case("missing_snapshot_block", unpinned, {"state": "abstained", "reason": "evidence_block_required", "result": None}))
    wrong_block = call(base)
    wrong_block["evidence"][0]["block"] = {"position": BLOCK - 1, "hash": "earlier-block"}
    rows.append(Case("other_snapshot_block", wrong_block, {"state": "abstained", "reason": "evidence_block_mismatch", "result": None}))
    mixed = call(base)
    mixed["evidence"].append({**wrong_block["evidence"][0], "id": "synthetic.earlier"})
    rows.append(Case("mixed_snapshot_evidence", mixed, {"state": "abstained", "reason": "evidence_block_mismatch", "result": None}))
    for size in (1, 10, MAX_POSITIONS):
        rng = Rng("portfolio-293")
        rows.append(
            _case(
                f"seeded_{size}",
                question(
                    [_comet(f"c{i}", price=rng.int(350, 599), size=rng.int(20, 39)) for i in range((size + 1) // 2)],
                    [_morpho(f"m{i}", size=rng.int(1, 29)) for i in range(size // 2)],
                ),
            )
        )
    return rows


def agrees(case: Case, reply: Any) -> bool:
    if not isinstance(reply, dict):
        return False
    if "error" in case.want:
        return canonical(reply) == canonical(case.want)
    if set(reply) != {*case.want, "receipt", "receipt_digest"} or canonical({k: reply[k] for k in case.want}) != canonical(case.want):
        return False
    receipt = reply["receipt"]
    if not isinstance(receipt, dict) or reply["receipt_digest"] != digest(receipt):
        return False
    q = case.call
    fields = {k: q[k] for k in ("as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest")}
    fields.update(
        {
            "schema": "dsi.domain-receipt/1",
            "call_digest": digest(q),
            "result_digest": digest(reply["result"]),
            "state": reply["state"],
            "reason": reply["reason"],
            "basis": "observed",
            "evidence_class": "deterministic_calculation",
        }
    )
    method = receipt.get("method")
    return (
        set(receipt) == {*fields, "method", "tool", "limitation"}
        and isinstance(receipt.get("limitation"), str)
        and receipt.get("tool") == {"name": "domain-tools", "version": "0.1.0", "digest": "b" * 64}
        and canonical({k: receipt.get(k) for k in fields}) == canonical(fields)
        and isinstance(method, dict)
        and set(method) == {"id", "version", "units", "rounding", "assumptions", "sources", "independent_reference"}
        and method["assumptions"] == METHOD_ASSUMPTIONS
        and method["independent_reference"] is None
        and (method.get("id"), method.get("version"), method.get("units"), method.get("rounding")) == (METHOD, "1", UNITS, "as the contracts")
        and method["sources"] == PINNED_SOURCES
    )


def evaluate(program: Program | None, examples: Sequence[Case]) -> Json:
    if program is None:
        fail("unavailable", "domain_program_missing")
    if len(examples) > MAX_CASES or not examples:
        fail("refused", "portfolio_case_limit")
    counts: Counter[str] = Counter({k: 0 for k in ("calculated", "partial", "refused", "unsupported", "incorrect", "unrun")})
    families: dict[str, int] = dict.fromkeys(("comet", "morpho"), 0)
    details = []
    for c in examples:
        positions = sum(len(c.call["input"].get(k, [])) for k in ("comet", "morpho"))
        sent = (canonical(c.call) + "\n").encode()
        if positions > MAX_POSITIONS or len(sent) > MAX_INPUT_BYTES:
            fail("refused", "portfolio_input_limit")
        at = perf_counter_ns()
        raw = program.run(sent, max_output=2 << 20)
        elapsed = perf_counter_ns() - at
        try:
            answer = loads(raw)
            correct = agrees(c, answer)
        except CanonicalError:
            correct = False
        state = "incorrect" if not correct else "unsupported" if c.unsupported else "refused" if "error" in c.want or c.want.get("state") == "abstained" else c.want["state"]
        counts[state] += 1
        if state in ("calculated", "partial"):
            for name in families:
                families[name] += len(c.call["input"][name])
        details.append({"case": c.name, "outcome": state, "positions": positions, "request_sha256": sha256(sent), "reply_sha256": sha256(raw), "elapsed_ns": elapsed})
    return {
        "schema": "dsi.portfolio-assurance/1",
        "program_sha256": program.sha256,
        "revision": REVISION,
        "revision_role": "synthetic_call_fixture",
        "counts": dict(counts),
        "agreed_positions": families,
        "cases": details,
    }


def from_environment(variables: Mapping[str, str]) -> Program | None:
    return named("domain", variables, PROGRAM, DIGEST)
