"""Tapes of the fifth set: one chain that two nodes report, and a few price feeds that read it."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ...core.canonical import sha256
from ...core.prng import Rng
from ...core.times import contract_ms
from ..figures import to_fixed
from .tape import FEEDS, MARKETS, TICK, Filtered, Record, chain_record, iso, kept, observation, scenario, wander

CALIBRATION = 120
LENGTH = 100
FINAL_AFTER = 12


@dataclass(frozen=True)
class ReadingContext:
    tick: int
    market: str
    provider: str
    rng: Rng
    past: Callable[[int], Record]  # what this provider read at an earlier tick
    other: Callable[[str], str]  # the level of another market at the same block


@dataclass(frozen=True)
class ChainContext:
    tick: int
    node: str
    event: str
    block_of: Callable[[int, int], Record]


@dataclass(frozen=True)
class FeedPlan:
    """`move` is in ppm for all sources, `noise` and `step` are in ppm, `salt(k, i)` names the branch of block k as seen at tick i."""

    providers: Mapping[str, str | None] = field(default_factory=lambda: FEEDS)
    markets: tuple[str, ...] = MARKETS
    move: Callable[[str, int], float] = lambda _market, _tick: 0
    noise: float = 250
    step: float = 150
    depth: int = 0
    block: Callable[[int], int] = lambda tick: tick
    salt: Callable[[int, int], str] = lambda _block, _tick: "main"
    reading: Callable[[Record, ReadingContext], Filtered] = lambda o, _context: o
    chain: Callable[[Record, ChainContext], Filtered] = lambda h, _context: h
    base: tuple[float, ...] = (900, 2600)
    decimals: int = 8


def down(o: Record) -> Record:
    return {**o, "status": "unavailable", "value": None, "missing_reason": "endpoint_down"}


def times(o: Record, factor: float) -> Record:
    return {**o, "value": to_fixed(float(o["value"]) * factor, o["decimals"])}


def off(o: Record, ppm: float) -> Record:
    return times(o, 1 + ppm / 1e6)


def _millis(text: str) -> int:
    ms = contract_ms(text)
    if ms is None:
        raise TypeError("time of a record")
    return ms


def delayed(o: Record, ms: int) -> Record:
    """The same reading, known this long after it was collected."""
    return {**o, "first_known_at": iso(_millis(o["collected_at"]) + ms)}


def restated(o: Record, ppm: float, wait: int) -> Record:
    """A correction of this reading, some ticks later."""
    at = _millis(o["collected_at"]) + wait * TICK
    changed = {"id": f"{o['id']}.r1", "revision": 1, "correction_of": o["id"], "correction_reason": "source_restatement"}
    return {**off(o, ppm), **changed, "collected_at": iso(at), "first_known_at": iso(at + 900)}


def tape(name: str, seed: int, start: int, plan: FeedPlan) -> Record:
    rng = Rng(f"{name}:{seed}:values")
    height = 5_000_000 + rng.int(0, 900_000)
    records: list[Record] = []
    done: dict[tuple[str, str, int], str] = {}

    def block_of(k: int, tick: int) -> Record:
        number = height + k + CALIBRATION
        return {"number": number, "hash": f"0x{sha256(f'{name}:{seed}:{plan.salt(k, tick)}:{k}')[:40]}", "time": iso(start + k * TICK)}

    walk = {m: wander(rng.unit, plan.base[n % len(plan.base)], CALIBRATION + LENGTH, plan.step) for n, m in enumerate(plan.markets)}

    def level(market: str, k: int) -> float:
        return walk[market][k + CALIBRATION] * (1 + plan.move(market, k) / 1e6)

    def chain_part(tick: int, head: int) -> None:
        for node in ("x", "y"):
            for event in ("head", "finalized"):
                block = block_of(head if event == "head" else max(-CALIBRATION, head - FINAL_AFTER), tick)
                collected = start + tick * TICK + rng.int(900, 3000)
                record = chain_record(node=node, upstream=f"up.node-{node}", event=event, serial=tick + CALIBRATION, block=block, collected=collected)
                records.extend(kept(plan.chain(record, ChainContext(tick, node, event, block_of))))

    def feed_part(tick: int, head: int) -> None:
        k = max(-CALIBRATION, head - plan.depth)
        for market in plan.markets:
            for provider, upstream in plan.providers.items():
                collected = start + tick * TICK + rng.int(3500, 9000)
                value = to_fixed(level(market, k) * (1 + (rng.unit() - 0.5) * 2 * plan.noise / 1e6), plan.decimals)
                known = collected + rng.int(300, 1500)
                record = observation(
                    market=market,
                    provider=provider,
                    upstream=upstream,
                    serial=tick + CALIBRATION,
                    block=block_of(k, tick),
                    collected=collected,
                    known=known,
                    value=value,
                    decimals=plan.decimals,
                )
                own = {**record, "value": done.setdefault((market, provider, k), value)}  # the same block read twice gives the same content

                def past(n: int, record: Record = record, market: str = market, provider: str = provider) -> Record:
                    block = block_of(n, n)
                    return {**record, "value": done[(market, provider, n)], "block": block, "effective_at": block["time"]}

                def other(name: str) -> str:
                    return to_fixed(level(name, k), plan.decimals)

                records.extend(kept(plan.reading(own, ReadingContext(tick, market, provider, rng, past, other))))

    for tick in range(-CALIBRATION, LENGTH):
        head = plan.block(tick)
        chain_part(tick, head)
        feed_part(tick, head)
    # The frozen order: a time of a whole second has no fraction, so it comes after the fractions of the same second.
    records.sort(key=lambda r: (r["first_known_at"].ljust(24, "0"), r["id"]))
    return scenario(start=start, calibration=CALIBRATION, length=LENGTH, records=records)
