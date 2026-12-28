"""The fifth set of anomaly tapes, frozen before its first run. Faults of one provider, one upstream, the chain and the model.

Every family is a function (s, e) -> (plan, labels, why). The fault runs from tick s to tick e. No labels means quiet.
The author of the set read the definitions and the record format. The classifier and its settings were not read.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from ...core.canonical import digest
from ...core.prng import Rng
from ...core.times import contract_ms
from ..external.expected import Exam, Label, stretches
from ..external.feeds import CALIBRATION, ChainContext, FeedPlan, ReadingContext, delayed, down, off, restated, tape, times
from ..external.scoring import summarize as _summarize
from ..external.tape import MARKETS, TICK, Case, Filtered, Record, cases, during, slot_of

NAME = "fifth"
DAY0 = contract_ms("2027-04-05T00:00:00Z") or 0
ONE, TWO = MARKETS
BOTH = MARKETS
TRIO: Mapping[str, str | None] = {"feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three"}
PAIR: Mapping[str, str | None] = {"feed.a": "up.one", "feed.b": "up.two"}

Family = tuple[FeedPlan, list[Label], str]


def _fault(who: Callable[[ReadingContext], bool], change: Callable[[Record, ReadingContext], Filtered]) -> Callable[[Record, ReadingContext], Filtered]:
    return lambda o, x: change(o, x) if who(x) else o


def _at(providers: str | tuple[str, ...], s: int, e: int, market: str | None = None) -> Callable[[ReadingContext], bool]:
    names = (providers,) if isinstance(providers, str) else providers
    return lambda x: x.provider in names and during(x.tick, s, e) and market in (None, x.market)


def _parts(received: int) -> Callable[[Record, ReadingContext], Filtered]:
    return lambda o, _x: {**o, "completeness": {"received": received, "expected": 100}}


def _label(markets: tuple[str, ...], s: int, e: int, category: str) -> list[Label]:
    return [(markets, s, e, (category,))]


def _provider(s: int, e: int, markets: tuple[str, ...] = BOTH) -> list[Label]:
    return _label(markets, s, e, "provider_incident")


def _markets_swapped(s: int, e: int) -> Family:
    plan = FeedPlan(reading=_fault(_at("feed.b", s, e), lambda o, x: {**o, "value": x.other(TWO if x.market == ONE else ONE)}))
    return plan, _provider(s, e), "One provider delivers the value of the other market under each name"


def _thousandfold(s: int, e: int) -> Family:
    return FeedPlan(reading=_fault(_at("feed.a", s, e, ONE), lambda o, _x: times(o, 1000))), _provider(s, e, (ONE,)), "One provider reports a value a thousand times too large"


def _frozen_content(s: int, e: int) -> Family:
    plan = FeedPlan(move=lambda _m, i: i * 450, reading=_fault(_at("feed.c", s, e), lambda _o, x: x.past(s - 1)))
    return plan, _provider(s, e), "One provider keeps answering with one old block while the level rises by 450 ppm per tick, as in calibration"


def _partial_batches(s: int, e: int) -> Family:
    return FeedPlan(reading=_fault(_at("feed.d", s, e), _parts(35))), _provider(s, e), "One provider delivers 35 of 100 parts; its value still agrees"


def _creeping_error(s: int, e: int) -> Family:
    plan = FeedPlan(reading=_fault(_at("feed.b", s, e), lambda o, x: off(o, (x.tick - s + 1) * 500)))
    return plan, _provider(s + 4, e), "One provider moves away by 500 ppm per tick. The label starts above 2,000 ppm"


def _flapping(s: int, e: int) -> Family:
    failing = _at("feed.a", s, e)
    return FeedPlan(reading=_fault(lambda x: failing(x) and (x.tick - s) % 5 < 3, lambda o, _x: down(o))), _provider(s, e), "One endpoint is down for three ticks in every five"


def _outage_hides_no_move(s: int, e: int) -> Family:
    plan = FeedPlan(move=lambda _m, i: 42_000 if i >= s + 4 else 0, reading=_fault(_at("feed.d", s, e), lambda o, _x: down(o)))
    return plan, _provider(s, e), "One provider is down before, during and after a real move. The provider has precedence"


def _two_unrelated_outages(s: int, e: int) -> Family:
    first, second = _at("feed.a", s, e), _at("feed.b", s + 5, e)
    return FeedPlan(reading=_fault(lambda x: first(x) or second(x), lambda o, _x: down(o))), _provider(s, e), "Two providers with different upstreams are down. Nothing is shared"


def _unknown_upstream_wrong(s: int, e: int) -> Family:
    plan = FeedPlan(providers={**TRIO, "feed.n": None}, reading=_fault(_at("feed.n", s, e), lambda o, _x: off(o, -30_000)))
    return plan, _provider(s, e), "The provider whose upstream is unknown is 3 percent too low"


def _three_mirrors_down(s: int, e: int) -> Family:
    providers = {"feed.a": "up.one", "feed.b": "up.one", "feed.c": "up.one", "feed.d": "up.two", "feed.e": "up.three"}
    plan = FeedPlan(providers=providers, reading=_fault(_at(("feed.a", "feed.b", "feed.c"), s, e), lambda o, _x: down(o)))
    return plan, _label(BOTH, s, e, "shared_upstream_failure"), "All three mirrors of one upstream are down"


def _mirrors_partial(s: int, e: int) -> Family:
    plan = FeedPlan(providers={**TRIO, "feed.d": "up.one"}, reading=_fault(_at(("feed.a", "feed.d"), s, e), _parts(20)))
    return plan, _label(BOTH, s, e, "shared_upstream_failure"), "Both mirrors of one upstream deliver 20 of 100 parts"


def _mirrors_wrong(s: int, e: int) -> Family:
    plan = FeedPlan(providers={**TRIO, "feed.d": "up.one"}, reading=_fault(_at(("feed.a", "feed.d"), s, e, TWO), lambda o, _x: off(o, 25_000)))
    return plan, _label((TWO,), s, e, "shared_upstream_failure"), "Both mirrors of one upstream are 2.5 percent too high in one market"


def _chain_stops(s: int, e: int) -> Family:
    return FeedPlan(block=lambda i: s - 1 if s <= i < e else i), _label(BOTH, s, e, "chain_incident"), "No new block for the whole time. The feeds repeat the last one"


def _finality_stops(s: int, e: int) -> Family:
    def chain(h: Record, x: ChainContext) -> Filtered:
        if x.event != "finalized" or not during(x.tick, s, e):
            return h
        block = x.block_of(s - 13, x.tick)
        return {**h, "block": block, "effective_at": block["time"]}

    return FeedPlan(chain=chain), _label(BOTH, s, e, "chain_incident"), "Blocks go on, but both nodes report an unchanged final block"


def _replacement(s: int, count: int) -> dict[str, Any]:
    """At tick s, linked headers remove the last `count` blocks."""

    def chain(h: Record, x: ChainContext) -> Filtered:
        if x.event != "head" or x.tick != s:
            return h
        gone = [x.block_of(s - n, s - 1)["hash"] for n in range(1, count + 1)]
        return [h, {**h, "id": f"{h['id']}.reorg", "event": "reorg", "basis": "linked", "ancestor": h["block"]["number"] - count - 1, "orphaned": gone}]

    return {"salt": lambda k, i: "new" if i >= s and k >= s - count else "main", "chain": chain}


def _five_blocks_replaced(s: int, _e: int) -> Family:
    return FeedPlan(**_replacement(s, 5)), _label(BOTH, s, s + 10, "chain_incident"), "Linked headers remove the last five blocks, which all feeds had read"


def _new_model_shift(s: int, e: int) -> Family:
    plan = FeedPlan(reading=_fault(_at("feed.c", s, e), lambda o, _x: {**off(o, 18_000), "model_revision": "model.m2"}))
    return plan, _label(BOTH, s, e, "model_revision"), "One provider computes with a new model, 1.8 percent higher, and goes back later"


def _crash(s: int, _e: int) -> Family:
    return FeedPlan(move=lambda _m, i: -120_000 if i >= s else 0), _label(BOTH, s, s + 6, "legitimate_change"), "All sources fall by 12 percent in one tick"


def _jump(s: int, ppm: int) -> Callable[[str, int], float]:
    return lambda m, i: ppm if m == ONE and i >= s else 0


def _two_sources_move(s: int, _e: int) -> Family:
    return FeedPlan(providers=PAIR, move=_jump(s, 35_000)), _label((ONE,), s, s + 6, "legitimate_change"), "There are two independent sources, and both move"


def _lone_source_jumps(s: int, _e: int) -> Family:
    return FeedPlan(providers={"feed.a": "up.one"}, move=_jump(s, 40_000)), _label((ONE,), s, s + 6, "insufficient_evidence"), "The only source jumps, and nobody can confirm it"


def _pair_disagrees(s: int, e: int) -> Family:
    plan = FeedPlan(providers=PAIR, reading=_fault(_at("feed.b", s, e), lambda o, _x: off(o, 28_000)))
    return plan, _label(BOTH, s, e, "unknown"), "Two independent sources differ, and there is no third"


# Quiet families have the same habit in calibration.
def _quiet_plain(_s: int, _e: int) -> Family:
    return FeedPlan(), [], "Nothing happens"


def _quiet_long_wave(_s: int, _e: int) -> Family:
    return FeedPlan(move=lambda _m, i: 14_000 * math.sin((2 * math.pi * i) / 70)), [], "A wave of 1.4 percent each way with a period of 70 ticks"


def _quiet_noisy_sources(_s: int, _e: int) -> Family:
    return FeedPlan(noise=1300), [], "Every source has noise of up to 1,300 ppm"


def _quiet_single_gaps(_s: int, _e: int) -> Family:
    return (
        FeedPlan(reading=_fault(lambda x: x.provider == "feed.b" and (x.tick + CALIBRATION) % 25 == 11, lambda _o, _x: None)),
        [],
        "One provider misses one reading every 25 ticks",
    )


def _quiet_new_schema(s: int, _e: int) -> Family:
    plan = FeedPlan(reading=_fault(lambda x: x.provider == "feed.a" and x.tick >= s, lambda o, _x: {**o, "schema_revision": "schema.v2"}))
    return plan, [], "One provider changes its schema name. Three others confirm every value"


def _quiet_tiny_price(_s: int, _e: int) -> Family:
    return FeedPlan(base=(0.0000031, 0.0000074), decimals=14), [], "Prices of a few millionths with 14 decimals"


def _quiet_late_delivery(_s: int, _e: int) -> Family:
    plan = FeedPlan(reading=_fault(lambda x: x.provider == "feed.c", lambda o, x: delayed(o, x.rng.int(12_000, 40_000))))
    return plan, [], "One provider's readings always become known 12 to 40 seconds late"


def _quiet_one_lineage(_s: int, _e: int) -> Family:
    return FeedPlan(providers={"feed.a": "up.one", "feed.b": "up.one", "feed.c": "up.one"}), [], "Three mirrors of one upstream, and a calm market"


def _quiet_deep_readings(s: int, _e: int) -> Family:
    return FeedPlan(depth=8, **_replacement(s, 2)), [], "Two blocks are replaced. All feeds read eight blocks behind the head"


def _quiet_small_restatements(_s: int, _e: int) -> Family:
    plan = FeedPlan(reading=_fault(lambda x: x.provider == "feed.d" and (x.tick + CALIBRATION) % 9 == 4, lambda o, x: [o, restated(o, x.rng.int(-200, 200), 6)]))
    return plan, [], "One provider restates every ninth reading by at most 200 ppm"


#: The order is part of the frozen set: it decides the day of each tape.
FAMILIES: Mapping[str, Callable[[int, int], Family]] = {
    f.__name__[1:]: f
    for f in (
        *(_markets_swapped, _thousandfold, _frozen_content, _partial_batches, _creeping_error, _flapping),
        *(_outage_hides_no_move, _two_unrelated_outages, _unknown_upstream_wrong),
        *(_three_mirrors_down, _mirrors_partial, _mirrors_wrong),
        *(_chain_stops, _finality_stops, _five_blocks_replaced, _new_model_shift),
        *(_crash, _two_sources_move, _lone_source_jumps, _pair_disagrees),
        *(_quiet_plain, _quiet_long_wave, _quiet_noisy_sources, _quiet_single_gaps, _quiet_new_schema),
        *(_quiet_tiny_price, _quiet_late_delivery, _quiet_one_lineage, _quiet_deep_readings, _quiet_small_restatements),
    )
}
SEEDS = (71, 72, 73)
CASES = cases(FAMILIES, SEEDS)


def build(case: Case) -> Exam:
    slot = slot_of(CASES, case)
    rng = Rng(f"{NAME}:{case.family}:{case.seed}")
    s = rng.int(20, 35)
    plan, labels, _why = FAMILIES[case.family](s, s + rng.int(16, 28))
    start = DAY0 + (slot * 300 + 150) * TICK
    return Exam(case, tape(case.family, case.seed, start, plan), stretches(start, labels, {"causes": []}, accept=False))


def set_digest() -> str:
    return digest([build(c).digest() for c in CASES])


def summarize(rows: list[Record]) -> Record:
    return _summarize(FAMILIES, rows, tolerance=False)
