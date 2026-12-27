"""The seventh set of anomaly tapes, frozen before its first run. Two topics:

  A  a stall of the final block that one independent lineage reports, against one that two report
  B  stretches without any finality report, against a real stall before, during or after such a gap

The author of the set read the sixth set and its first scores, and not the classifier, its settings, its definitions or
its tests. What an honest observer can say, used for every label:

  two lineages show the same old final block     chain_incident
  only one lineage shows it, nobody else speaks  an abstention: chain fault and source fault look the same
  any trusted lineage shows normal progress      the chain is well
  no report at all                               no evidence of a stall: "none", or an abstention
  no report, or one lineage left, after two      the stall stays the last thing known: chain_incident
  lineages had confirmed a stall                 or an abstention, but not "none"
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping

from ...core.canonical import digest
from ...core.prng import Rng
from ...core.times import contract_ms
from ..external.expected import Exam, Label
from ..external.finality import MIN, SEC, ChainFilter, Epochs, FinalityPlan, NodeContext, batches, smooth
from ..external.scoring import summarize as _summarize
from ..external.tape import MARKETS, NODES, Case, Filtered, Record, cases, during, slot_of
from .anomalies_sixth import ABSTAIN, CHAIN, EPOCH, FAST, Family, Run, examine, late, mute, stuck

NAME = "seventh"
DAY0 = contract_ms("2028-01-10T00:00:00Z") or 0
BOTH = MARKETS
EITHER = (*CHAIN, *ABSTAIN)
SHARED = {"x": "up.gateway", "y": "up.gateway"}


def _absent_until(node: str, tick: int) -> ChainFilter:
    """No record at all from this node before this tick."""
    return lambda h, x: None if x.node == node and x.tick < tick else h


def _relabel(upstream: str, start: int, end: float = math.inf) -> ChainFilter:
    """The upstream that node y names in ticks [start, end)."""
    return lambda h, x: {**h, "upstream": upstream} if x.node == "y" and start <= x.tick < end else h


def _holes(r: Rng, start: int, end: int) -> ChainFilter:
    """Short holes in the finality records, in calibration too. Some holes hit one node, some both."""
    gone: set[tuple[str, int]] = set()
    tick = start + r.int(3, 10)
    while tick < end:
        names = r.pick(["x", "y", "xy", "xy"])
        gone.update((name, k) for k in range(tick, tick + r.int(2, 6)) for name in names)
        tick += r.int(9, 16)
    return lambda h, x: None if x.event == "finalized" and (x.node, x.tick) in gone else h


# A. Who reports the stall?
def _one_gateway_long_epoch_stall(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(12 * SEC, EPOCH, length=130, nodes=SHARED, stops=((s, s + r.int(45, 60), 0),))
    why = "Both nodes share one upstream. Seven or more epochs do not become final, heads go on. One lineage says so and nobody can confirm it"
    return Family(plan, why, accept=ABSTAIN)


def _other_lineage_silent(r: Rng) -> Family:
    s = r.int(25, 38)
    e = s + r.int(14, 24)
    plan = FinalityPlan(2 * SEC, FAST, stops=((s, e, 0),), chain=mute("y", s - r.int(6, 12), e + 8))
    why = "The second lineage stops sending finality records some minutes before the stall and sends heads only. The first lineage alone shows the old final block"
    return Family(plan, why, accept=ABSTAIN)


def _second_lineage_joins_midway(r: Rng) -> Family:
    s = r.int(20, 32)
    m = s + r.int(22, 30)
    plan = FinalityPlan(15 * SEC, smooth(15 * SEC, 45 * SEC, 75 * SEC), length=130, stops=((s, m + r.int(18, 28), 0),), chain=_absent_until("y", m))
    why = "One node alone reports the stall. A second, independent node appears for the first time more than twenty minutes later and shows the same old final block"
    return Family(plan, why, labels=lambda runs: [(BOTH, runs[0][1], m, ABSTAIN), (BOTH, m, runs[0][2], CHAIN)])


def _second_lineage_leaves_midway(r: Rng) -> Family:
    s = r.int(20, 32)
    m = s + r.int(28, 34)
    e = m + r.int(24, 32)
    plan = FinalityPlan(12 * SEC, EPOCH, length=140, stops=((s, e, 0),), chain=mute("y", m, e + 15))
    why = "Two lineages confirm a stall of epochs. Then one of them sends no more finality records, and the other goes on to show the same old block"
    return Family(plan, why, labels=lambda runs: [(BOTH, runs[0][1], m, CHAIN), (BOTH, m, runs[0][2], EITHER)])


def _second_lineage_always_late(r: Rng) -> Family:
    s = r.int(20, 35)
    plan = FinalityPlan(1 * SEC, smooth(5 * SEC, 2 * SEC, 6 * SEC), stops=((s, s + r.int(20, 30), 0),), chain=lambda h, x: late(h, x, 240, 290) if x.node == "y" else h)
    why = "All records of the second lineage become known four to five minutes late, in calibration too. The label starts when its late records confirm the stall"
    return Family(plan, why, delay=5)


def _upstreams_merge_then_stall(r: Rng) -> Family:
    s = r.int(28, 38)
    change = s - r.int(9, 15)
    finality = batches(3 * MIN, 8 * MIN, 1 * MIN, 4 * MIN)
    plan = FinalityPlan(2 * SEC, finality, calibration=180, length=120, stops=((s, s + r.int(35, 48), 0),), chain=_relabel(NODES["x"], change))
    why = "The nodes were independent in calibration. Before the stall the second one moves to the upstream of the first, so one lineage is left to report it"
    return Family(plan, why, accept=ABSTAIN)


def _upstreams_split_then_stall(r: Rng) -> Family:
    s = r.int(28, 38)
    change = s - r.int(9, 15)
    finality = batches(9 * MIN, 13 * MIN, 25 * MIN, 30 * MIN)
    plan = FinalityPlan(3 * SEC, finality, calibration=240, length=160, nodes=SHARED, stops=((s, s + r.int(70, 85), 0),), chain=_relabel(NODES["y"], change))
    return Family(plan, "The nodes shared an upstream in calibration. Before the stall the second one moves to its own, so two lineages report it")


def _gateway_stuck_then_contradicted(r: Rng) -> Family:
    s = r.int(20, 30)
    m = s + r.int(14, 20)
    e = m + r.int(26, 34)
    shut, absent = stuck("xw", s, e), _absent_until("z", m)

    def chain(h: Record, x: NodeContext) -> Filtered:
        return absent(h, x) if x.node == "z" else shut(h, x)

    nodes = {"x": "up.gateway", "w": "up.gateway", "z": "up.node-z"}
    plan = FinalityPlan(2 * SEC, FAST, length=110, nodes=nodes, shown=lambda i: s - 1 if during(i, s, e) else i, chain=chain)
    why = "Two nodes behind one gateway repeat an old final block and no other node speaks. Then an independent node appears and shows normal finality: the chain was well"
    tolerated = ((m, e, ("provider_incident", "shared_upstream_failure")),)
    return Family(plan, why, visible=((s, e),), labels=lambda runs: [(BOTH, runs[0][1], m, ABSTAIN)], tolerated=tolerated)


# B. Is there a report at all?
def _gap_then_short_stall(r: Rng) -> Family:
    g = r.int(18, 26)
    s = g + r.int(10, 16)
    plan = FinalityPlan(400, FAST, stops=((s, s + r.int(9, 12), 0),), chain=mute("xy", g, s))
    why = "No finality record for ten minutes or more while finality is well. The records come back in the minute in which finality really stops, on two lineages, for about ten minutes"
    return Family(plan, why, tolerated=((g, s, ABSTAIN),))


def _gap_inside_long_stall(r: Rng) -> Family:
    s = r.int(20, 30)
    g = s + r.int(22, 27)
    b = g + r.int(8, 13)
    finality = batches(2 * MIN, 6 * MIN, 1 * MIN, 3 * MIN)
    plan = FinalityPlan(6 * SEC, finality, calibration=180, length=130, stops=((s, b + r.int(16, 24), 0),), chain=mute("xy", g, b))
    why = "Two lineages report a stall, both send no finality record for some minutes, and then both show the same old block again"
    return Family(plan, why, labels=lambda runs: [(BOTH, runs[0][1], g, CHAIN), (BOTH, g, b, EITHER), (BOTH, b, runs[0][2], CHAIN)])


def _stall_heals_inside_gap(r: Rng) -> Family:
    s = r.int(20, 32)
    g = s + r.int(11, 15)
    e = g + r.int(3, 6)
    b = e + r.int(5, 8)
    plan = FinalityPlan(800, smooth(5 * SEC, 3 * SEC, 9 * SEC), stops=((s, e, 0),), chain=mute("xy", g, b))
    why = "Two lineages report a stall, then both send no finality record. Finality resumes unseen, and the first record after the gap is normal"
    return Family(plan, why, labels=lambda runs: [(BOTH, runs[0][1], g, CHAIN), (BOTH, g, b, EITHER)])


def _halt_without_finality_records(r: Rng) -> Family:
    s = r.int(20, 35)
    e = s + r.int(12, 24)
    plan = FinalityPlan(5 * SEC, FAST, halt=(s, e), chain=mute("xy", s - 4, e + 4))
    why = "No finality record from any node, but both independent nodes and all feeds show that the head itself stands still for twelve minutes or more"
    tolerated = ((s - 4, s, ABSTAIN), (e, e + 4, ABSTAIN))
    return Family(plan, why, visible=((s, e),), labels=lambda runs: [(BOTH, runs[0][1], e, CHAIN)], tolerated=tolerated)


def _quiet_batches_with_holes(r: Rng) -> Family:
    plan = FinalityPlan(2 * SEC, batches(8 * MIN, 14 * MIN, 20 * MIN, 26 * MIN), calibration=260, length=160, chain=_holes(r, -260, 160))
    return Family(plan, "Finality moves in steps of 8 to 14 minutes, and its records have holes of 2 to 6 minutes on one or both nodes, all as in calibration")


def _quiet_stall_hidden_in_gap(r: Rng) -> Family:
    g = r.int(20, 32)
    s = g + r.int(3, 5)
    e = s + r.int(14, 20)
    b = e + r.int(3, 5)
    plan = FinalityPlan(2 * SEC, FAST, stops=((s, e, 0),), chain=mute("xy", g, b))
    why = "Finality stops and resumes while no node sends a finality record. The last record before the gap and the first one after it are normal"
    return Family(plan, why, visible=(), tolerated=((g, b, ABSTAIN),))


def _quiet_no_chain_records(r: Rng) -> Family:
    g = r.int(20, 32)
    b = g + r.int(35, 48)
    plan = FinalityPlan(12 * SEC, EPOCH, length=120, chain=lambda h, x: None if during(x.tick, g, b) else h)
    why = "No head and no finality record from any node for more than half an hour. The four feeds go on to read new blocks"
    return Family(plan, why, tolerated=((g, b, ABSTAIN),))


def _quiet_one_lineage_silent(r: Rng) -> Family:
    plan = FinalityPlan(3 * SEC, Epochs(5 * MIN), calibration=150, length=130, chain=mute("y", r.int(15, 30), math.inf))
    return Family(plan, "One lineage sends no more finality records until the end of the tape. The other shows every step of finality on time")


def _quiet_upstream_label_changes(r: Rng) -> Family:
    change = r.int(20, 32)
    finality = batches(12 * MIN, 16 * MIN, 45 * MIN, 50 * MIN)
    plan = FinalityPlan(2 * SEC, finality, calibration=260, length=150, chain=_relabel(NODES["x"], change, change + r.int(35, 50)))
    return Family(plan, "The second node moves to the upstream of the first and back. Finality keeps its normal steps and its normal long lag")


def _quiet_stuck_node_then_other_silent(r: Rng) -> Family:
    s = r.int(20, 30)
    m = s + r.int(9, 14)
    e = m + r.int(18, 26)
    shut, silent = stuck("x", s, e), mute("y", m, e)
    plan = FinalityPlan(1500, FAST, length=110, chain=lambda h, x: shut(h, x) if x.node == "x" else silent(h, x))
    why = "One node repeats an old final block while the other shows normal finality. Then the healthy one falls silent. The node that is left was already shown to be wrong"
    return Family(plan, why, tolerated=((s, m, ("provider_incident",)), (m, e, ("provider_incident", *ABSTAIN))))


#: The order is part of the frozen set: it decides the day of each tape.
FAMILIES: Mapping[str, Callable[[Rng], Family]] = {
    f.__name__[1:]: f
    for f in (
        *(_one_gateway_long_epoch_stall, _other_lineage_silent, _second_lineage_joins_midway, _second_lineage_leaves_midway),
        *(_second_lineage_always_late, _upstreams_merge_then_stall, _upstreams_split_then_stall, _gateway_stuck_then_contradicted),
        *(_gap_then_short_stall, _gap_inside_long_stall, _stall_heals_inside_gap, _halt_without_finality_records),
        *(_quiet_batches_with_holes, _quiet_stall_hidden_in_gap, _quiet_no_chain_records, _quiet_one_lineage_silent),
        *(_quiet_upstream_label_changes, _quiet_stuck_node_then_other_silent),
    )
}
SEEDS = (91, 92, 93)
CASES = cases(FAMILIES, SEEDS)


def settled(labels: list[Label]) -> list[Label]:
    if any(start + 4 > end for _markets, start, end, _accept in labels):
        raise ValueError("a label without a settled tick")
    return labels


def _checked(family: Family) -> Family:
    """Refuses a label that has no tick left to count."""
    given = family.labels

    def labels(runs: list[Run]) -> list[Label]:
        return settled(given(runs) if given else [(BOTH, on, e, family.accept) for _s, on, e in runs])

    return Family(family.plan, family.why, family.accept, labels, family.visible, family.not_before, family.delay, family.tolerated)


def build(case: Case) -> Exam:
    slot = slot_of(CASES, case)
    return examine(NAME, DAY0, slot, case, _checked(FAMILIES[case.family](Rng(f"{NAME}:{case.family}:{case.seed}"))))


def set_digest() -> str:
    return digest([build(c).digest() for c in CASES])


def summarize(rows: list[Record]) -> Record:
    return _summarize(FAMILIES, rows, strict_quiet=True)
