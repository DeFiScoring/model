"""Re-tests reported differences in the website's lending, position, fork and ingestion modules.

It uses the references in this package (aave.py and history.py) and no code from the report. `before` is the revision
of the first report. `current` is website main on 2026-12-26.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from .aave import BPS, RAY, WAD, Leg, account, exact
from .generate import Rng
from .history import current, fork_state
from .pinned import ask_website, load_lock, website

SCHEMA_ID = "dsi.coverage-verification/1"
LOCKS = {"before": "verification/lock.json", "current": "verification/lock.current.json"}
_ONE = 100_000_000
_KIND = {"none": "same", "shallow_reorg": "replaced", "finalized_conflict": "finalized_replaced", "unknown_ancestor": "unknown"}


def _is_zero(leg: Leg) -> bool:
    return leg.side == "collateral" and leg.threshold == 0


def manifest(legs: Sequence[Leg]) -> dict[str, Any]:
    """The account in the input format of the website's replay module."""
    reserves: dict[str, Any] = {}
    indices: dict[str, Any] = {}
    rounds: dict[str, Any] = {}
    balances: dict[str, Any] = {}
    for i, leg in enumerate(legs):
        k, index = f"r{i}", str(leg.index)
        reserves[k] = {"asset_mode": "standard", "decimals": leg.decimals, "lt_bps": leg.threshold}
        indices[k] = {"liquidity_index": index, "variable_borrow_index": index}
        rounds[k] = {"price": str(leg.price), "block": 1}
        balances[k] = {"scaled_debt": str(leg.scaled)} if leg.side == "debt" else {"scaled_supply": str(leg.scaled), "collateral": leg.enabled}
    return {
        "schema": "aave-replay-manifest/1",
        "chain_id": 1,
        "market": "synthetic",
        "pool": "p",
        "addresses_provider": "a",
        "abi": {"digest": "x"},
        "implementation": {"id": "synthetic", "code_hash": "x", "valid_from_block": 0, "valid_to_block": 9},
        "reserves": reserves,
        "oracle_rounds": rounds,
        "governance": [],
        "events": [],
        "reads": [],
        "headers": {"1": "h1", "2": "h2"},
        "cutoff": {"block": 2, "hash": "h2"},
        "ranges": [[2, 2]],
        "start_state": {"block": 1, "hash": "h1", "available": True, "indices": indices, "accounts": {"a": balances}},
    }


def _decimal(units: int, places: int) -> str:
    text = str(units).rjust(places + 1, "0")
    return f"{text[:-places]}.{text[-places:]}" if places else text


def plain(legs: Sequence[Leg], **more: Any) -> dict[str, Any]:
    """The account in the input format of the website's position module."""
    out = []
    for i, leg in enumerate(legs):
        one = {"id": f"l{i}", "side": leg.side, "amount": _decimal(leg.scaled, leg.decimals), "price": _decimal(leg.price, 8), "price_status": "observed"}
        out.append({**one, "lt_bps": leg.threshold} if leg.side == "collateral" else one)
    return {"legs": out, **more}


