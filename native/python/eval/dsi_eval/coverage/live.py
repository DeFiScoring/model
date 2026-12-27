"""Checks the lending readers that the website serves, at a pinned revision, against invented chain answers.

A case shows what the code does with an answer. It does not show that a user met it. `before` is website main of
2026-12-25, where the gaps were found. `current` is main later on 2026-12-26 (`d740b725`), with the corrected alert check.

The arithmetic of Compound III and Morpho Blue is not written here a second time. The caller passes a `LendingReference`,
which is the Rust library behind `native_lending.py`. Without one the answer is `unavailable`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol

from ..core.canonical import digest, same
from ..core.errors import fail
from ..core.exact import round_to
from .generate import Rng
from .pinned import ask_website, load_lock, website

SCHEMA_ID = "dsi.live-lending-check/1"
LOCKS = {"before": "live/lock.json", "current": "live/lock.current.json"}
WAD = 10**18
INDEX_SCALE = 10**15
PRICE_SCALE = 10**36
_E8, _USDC = 10**8, 10**6


@dataclass(frozen=True)
class CometAsset:
    balance: int = WAD
    price: int = 1000 * _E8
    scale: int = WAD
    borrow_factor: int = 85 * WAD // 100
    liquidate_factor: int = 90 * WAD // 100
    liquidation_factor: int = 95 * WAD // 100


@dataclass(frozen=True)
class CometPosition:
    """Debt 1,000 and two collaterals of 1,000 at 90%, so the health factor is 1.8."""

    principal: int = 1000 * _USDC
    borrow_index: int = INDEX_SCALE
    base_price: int = _E8
    base_scale: int = _USDC
    assets: tuple[CometAsset, ...] = (CometAsset(), CometAsset())


@dataclass(frozen=True)
class CometVerdict:
    debt: int
    liquidatable: bool


@dataclass(frozen=True)
class MorphoMarket:
    borrow_assets: int
    borrow_shares: int
    lltv: int


@dataclass(frozen=True)
class Accrual:
    market: MorphoMarket
    rate: int
    seconds: int
    shares: int


@dataclass(frozen=True)
class MorphoPosition:
    shares: int
    collateral: int
    price: int
    market: MorphoMarket


@dataclass(frozen=True)
class MorphoVerdict:
    """The debt and the limit that the contract compares, in loan units."""

    debt: int
    limit: int
    liquidatable: bool


class LendingReference(Protocol):
    """Lending arithmetic from an owner outside this package. Each call takes many inputs, because it can be a process."""

    def comet(self, positions: Sequence[CometPosition]) -> Sequence[CometVerdict]: ...

    def morpho_accrued(self, accruals: Sequence[Accrual]) -> Sequence[tuple[MorphoMarket, int]]:
        """The market with its interest added, and the debt in loan units of these shares, rounded up."""
        ...

    def morpho(self, positions: Sequence[MorphoPosition]) -> Sequence[MorphoVerdict]: ...


# Encoded calls and answers -------------------------------------------------------------------------------------------

_USER = ("ab" * 20).rjust(64, "0")
# Public contract addresses from the website's registry, for Ethereum and Base.
_COMET = "0xc3d688b66703497daa19211eedff47f25384cdc3"
_AAVE = {"ethereum": "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2", "base": "0xa238dd80c259a72e81d7e4664a9801593f98d1c5"}
_BLUE = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"

Reads = dict[str, str | None]


def _word(n: int) -> str:
    return f"{n % 2**256:064x}"


def _words(*numbers: int) -> str:
    return "0x" + "".join(map(_word, numbers))


def _address(n: int) -> int:
    return int("c" * 36 + f"{n:04x}", 16)


def comet_reads(p: CometPosition, verdict: CometVerdict) -> Reads:
    """A Comet market with this account in it. Everything is readable unless a case removes an answer."""
    feed = _address(0xFEED)
    found = {
        f"0xdc4abafd{_USER}": _words(-p.principal, 0, 0, 0, 0),
        f"0x374c49b4{_USER}": _words(verdict.debt),
        "0xe7dad6bd": _words(feed),
        f"0x41976e09{_word(feed)}": _words(p.base_price),
        "0xa46fe83b": _words(len(p.assets)),
    }
    for i, a in enumerate(p.assets):
        token, price_feed = _address(i + 1), _address(i + 0x100)
        found[f"0xc8c7fe6b{_word(i)}"] = _words(i, token, price_feed, a.scale, a.borrow_factor, a.liquidate_factor, a.liquidation_factor, 0)
        found[f"0x2b92a07d{_USER}{_word(token)}"] = _words(a.balance, 0)
        found[f"0x41976e09{_word(price_feed)}"] = _words(a.price)
    found[f"0x042e02cf{_USER}"] = _words(int(verdict.liquidatable))
    return {f"{_COMET}:{call}": answer for call, answer in found.items()}


def _aave_key(chain: str) -> str:
    return f"{_AAVE[chain]}:0xbf92857c{_USER}"


def _aave_reads(chain: str, collateral: int, debt: int, health: int) -> Reads:
    return {_aave_key(chain): _words(collateral, debt, 0, 8000, 7500, health)}


def _without(reads: Reads, *calls: str) -> Reads:
    return {**reads, **{f"{_COMET}:{call}": None for call in calls}}


_BALANCE_2 = f"0x2b92a07d{_USER}{_word(_address(2))}"
_PRICES = [f"0x41976e09{_word(_address(n))}" for n in (0x100, 0x101)]
_INFO_2, _COUNT = f"0xc8c7fe6b{_word(1)}", "0xa46fe83b"
_ACCOUNT = [f"0xdc4abafd{_USER}", f"0x374c49b4{_USER}", f"0x70a08231{_USER}"]
_AAVE_UNREAD: Reads = {_aave_key("ethereum"): None}
_ID, _ID_2 = "1d" * 32, "2e" * 32
_BORROW = "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"


def _log(market: str) -> dict[str, Any]:
    return {"topics": [_BORROW, f"0x{market}", f"0x{_USER}"]}


_LOGS = [_log(_ID)]


def _blue_reads(price: int | None) -> Reads:
    """One Morpho market where this account borrowed 100 of 1,000. A price of None means that the oracle read failed."""
    shares, loan, oracle = 1000 * _USDC * 10**6, 1000 * _USDC, _address(0xACC)
    return {
        f"{_BLUE}:0x93c52062{_ID}{_USER}": _words(0, shares // 10, WAD),
        f"{_BLUE}:0x5c60e39a{_ID}": _words(0, 0, loan, shares, 0, 0),
        f"{_BLUE}:0x2c3c9157{_ID}": _words(1, 2, oracle, 0, 80 * WAD // 100),
        f"0x{oracle:x}:0xa035b1fe": None if price is None else _words(price),
    }


_PRICE = 150 * 10**24  # 150 loan units with 6 decimals for one collateral unit with 18
_SECOND_UNREAD: Reads = {f"{_BLUE}:{call}": None for call in (f"0x93c52062{_ID_2}{_USER}", f"0x5c60e39a{_ID_2}", f"0x2c3c9157{_ID_2}")}


def _read(reads: Reads, logs: Any = (), **more: Any) -> dict[str, Any]:
    return {"what": "read", "reads": reads, "logs": None if logs is None else list(logs), **more}


def _alert(reads: Reads) -> dict[str, Any]:
    return {"what": "alert", "reads": reads}


def _state(reads: Reads) -> dict[str, Any]:
    return {"what": "alert_state", "reads": reads, "snapshot": 1.02}


# What a case takes from the website's answer ---------------------------------------------------------------------------

_ABSENT = object()  # a field that the website did not give is left out, and is not null
View = Callable[[Sequence[Any]], Any]


def _given(**fields: Any) -> dict[str, Any]:
    return {name: value for name, value in fields.items() if value is not _ABSENT}


def _twelve(x: Any) -> Any:
    """Twelve significant digits, ties away from zero."""
    if not isinstance(x, int | float) or isinstance(x, bool):
        return x
    return float(Decimal(x).normalize(Context(prec=12, rounding=ROUND_HALF_UP)))


def _hf(x: Any) -> Any:
    return _twelve((x or {}).get("healthFactor"))


def _seen(p: Mapping[str, Any]) -> dict[str, Any]:
    return _given(position=p.get("hasPosition", _ABSENT), hf=_hf(p), unknown=True if p.get("unknown") else _ABSENT)


def _page(x: Mapping[str, Any]) -> dict[str, Any]:
    return _given(band=x.get("band", _ABSENT), complete=x.get("complete"), partial_score=x.get("partial", _ABSENT))


def _none_found(x: Mapping[str, Any]) -> bool:
    return re.search("positions found", str(x["pillar"].get("text"))) is not None


def _over(record: Mapping[str, Any] | None, divisor: int) -> float | None:
    return record["seconds"] / divisor if record and "seconds" in record else None


def _protocol(name: str, *fields: str) -> View:
    """The view of one protocol of the first answer, with the named extra fields."""

    def view(xs: Sequence[Any]) -> dict[str, Any]:
        x = xs[0]
        p = x[name]
        extra: dict[str, Callable[[], Any]] = {
            "marked_read": lambda: p.get("collateralRead", _ABSENT),
            "contract_says_liquidatable": lambda: p.get("isLiquidatable", _ABSENT),
            "markets_with_debt": lambda: p.get("marketsWithDebt", _ABSENT),
            "band": lambda: x.get("band", _ABSENT),
            "pillar": lambda: x["pillar"].get("value", _ABSENT),
            "pillar_real": lambda: x["pillar"].get("real", _ABSENT),
            "says_none_found": lambda: _none_found(x),
        }
        return {**_seen(p), **_given(**{field: extra[field]() for field in fields})}

    return view


def _recovered_list(xs: Sequence[Any]) -> Any:
    first, second = xs
    kept = second.get("kept")
    assets = (kept or {}).get("assets", _ABSENT)
    return _given(first=_hf(first["compound"]), after_recovery=_hf(second["compound"]), kept_assets=assets, kept_days=_over(kept, 86400))


def _recovered_alert(xs: Sequence[Any]) -> Any:
    first, second = xs
    stored = first.get("stored")
    positions = ((json.loads(stored["value"]) if stored else None) or {}).get("positions")
    count = None if positions is None else len(positions)
    return _given(first=first.get("source", _ABSENT), stored=count, hours=_over(stored, 3600), after_recovery=_hf(second))


def _recovered_chain(xs: Sequence[Any]) -> Any:
    first, second = xs
    return _given(first=first.get("source", _ABSENT), first_hf=_hf(first), hours=_over(first.get("stored"), 3600), after_recovery=_hf(second))


def _alert_state(xs: Sequence[Any]) -> Any:
    health = xs[0].get("health")
    return {"hf": _hf(health), "source": (health or {}).get("source")}


def _alert_rule(xs: Sequence[Any]) -> Any:
    """The state, and what the rule for a limit of 1.1 does with it."""
    x = xs[0]
    partial = True if (x.get("health") or {}).get("partial") else _ABSENT
    rule = x["rule"]
    return {**_alert_state(xs), **_given(partial=partial, fires=rule.get("fire", _ABSENT), reason=rule.get("reason", _ABSENT))}


def _alone(xs: Sequence[Any]) -> Any:
    p = xs[0]["compound"]
    return {**_given(hf=_hf(p), marked_read=p.get("collateralRead", _ABSENT)), **_page(xs[0])}


@dataclass(frozen=True)
class Case:
    """`site` is what the first revision gives, and `now` what the current one gives where it changed. `want` is what
    the inputs support."""

    id: str
    steps: list[dict[str, Any]]
    got: View
    want: Any
    site: Any = None
    now: Any = None

    def expected(self, revision: str) -> Any:
        given = (self.now, self.site, self.want) if revision == "current" else (self.site, self.want)
        return next(x for x in given if x is not None)


_AT_LIMIT = CometPosition(principal=1790 * _USDC)
_UNDER = CometPosition(principal=1900 * _USDC)


def cases(reference: LendingReference) -> tuple[Case, ...]:
    positions = (CometPosition(), _AT_LIMIT, _UNDER)
    full, at_limit, under = (comet_reads(p, v) for p, v in zip(positions, reference.comet(positions), strict=True))
    healthy = _aave_reads("ethereum", 300 * _E8, 80 * _E8, 3 * WAD)
    base_at_limit = _aave_reads("base", 300 * _E8, 238 * _E8, 1008 * WAD // 1000)
    not_covered = {"position": False, "hf": None, "pillar_real": False, "says_none_found": True}
    unknown_page = {"band": "unknown", "complete": False, "partial_score": True}
    old_page = {"band": "no-debt", "complete": None, "partial_score": False}
    no_verdict = {"position": True, "hf": None, "marked_read": False}
    wrong_verdict = {"position": True, "hf": 0.9, "marked_read": True}
    snapshot_kept = {"hf": 1.02, "source": "snapshot"}
    risky = {"hf": 1.2, "band": "risky", "complete": False, "partial_score": True}
    alone = {"hf": 0.99, "marked_read": False, "band": "liquidatable", "complete": False, "partial_score": True}
    from_node = {"position": True, "hf": 1.2}
    return (
        Case("compound_complete", [_read(full)], _protocol("compound", "band"), {"position": True, "hf": 1.8, "band": "caution"}),
        Case(
            "compound_balance_unread",
            [_read(_without(full, _BALANCE_2))],
            _protocol("compound", "marked_read", "contract_says_liquidatable", "band", "pillar"),
            "undetermined: one collateral balance is unknown",
            {**wrong_verdict, "contract_says_liquidatable": False, "band": "liquidatable", "pillar": 0},
            {**no_verdict, "contract_says_liquidatable": None, "band": "unknown", "pillar": 50},
        ),
        Case(
            "compound_price_unread",
            [_read(_without(full, _PRICES[1]))],
            _protocol("compound", "marked_read", "band", "pillar"),
            "undetermined: one collateral price is unknown",
            {**wrong_verdict, "band": "liquidatable", "pillar": 0},
            {**no_verdict, "band": "unknown", "pillar": 50},
        ),
        Case(
            "compound_all_prices_unread",
            [_read(_without(full, *_PRICES))],
            _protocol("compound", "band", "pillar"),
            "undetermined, with debt",
            {"position": True, "hf": None, "band": "no-debt", "pillar": 50},
            {"position": True, "hf": None, "band": "unknown", "pillar": 50},
        ),
        Case(
            "compound_asset_list_unread",
            [_read(_without(full, _COUNT))],
            _protocol("compound", "marked_read", "band"),
            "undetermined, with debt",
            {**no_verdict, "band": "no-debt"},
            {**no_verdict, "band": "unknown"},
        ),
        Case(
            "compound_partial_list_is_kept",
            [_read(_without(full, _INFO_2)), _read(full)],
            _recovered_list,
            "1.8 after the read works again",
            {"first": 0.9, "after_recovery": 0.9, "kept_assets": 1, "kept_days": 7},
            {"first": None, "after_recovery": 1.8, "kept_assets": 2, "kept_days": 7},
        ),
        Case(
            "compound_account_unread",
            [_read(_without(full, *_ACCOUNT))],
            _protocol("compound", "pillar_real", "says_none_found", "band"),
            "unknown",
            {**not_covered, "band": "no-debt"},
            {**not_covered, "band": "unknown"},
        ),
        Case(
            "aave_account_unread",
            [_read(_AAVE_UNREAD)],
            _protocol("aave", "pillar_real", "says_none_found", "band"),
            "unknown",
            {**not_covered, "band": "no-debt"},
            {**not_covered, "band": "unknown"},
        ),
        Case("morpho_complete", [_read(_blue_reads(_PRICE), _LOGS)], _protocol("morpho", "band"), {"position": True, "hf": 1.2, "band": "risky"}),
        Case(
            "morpho_price_unread",
            [_read(_blue_reads(None), _LOGS)],
            _protocol("morpho", "markets_with_debt", "pillar_real", "says_none_found"),
            "undetermined, with debt",
            {**not_covered, "markets_with_debt": 1},
            {"position": True, "hf": None, "markets_with_debt": 1, "pillar_real": True, "says_none_found": False},
        ),
        Case("morpho_search_fails", [_read({}, None)], _protocol("morpho"), {"position": False, "hf": None, "unknown": True}),
        Case(
            "alert_all_unread",
            [_alert(_AAVE_UNREAD)],
            lambda xs: _given(source=xs[0].get("source", _ABSENT), stored=xs[0].get("stored", _ABSENT)),
            {"source": "unknown", "stored": None},
        ),
        Case(
            "alert_compound_unread",
            [_alert(_without({}, *_ACCOUNT)), _alert(at_limit)],
            _recovered_alert,
            "unknown, nothing stored, then 1.0056",
            {"first": "live", "stored": 0, "hours": 1, "after_recovery": None},
            {"first": "unknown", "stored": None, "hours": None, "after_recovery": 1.00558659218},
        ),
        Case(
            "alert_one_chain_unread",
            [_alert({**healthy, _aave_key("base"): None}), _alert({**healthy, **base_at_limit})],
            _recovered_chain,
            "partial at first, then 1.008",
            {"first": "live", "first_hf": 3, "hours": 6, "after_recovery": 3},
            {"first": "live", "first_hf": 3, "hours": None, "after_recovery": 1.008},
        ),
        Case(
            "page_says_what_is_missing",
            [_read(_without(full, _BALANCE_2)), _read(_blue_reads(None), _LOGS), _read(_AAVE_UNREAD)],
            lambda xs: [_page(x) for x in xs],
            "unknown, incomplete, and a partial score in all three",
            [{**old_page, "band": "liquidatable"}, old_page, old_page],
            [unknown_page] * 3,
        ),
        Case("short_answer", [_read({_aave_key("ethereum"): "0x00"})], lambda xs: _page(xs[0]), unknown_page, old_page, unknown_page),
        Case(
            "compound_contract_verdict_stands_alone",
            [_read(_without(under, _BALANCE_2))],
            _alone,
            alone,
            {"hf": 0.473684210526, "marked_read": True, "band": "liquidatable", "complete": None, "partial_score": False},
            alone,
        ),
        Case(
            "morpho_second_market_unread",
            [_read({**_blue_reads(_PRICE), **_SECOND_UNREAD}, [*_LOGS, _log(_ID_2)])],
            lambda xs: {"hf": _hf(xs[0]["morpho"]), **_page(xs[0])},
            risky,
            {**risky, "complete": None, "partial_score": False},
            risky,
        ),
        Case(
            "morpho_node_answers_for_the_explorer",
            [_read(_blue_reads(_PRICE), None, node_logs=_LOGS)],
            _protocol("morpho"),
            from_node,
            {"position": False, "hf": None, "unknown": True},
            from_node,
        ),
        Case("alert_state_complete", [_state(at_limit)], _alert_state, {"hf": 1.00558659218, "source": "live"}),
        Case("alert_state_nothing_answers", [_state(_AAVE_UNREAD)], _alert_state, snapshot_kept),
        Case(
            "alert_state_collateral_unread",
            [_state(_without(at_limit, _BALANCE_2))],
            _alert_state,
            snapshot_kept,
            {"hf": 0.502793296089, "source": "live"},
            snapshot_kept,
        ),
        Case(
            "alert_state_healthy_chain_hides_the_unread_one",
            [_state({**healthy, **_without(at_limit, _BALANCE_2)})],
            _alert_rule,
            "partial: 3 on one market, unknown on the other",
            {"hf": 0.502793296089, "source": "live", "fires": True, "reason": "liquidation_risk_hf_0.503"},
            {"hf": 3, "source": "live", "partial": True, "fires": False, "reason": "not_ready:partial_health_factor"},
        ),
    )


# Generated Morpho positions at the liquidation boundary ------------------------------------------------------------------


@dataclass(frozen=True)
class MorphoCase:
    accrual: Accrual
    offset: int
    price: int


@dataclass(frozen=True)
class Boundary:
    """`stored` is what the website reads. `actual` has the interest since the last update, as the contract adds first."""

    case: MorphoCase
    stored: MorphoPosition
    actual: MorphoPosition


def morpho_case(r: Rng) -> MorphoCase:
    assets = r.int(1, 10**9) * 10 ** r.int(0, 6)
    lltv = r.pick((385, 625, 770, 860, 915, 945)) * WAD // 1000
    par = assets * 1_000_000
    market = MorphoMarket(assets, par - par * r.int(0, 200) // 1000, lltv)
    shares = market.borrow_shares // r.int(1, 50) + 1
    rate, seconds, price = r.int(0, 8 * 10**9), r.pick((0, 12, 3600, 86400, 604800)), r.int(1, 10**9) * 10**21
    return MorphoCase(Accrual(market, rate, seconds, shares), r.int(-3, 3), price)


def boundaries(seed: str, runs: int, reference: LendingReference) -> list[Boundary]:
    drawn = [morpho_case(Rng(f"{seed}:morpho:{i}")) for i in range(runs)]
    found = []
    for c, (now, debt) in zip(drawn, reference.morpho_accrued([c.accrual for c in drawn]), strict=True):
        need = debt * WAD // c.accrual.market.lltv
        collateral = max(1, need * PRICE_SCALE // c.price + c.offset)
        stored, actual = (MorphoPosition(c.accrual.shares, collateral, c.price, market) for market in (c.accrual.market, now))
        found.append(Boundary(c, stored, actual))
    return found


def _job(p: MorphoPosition) -> list[Any]:
    fields = {
        "collateral": p.collateral, "borrowShares": p.shares, "totalBorrowAssets": p.market.borrow_assets,
        "totalBorrowShares": p.market.borrow_shares, "lltv": p.market.lltv, "price": p.price,
    }  # fmt: skip
    return ["morpho", {name: str(value) for name, value in fields.items()}]


def tally(found: Sequence[Boundary], answers: Sequence[Mapping[str, Any]], verdicts: Sequence[MorphoVerdict]) -> tuple[dict[str, int], dict[str, int]]:
    """How often the website's verdict differs from the contract's, and the largest overstatement in parts per million."""
    counts = dict.fromkeys(("same_verdict", "website_safe_contract_liquidatable", "website_liquidatable_contract_safe", "of_those_without_interest", "unexplained"), 0)
    over: dict[str, int] = {}
    for b, answer, verdict in zip(found, answers, verdicts, strict=True):
        site = (answer.get("ok") or {}).get("hf")
        if not isinstance(site, int | float) or isinstance(site, bool):
            counts["unexplained"] += 1
            continue
        if verdict.limit > 10**9:
            # Doubles on purpose: it is the size of a rounding effect, and it must equal the published figures.
            ppm = round_to(Fraction((site * float(verdict.debt) / float(verdict.limit) - 1) * 1e6))
            seconds = str(b.case.accrual.seconds)
            over[seconds] = max(over.get(seconds, 0), ppm)
        if (site < 1) == verdict.liquidatable:
            counts["same_verdict"] += 1
            continue
        counts["website_safe_contract_liquidatable" if verdict.liquidatable else "website_liquidatable_contract_safe"] += 1
        if b.case.accrual.seconds == 0 or b.case.accrual.rate == 0:
            counts["of_those_without_interest"] += 1
    return counts, over


def compare(repo: str | Path | None, reference: LendingReference | None, *, seed: str = "live-20261225", runs: int = 2000, revision: str = "current") -> dict[str, Any]:
    clone = website(repo)
    if reference is None:
        fail("unavailable", "lending_reference_missing")
    if revision not in LOCKS:
        fail("usage", "unknown_lock")
    lock, listed = load_lock(LOCKS[revision]), cases(reference)
    found = boundaries(seed, runs, reference)
    jobs = [*(["read", {"steps": c.steps}] for c in listed), *(_job(b.stored) for b in found)]
    answers = ask_website(clone, lock["commit"], lock["files"], "live.mts", jobs)
    results: dict[str, Any] = {}
    for c, answer in zip(listed, answers, strict=False):
        results[c.id] = {"website": c.got(answer["ok"]), "reference": c.want} if answer.get("ok") else {"error": answer.get("error")}
    counts, over = tally(found, answers[len(listed) :], reference.morpho([b.actual for b in found]))
    changed = [c.id for c in listed if "website" not in results[c.id] or not same(results[c.id]["website"], c.expected(revision))]
    body = {
        "schema": SCHEMA_ID,
        "commit": lock["commit"],
        "seed": seed,
        "runs": runs,
        "input_digest": digest(jobs),
        "cases": results,
        "morpho_boundary": counts,
        "morpho_largest_overstatement_ppm_by_seconds_since_update": over,
    }
    return {**body, "changed": changed, "digest": digest(body)}
