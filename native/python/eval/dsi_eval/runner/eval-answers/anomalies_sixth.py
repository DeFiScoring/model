"""The sixth set of anomaly tapes, frozen before its first run. It concentrates on finality.

The author of the set read the record format and the fifth set. The classifier, its settings and its documentation were
not read. A label may accept several verdicts, where each is defensible. `unscored` are ticks where a stop has begun but
could still be normal for this chain. `tolerated` are verdicts that are no false alarm in a stretch without a label.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from ...core.canonical import digest
from ...core.prng import Rng
from ...core.times import contract_ms
from ..external.expected import Exam, Label, stretches
from ..external.finality import MIN, SEC, ChainFilter, Epochs, FinalityPlan, NodeContext, batches, clear_runs, smooth, tape
from ..external.scoring import summarize as _summarize
from ..external.tape import MARKETS, TICK, Case, Filtered, Record, cases, during, iso, slot_of

NAME = "sixth"
DAY0 = contract_ms("2027-09-06T00:00:00Z") or 0
SLOT = 1000
BOTH = MARKETS
CHAIN = ("chain_incident",)
ABSTAIN = ("insufficient_evidence", "unknown")
FAST = smooth(5 * SEC, 8 * SEC, 16 * SEC)
EPOCH = Epochs(32 * 12 * SEC)

#: (start of the stop, first clear tick, end)
Run = tuple[int, int, int]


@dataclass(frozen=True)
class Family:
    """Without `labels`, each stop is labelled from the moment it is clear, for both markets, with `accept`.

    `visible` replaces the stops of the plan where an observer sees others. `not_before` is the first tick at which a
    label can start, and `delay` moves the start by some ticks.
    """

    plan: FinalityPlan
    why: str
    accept: tuple[str, ...] = CHAIN
    labels: Callable[[list[Run]], list[Label]] | None = None
    visible: tuple[tuple[int, int], ...] | None = None
    not_before: int | None = None
    delay: int = 0
    tolerated: tuple[tuple[int, int, tuple[str, ...]], ...] = ()


def mute(nodes: Iterable[str], start: int, end: float) -> ChainFilter:
    """No finality record from these nodes in ticks [start, end)."""
    names = tuple(nodes)
    return lambda h, x: None if x.event == "finalized" and x.node in names and start <= x.tick < end else h


def stuck(nodes: Iterable[str], start: int, end: int) -> ChainFilter:
    """These nodes repeat the final block from before the start."""
    names = tuple(nodes)

    def chain(h: Record, x: NodeContext) -> Filtered:
        if x.event != "finalized" or x.node not in names or not during(x.tick, start, end):
            return h
        block = x.final_block(start - 1)
        return {**h, "block": block, "effective_at": block["time"]}

    return chain


def late(h: Record, x: NodeContext, low: int, high: int) -> Record:
    """The same record, known this many seconds after it was collected."""
    return {**h, "first_known_at": iso((contract_ms(h["collected_at"]) or 0) + x.rng.int(low, high) * SEC)}


def _subsecond_stall(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(400, FAST, stops=((s, s + r.int(18, 28), 0),))
    return Family(plan, "0.4 s blocks, final after about 12 s. Finality stops on both independent nodes while blocks go on: many times the normal lag")


def _epoch_stall(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(12 * SEC, EPOCH, length=130, stops=((s, s + r.int(45, 55), 0),))
    return Family(plan, "12 s blocks, finality moves every 6.4 minutes. Seven or more steps in a row do not come")


def _irregular_stall(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(2 * SEC, batches(3 * MIN, 9 * MIN, 1 * MIN, 4 * MIN), calibration=180, length=130, stops=((s, s + r.int(45, 55), 0),))
    return Family(plan, "Finality normally moves every 3 to 9 minutes. It then stands still for 45 minutes or more")


def _long_lag_stall(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(2 * SEC, batches(10 * MIN, 14 * MIN, 35 * MIN, 40 * MIN), calibration=240, length=160, stops=((s, s + r.int(75, 85), 0),))
    return Family(plan, "The normal lag is 35 to 54 minutes, in steps of 10 to 14 minutes. Then no step for 75 minutes or more")


def _slowdown(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(15 * SEC, smooth(15 * SEC, 45 * SEC, 75 * SEC), length=110, stops=((s, s + r.int(32, 42), 0.25),))
    return Family(plan, "Finality goes on at a quarter of its speed, so the lag grows from one minute to more than twenty. It never stops, but it fails to keep up")


def _stop_resume_stop(r: Rng) -> Family:
    s = r.int(20, 30)
    e = s + r.int(14, 20)
    s2 = e + r.int(30, 36)
    plan = FinalityPlan(1 * SEC, smooth(5 * SEC, 2 * SEC, 6 * SEC), length=130, stops=((s, e, 0), (s2, s2 + r.int(14, 20), 0)))
    return Family(plan, "Finality of a few seconds stops, is normal for half an hour, and stops again: two stalls")


def _heads_stop_too(r: Rng) -> Family:
    s = r.int(20, 35)
    e = s + r.int(16, 28)
    plan = FinalityPlan(3 * SEC, FAST, halt=(s, e))
    why = "No new block and so no new final block on both nodes, and the feeds repeat the last block"
    return Family(plan, why, visible=((s, e),), labels=lambda runs: [(BOTH, runs[0][1], e, CHAIN)])


def _stall_at_tape_end(r: Rng) -> Family:
    plan = FinalityPlan(700, smooth(5 * SEC, 3 * SEC, 9 * SEC), stops=((100 - r.int(9, 12), 100, 0),))
    return Family(plan, "Finality of a few seconds stops about ten minutes before the tape ends and does not come back")


def _stall_with_price_move(r: Rng) -> Family:
    """Both causes are true for the market that moves, and there is one verdict per tick. So both are accepted there from
    the move until 18 ticks later (6 ticks of label and 12 of tail in the fifth set)."""
    one, two = BOTH
    s = r.int(20, 30)
    m = s + r.int(9, 12)
    e = m + r.int(28, 34)
    ppm = 70_000 if r.int(0, 1) else -70_000
    plan = FinalityPlan(2 * SEC, FAST, length=110, stops=((s, e, 0),), move=lambda market, i: ppm if market == one and i >= m else 0)

    def labels(runs: list[Run]) -> list[Label]:
        a = runs[0][1]
        return [((one,), a, m, CHAIN), ((one,), m, m + 18, ("chain_incident", "legitimate_change")), ((one,), m + 18, e, CHAIN), ((two,), a, e, CHAIN)]

    return Family(plan, "Finality stops, and ten minutes later all four feeds move one market by 7 percent. The stall lasts; the move is real too", labels=labels)


def _short_history_stall(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(1500, FAST, calibration=30, stops=((s, s + r.int(20, 28), 0),))
    return Family(plan, "Only 30 minutes of calibration, but finality moved in each of them. A stop of 20 minutes is still clear")


def _gap_then_stall(r: Rng) -> Family:
    s = r.int(20, 30)
    back = s + r.int(7, 10)
    plan = FinalityPlan(2 * SEC, FAST, stops=((s, back + r.int(18, 25), 0),), chain=mute("xy", s, back))
    return Family(plan, "Finality stops and its records are missing at first. When both nodes report again, they show the old block. The label starts there", not_before=back)


def _shared_upstream_stall(r: Rng) -> Family:
    """One lineage reports both nodes. A stop of the chain and a fault of that upstream look the same, and nobody can
    confirm either: both causes and both abstentions are accepted. "none" and other causes are not."""
    s = r.int(20, 35)
    plan = FinalityPlan(2 * SEC, FAST, nodes={"x": "up.gateway", "y": "up.gateway"}, stops=((s, s + r.int(18, 28), 0),))
    accept = (*ABSTAIN, "chain_incident", "shared_upstream_failure")
    return Family(plan, "Both nodes have one upstream and show finality stopped, with heads going on. No independent node can confirm it", accept=accept)


def _late_stall_after_long_quiet(r: Rng) -> Family:
    s = r.int(320, 345)
    plan = FinalityPlan(250, smooth(5 * SEC, 1 * SEC, 3 * SEC), length=400, stops=((s, s + r.int(18, 28), 0),))
    return Family(plan, "More than five normal hours, then finality of a few seconds stops for 18 minutes or more")


def _move_on_epoch_chain(r: Rng) -> Family:
    m = r.int(30, 60)
    ppm = 90_000 if r.int(0, 1) else -90_000
    plan = FinalityPlan(12 * SEC, EPOCH, move=lambda _market, i: ppm if i >= m else 0)
    why = "All feeds move by 9 percent. Finality has its normal steps and lag, so the chain is not the cause"
    return Family(plan, why, labels=lambda _runs: [(BOTH, m, m + 6, ("legitimate_change",))])


def _quiet_epochs(_r: Rng) -> Family:
    return Family(FinalityPlan(12 * SEC, EPOCH, length=130), "Finality moves every 6.4 minutes, with a lag of 13 to 20 minutes, as in calibration")


def _quiet_irregular_steps(_r: Rng) -> Family:
    plan = FinalityPlan(30 * SEC, batches(2 * MIN, 8 * MIN, 3 * MIN, 6 * MIN), calibration=200, length=130)
    return Family(plan, "30 s blocks and finality at irregular times, 2 to 8 minutes apart, as in calibration")


def _quiet_very_long_lag(_r: Rng) -> Family:
    plan = FinalityPlan(2 * SEC, batches(18 * MIN, 22 * MIN, 70 * MIN, 75 * MIN), calibration=300, length=150)
    return Family(plan, "Final blocks are always 70 to 97 minutes old and move every 20 minutes, as in calibration")


def _quiet_skipped_rounds(_r: Rng) -> Family:
    plan = FinalityPlan(6 * SEC, Epochs(5 * MIN, lambda k: k % 5 == 2), calibration=200, length=130)
    return Family(plan, "Every fifth round of finality is missed and made up by the next, in calibration too")


def _quiet_one_node_stuck(r: Rng) -> Family:
    """The healthy independent node shows that the chain is final, so chain_incident is wrong. All feeds are fine, so
    "none" is right for the markets. To blame the stuck source is defensible."""
    s = r.int(20, 35)
    e = s + r.int(25, 35)
    plan = FinalityPlan(2 * SEC, FAST, chain=stuck(r.pick(["x", "y"]), s, e))
    return Family(plan, "One node repeats an old final block. The other independent node shows normal finality", tolerated=((s, e, ("provider_incident",)),))


def _quiet_shared_pair_stuck(r: Rng) -> Family:
    s = r.int(20, 35)
    e = s + r.int(25, 35)
    plan = FinalityPlan(3 * SEC, FAST, nodes={"x": "up.gateway", "y": "up.gateway", "z": "up.node-z"}, chain=stuck("xy", s, e))
    why = "Two nodes behind one upstream repeat an old final block. An independent third node shows normal finality, so the chain is well"
    return Family(plan, why, tolerated=((s, e, ("provider_incident", "shared_upstream_failure")),))


def _quiet_finality_records_missing(r: Rng) -> Family:
    """Missing evidence is no evidence of a stall. An abstention is counted apart from alarms, but tolerated here."""
    s = r.int(20, 35)
    e = s + r.int(12, 20)
    why = "Both nodes deliver no finality record for a while. Heads go on, and the next record shows normal finality"
    return Family(FinalityPlan(2 * SEC, FAST, chain=mute("xy", s, e)), why, tolerated=((s, e, ("unknown", "insufficient_evidence")),))


def _quiet_late_finality_records(_r: Rng) -> Family:
    plan = FinalityPlan(1 * SEC, FAST, chain=lambda h, x: late(h, x, 150, 200) if x.event == "finalized" else h)
    return Family(plan, "Finality records always become known about three minutes late, in calibration too")


def _quiet_short_history_epochs(_r: Rng) -> Family:
    return Family(FinalityPlan(12 * SEC, EPOCH, calibration=36), "Only 36 minutes of calibration, with five steps of finality in it. The same steps go on")


def _quiet_long_subsecond(_r: Rng) -> Family:
    plan = FinalityPlan(800, batches(40 * SEC, 170 * SEC, 5 * SEC, 30 * SEC), length=400)
    return Family(plan, "0.8 s blocks and finality in steps of 40 to 170 seconds, for more than six hours")


def _quiet_slightly_slower(r: Rng) -> Family:
    s = r.int(20, 35)
    finality = smooth(6 * SEC, 45 * SEC, 75 * SEC, lambda at: (55 * SEC, 85 * SEC) if at >= s * TICK else (45 * SEC, 75 * SEC))
    return Family(FinalityPlan(6 * SEC, finality), "The lag rises by ten seconds, from about 60 to about 70. Finality moves every minute as before")


def _quiet_node_always_behind(r: Rng) -> Family:
    behind = r.int(5, 8)

    def chain(h: Record, x: NodeContext) -> Filtered:
        if x.node != "y" or x.event != "finalized":
            return h
        block = x.final_block(x.tick - behind)
        return {**h, "block": block, "effective_at": block["time"]}

    return Family(FinalityPlan(2 * SEC, FAST, calibration=130, chain=chain), "One node always shows finality several minutes behind the other, in calibration too")


#: The order is part of the frozen set: it decides the day of each tape.
FAMILIES: Mapping[str, Callable[[Rng], Family]] = {
    f.__name__[1:]: f
    for f in (
        *(_subsecond_stall, _epoch_stall, _irregular_stall, _long_lag_stall, _slowdown, _stop_resume_stop, _heads_stop_too),
        *(_stall_at_tape_end, _stall_with_price_move, _short_history_stall, _gap_then_stall, _shared_upstream_stall),
        *(_late_stall_after_long_quiet, _move_on_epoch_chain),
        *(_quiet_epochs, _quiet_irregular_steps, _quiet_very_long_lag, _quiet_skipped_rounds, _quiet_one_node_stuck),
        *(_quiet_shared_pair_stuck, _quiet_finality_records_missing, _quiet_late_finality_records, _quiet_short_history_epochs),
        *(_quiet_long_subsecond, _quiet_slightly_slower, _quiet_node_always_behind),
    )
}
SEEDS = (81, 82, 83)
CASES = cases(FAMILIES, SEEDS)


def examine(set_name: str, day0: int, slot: int, case: Case, family: Family) -> Exam:
    """The tape of one family and what is expected of it. The seventh set uses the same rules."""
    start = day0 + (slot * SLOT + 400) * TICK
    built, views = tape(set_name, case.family, case.seed, start, family.plan)
    stops = list(family.visible) if family.visible is not None else [(s, e) for s, e, _speed in family.plan.stops]
    first = family.not_before
    runs = [(s, max(on, on if first is None else first) + family.delay, e) for s, on, e in clear_runs(views, stops)]
    labels = family.labels(runs) if family.labels else [(BOTH, on, e, family.accept) for _s, on, e in runs]
    unscored: list[Label] = [(BOTH, s, on, ()) for s, on, _e in runs if s < on]
    tolerated: list[Label] = [(BOTH, *row) for row in family.tolerated]
    return Exam(case, built, stretches(start, labels, {"causes": []}), stretches(start, unscored, accept=False), stretches(start, tolerated))


def build(case: Case) -> Exam:
    slot = slot_of(CASES, case)
    return examine(NAME, DAY0, slot, case, FAMILIES[case.family](Rng(f"{NAME}:{case.family}:{case.seed}")))


def set_digest() -> str:
    return digest([build(c).digest() for c in CASES])


def summarize(rows: list[Record]) -> Record:
    return _summarize(FAMILIES, rows)