def boundary_account(r: Rng, *, zero: bool = True, plain_units: bool = False) -> list[Leg]:
    """Debts are placed next to the liquidation boundary, where a rounding rule can change the answer."""
    legs = []
    for _ in range(r.int(1, 4)):
        scaled = r.int(1, 10 ** r.int(1, 13))
        threshold = 0 if zero and r.int(1, 5) == 1 else r.int(1, 9900)
        leg = Leg("collateral", scaled, threshold)
        if not plain_units:
            leg = replace(leg, index=RAY + r.int(0, 2**45) * 10**12, decimals=r.pick((0, 6, 8, 18)), price=r.int(1, 10**12))
        legs.append(replace(leg, scaled=leg.scaled * 10**10) if leg.decimals == 18 else leg)
    e = exact([*legs, Leg("debt", 1)])
    return [*legs, Leg("debt", max(1, e.weighted // e.debt + r.int(-2, 2)))]


def _header(n: int, name: str, parent: str) -> dict[str, Any]:
    return {"number": n, "hash": name, "parentHash": parent}


def fork_case(r: Rng) -> dict[str, Any]:
    first = 100
    tip = first + r.int(2, 8)
    split = r.int(first, tip)
    head = r.int(max(first + 1, split), tip + 2)
    ours = [_header(n, f"a{n}", f"a{n - 1}") for n in range(first, tip + 1)]
    theirs = [_header(n, f"a{n}", f"a{n - 1}") if n <= split else _header(n, f"b{n}", f"a{split}" if n == split + 1 else f"b{n - 1}") for n in range(first, head + 1)]
    return {"stored": ours, "incoming": theirs[-1], "source": theirs, "finalized": r.int(first, tip)}


def fork_full(case: Mapping[str, Any]) -> dict[str, Any]:
    by_height = {h["number"]: h for h in case["source"]}
    return fork_state(stored=case["stored"], source=by_height.get, head=case["incoming"]["number"], finalized=case["finalized"])


@dataclass(frozen=True)
class Question:
    """One small input. `reference` is what the named rules require, `site` what the first revision gives, and `now`
    what the current one gives where it changed."""

    id: str
    job: list[Any]
    reference: Callable[[], str]
    got: Callable[[Mapping[str, Any]], Any]
    site: str
    now: str | None = None


def _health(legs: Sequence[Leg]) -> str:
    return str(account(legs, "v3.0").health)


def _lending(name: str, legs: Sequence[Leg], site: str, now: str | None = None) -> Question:
    return Question(name, ["lending", manifest(legs)], lambda: _health(legs), lambda o: o["health_factor_wad"], site, now)


def _outcome(name: str, position: Any, want: str, site: str, now: str) -> Question:
    return Question(name, ["position", position], lambda: want, lambda o: o.get("outcome"), site, now)


_HELD = [_header(100, "a100", "g"), _header(101, "a101", "a100"), _header(102, "a102", "a101")]
_B101, _B102, _B103 = _header(101, "b101", "a100"), _header(102, "b102", "a101"), _header(103, "b103", "b102")


def _fork(name: str, incoming: Any, source: Sequence[Any], finalized: int, site: str, now: str | None = None) -> Question:
    case = {"stored": _HELD, "incoming": incoming, "source": list(source), "finalized": finalized}
    return Question(name, ["fork", case], lambda: fork_full(case)["kind"], lambda o: _KIND.get(o["kind"]), site, now)


_ENVELOPE = {
    "evidence_type": "market_feed", "sub_kind": "spot_price", "source_id": "synthetic", "subject_id": "x", "dataset": "price", "licence_id": "synthetic",
    "raw_ref": None, "status": "observed", "observed_at": "2025-12-31T23:59:00Z", "unit": "usd", "venue": "synthetic", "locator": "GET synthetic.invalid/x",
}  # fmt: skip
_RETURNS = (("100", 1), ("101", 2), ("100", 3))
_FEED = {"envelope": _ENVELOPE, "deliveries": [{"value": value, "ingested_at": f"2026-01-01T00:00:0{s}Z"} for value, s in _RETURNS]}
_ZERO = [Leg("collateral", 100 * _ONE, 8000), Leg("collateral", 2_000_000 * _ONE, 0), Leg("debt", 10 * _ONE)]
_TIE = [Leg("collateral", 1, 5000), Leg("collateral", 2, 5001), Leg("debt", 1)]
_EVEN = [Leg("collateral", _ONE, 8000), Leg("debt", _ONE)]

QUESTIONS = (
    _lending("zero_threshold_replay", _ZERO, "0", "8000000000000000000"),
    Question("zero_threshold_position", ["position", plain(_ZERO)], lambda: _health(_ZERO), lambda o: o["health_factor"]["protocol_wad"], "0", "8000000000000000000"),
    _lending("truncated_average_replay", _TIE, "2000000000000000000"),
    _outcome("observed_with_zero_threshold_shock", plain(_EVEN, basis="observed", shocks={"lt_bps": 0}), "invalid_input", "computed", "invalid_input"),
    _outcome("threshold_shock_above_one", plain(_EVEN, basis="hypothetical", shocks={"lt_bps": 20_000}), "invalid_input", "computed", "invalid_input"),
    _outcome("debt_below_one_base_unit", plain([_EVEN[0], Leg("debt", 1, decimals=9)]), "computed", "error: Division by zero", "computed"),
    _fork("same_height_replacement", _B102, [*_HELD[:2], _B102], 100, "same", "replaced"),
    _fork("same_height_replacement_finalized", _B102, [*_HELD[:2], _B102], 102, "same", "finalized_replaced"),
    _fork("lower_height_replacement_finalized", _B101, [_HELD[0], _B101], 101, "same", "finalized_replaced"),
    _fork("next_block_reveals_replacement", _B103, [*_HELD[:2], _B102, _B103], 100, "replaced"),
    _fork("next_block_reveals_finalized", _B103, [*_HELD[:2], _B102, _B103], 102, "finalized_replaced"),
    Question("old_value_returns_later", ["ingest", _FEED], lambda: current([{"value": v, "known": k} for v, k in _RETURNS], 9)["status"], lambda o: f"latest {o['latest']}", "latest 100"),
)  # fmt: skip


def averaged_in(legs: Sequence[Leg]) -> int | None:
    """The stated rule for the first revision: a zero-threshold leg joins the average, with the rounding of v3.0.

    Threshold 1 makes the reference count the value of such a leg. The real threshold then weighs it.
    """
    if not any(map(_is_zero, legs)):
        return account(legs, "v3.0").health
    counted = [replace(leg, threshold=1) if _is_zero(leg) else leg for leg in legs]
    debt = account(counted, "v3.0").debt
    if debt == 0:
        return None
    values = [(account([leg, Leg("debt", 1)], "v3.0").collateral, real.threshold) for leg, real in zip(counted, legs, strict=True) if leg.side == "collateral"]
    total = sum(value for value, _ in values)
    average = sum(value * threshold for value, threshold in values) // total if total else 0
    return ((total * average + BPS // 2) // BPS * WAD + debt // 2) // debt


def _text(health: int | None) -> str | None:
    return None if health is None else str(health)


class Judge:
    """Sorts each generated answer under the rule that explains it. What no stated rule explains is `unexplained`."""

    def __init__(self, first_report: bool) -> None:
        self.first_report = first_report
        self.areas: dict[str, Counter[str]] = {}

    def count(self, area: str, name: str) -> None:
        self.areas.setdefault(area, Counter())[name] += 1

    def health(self, area: str, legs: Sequence[Leg], health: str | None) -> None:
        old, new = account(legs, "v3.0"), account(legs, "v3.7")
        # Both modules leave a zero threshold out now, as v3.0 does.
        if health != _text(averaged_in(legs) if self.first_report else old.health):
            return self.count(area, "unexplained")
        self.count(area, "equals_v3.0" if health == _text(old.health) else "zero_threshold_averaged_in")
        if (health is not None and int(health) < WAD) != old.liquidatable:
            self.count(area, "verdict_differs_from_v3.0")
        if old.liquidatable != new.liquidatable:
            self.count(area, "v3.0_and_v3.7_verdicts_differ")
        return None

    def lending(self, legs: Sequence[Leg], answer: Mapping[str, Any]) -> None:
        if answer.get("ok"):
            self.health("lending", legs, answer["ok"]["health_factor_wad"])
        else:
            self.count("lending", "unexplained")

    def position(self, legs: Sequence[Leg], answer: Mapping[str, Any]) -> None:
        ok = answer.get("ok") or {}
        if ok.get("outcome") != "computed":
            return self.count("position", "unexplained")
        e = exact(legs)
        want = "below" if e.weighted < e.debt else "above" if e.weighted > e.debt else "at"
        relation = ok.get("relation")
        right = relation == want or (want == "at" and relation not in ("below", "above"))
        self.count("position", "relation_is_exact" if right else "unexplained")
        return self.health("position", legs, ok["health_factor"]["protocol_wad"])

    def fork(self, case: Mapping[str, Any], answer: Mapping[str, Any]) -> None:
        full, got, incoming = fork_full(case), _KIND.get((answer.get("ok") or {}).get("kind", "")), case["incoming"]
        want = full["kind"]
        if got == want:
            name = "same"
        elif got == "same" and incoming["hash"] == f"a{incoming['number']}":
            # We hold the incoming header, and the source has nothing above it. The function is not told that.
            name = f"missed_{want}_at_or_above_incoming" if self.first_report else f"source_went_back_to_a_held_block_{want}"
        elif self.first_report and got == "same" and full.get("first_replaced", -1) >= incoming["number"]:
            name = f"missed_{want}_at_or_above_incoming"
        else:
            name = "unexplained"
        self.count("fork", name)

    def corrected(self, legs: Sequence[Leg], answer: Mapping[str, Any]) -> None:
        """The recommended correction: zero-threshold collateral is left out before the average, as before v3.6."""
        got = ((answer.get("ok") or {}).get("health_factor") or {}).get("protocol_wad")
        self.count("position_with_the_correction", "equals_v3.0" if answer.get("ok") and got == _text(account(legs, "v3.0").health) else "unexplained")


def _shown(value: Any) -> str:
    return "null" if value is None else str(value)


def verify(repo: str | Path | None, *, seed: str = "verify-20261224", runs: int = 2000, revision: str = "before") -> dict[str, Any]:
    clone = website(repo)
    if revision not in LOCKS:
        fail("usage", "unknown_lock")
    lock, first_report = load_lock(LOCKS[revision]), revision == "before"
    accounts = [boundary_account(Rng(f"{seed}:lending:{i}")) for i in range(runs)]
    positions = [boundary_account(Rng(f"{seed}:position:{i}"), plain_units=True) for i in range(runs)]
    forks = [fork_case(Rng(f"{seed}:fork:{i}")) for i in range(runs)]
    jobs = [
        *(q.job for q in QUESTIONS),
        *(["lending", manifest(legs)] for legs in accounts),
        *(["position", plain(legs)] for legs in positions),
        *(["fork", case] for case in forks),
        *(["position", plain([leg for leg in legs if not _is_zero(leg)])] for legs in positions),
    ]
    answers = iter(ask_website(clone, lock["commit"], lock["files"], "verification/child.mjs", jobs))
    minimal = {}
    for q in QUESTIONS:
        o = next(answers)
        minimal[q.id] = {"reference": q.reference(), "website": _shown(q.got(o["ok"])) if o.get("ok") else f"error: {o.get('error')}"}
    judge = Judge(first_report)
    groups: tuple[tuple[Callable[[Any, Any], None], Sequence[Any]], ...] = (
        (judge.lending, accounts),
        (judge.position, positions),
        (judge.fork, forks),
        (judge.corrected, positions),
    )
    for rule, items in groups:
        for item in items:
            rule(item, next(answers))
    generated = {area: dict(counts) for area, counts in judge.areas.items()}
    body = {
        "schema": SCHEMA_ID,
        "commit": lock["commit"],
        "seed": seed,
        "runs": runs,
        "input_digest": digest(jobs),
        "minimal": minimal,
        "generated": generated,
    }
    changed = sum(minimal[q.id]["website"] != (q.site if first_report or q.now is None else q.now) for q in QUESTIONS)
    return {**body, "unexplained": changed + sum(counts.get("unexplained", 0) for counts in generated.values()), "digest": digest(body)}
