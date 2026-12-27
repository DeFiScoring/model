"""Tapes of the sixth and seventh set. They differ in how a chain makes blocks final, and in when that stops."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ...core.canonical import sha256
from ...core.prng import Rng
from ...core.times import contract_ms
from ..figures import to_fixed
from .tape import FEEDS, MARKETS, NODES, TICK, Filtered, Record, chain_record, iso, kept, observation, scenario, wander

SEC = 1000
MIN = 60_000


@dataclass
class Mark:
    """At time `at`, every block up to time `to` becomes final. Times are ms from the start of the test window."""

    at: int
    to: float


@dataclass(frozen=True)
class Steps:
    """Finality at regular or irregular times. `to` draws before `after` does."""

    reach: int
    after: Callable[[int, Rng], int]
    to: Callable[[int, Rng], int]

    def marks(self, rng: Rng, start: int, until: int) -> list[Mark]:
        out: list[Mark] = []
        at = start - self.reach
        while at < until:
            _push(out, at, self.to(at, rng))
            at = self.after(at, rng)
        return out


@dataclass(frozen=True)
class Epochs:
    """Soon after an epoch begins, everything before the previous epoch becomes final. `skip(k)`: this round is missed."""

    length: int
    skip: Callable[[int], bool] = lambda _k: False

    def marks(self, rng: Rng, start: int, until: int) -> list[Mark]:
        out: list[Mark] = []
        phase = rng.int(0, self.length - 1)
        k = (start - 6 * self.length) // self.length
        while k * self.length + phase < until:
            wait = rng.int(2 * SEC, 20 * SEC)
            if not self.skip(k):
                _push(out, k * self.length + phase + wait, (k - 2) * self.length + phase)
            k += 1
        return out


def _push(out: list[Mark], at: int, to: float) -> None:
    out.append(Mark(at, max(out[-1].to, to) if out else to))


def smooth(period: int, low: int, high: int, lag_at: Callable[[int], tuple[int, int]] | None = None) -> Steps:
    """Small steps: the newest final block trails by low to high. `lag_at` can change that range."""

    def to(at: int, rng: Rng) -> int:
        lag = lag_at(at) if lag_at else (low, high)
        return at - rng.int(*lag)

    return Steps(4 * high + 4 * period, lambda at, _rng: at + period, to)


def batches(gap_low: int, gap_high: int, low: int, high: int) -> Steps:
    """Large steps at irregular times."""
    return Steps(4 * gap_high + 2 * high, lambda at, rng: at + rng.int(gap_low, gap_high), lambda at, rng: at - rng.int(low, high))


@dataclass(frozen=True)
class NodeContext:
    tick: int
    node: str
    event: str
    rng: Rng
    final_block: Callable[[int], Record]


ChainFilter = Callable[[Record, NodeContext], Filtered]


@dataclass(frozen=True)
class FinalityPlan:
    """Finality runs at `speed` (0 is stopped) during each stop [start, end, speed]. During `halt` there is no block at all.

    `shown(i)` is the tick whose final block the reporting nodes show at tick i. It only decides where a label starts.
    """

    block_time: int
    finality: Steps | Epochs
    calibration: int = 120
    length: int = 100
    stops: tuple[tuple[int, int, float], ...] = ()
    halt: tuple[int, int] | None = None
    nodes: Mapping[str, str] = field(default_factory=lambda: NODES)
    chain: ChainFilter = lambda h, _context: h
    shown: Callable[[int], int] = lambda tick: tick
    move: Callable[[str, int], float] = lambda _market, _tick: 0


@dataclass(frozen=True)
class View:
    """What an ideal observer sees at a tick: ticks since the final block moved, and how far it trails the head."""

    tick: int
    age: int
    lag: int


class _Chain:
    """Blocks near every `block_time`, with jitter, on a clock that stands still during a halt."""

    def __init__(self, set_name: str, name: str, seed: int, start: int, plan: FinalityPlan, height: int) -> None:
        self._where, self._jitter_seed = f"{set_name}:{name}:{seed}", f"{name}:{seed}"
        self._start, self._period, self._height = start, plan.block_time, height
        self._halt = None if plan.halt is None else (plan.halt[0] * TICK - 1, plan.halt[1] * TICK - 1)
        self._blocks: dict[int, Record] = {}
        self._offsets: dict[int, int] = {}
        self._marks = self._finality(plan)

    def _offset(self, n: int) -> int:
        """Time of block n on the chain's own clock."""
        if n not in self._offsets:
            jitter = int(sha256(f"{self._jitter_seed}:t{n}")[:6], 16) / 0x1000000 * 0.4 * self._period
            self._offsets[n] = math.floor(n * self._period + jitter)
        return self._offsets[n]

    def made(self, n: int) -> int:
        at = self._offset(n)
        if self._halt and at >= self._halt[0]:
            at += self._halt[1] - self._halt[0]
        return at if self._period < SEC else at // SEC * SEC

    def newest(self, at: float) -> int:
        if self._halt and at >= self._halt[0]:
            at = self._halt[0] - 1 if at < self._halt[1] else at - (self._halt[1] - self._halt[0])
        n = math.floor(at / self._period)
        return n - 1 if self._offset(n) > at else n

    def block(self, n: int) -> Record:
        if n not in self._blocks:
            self._blocks[n] = {"number": self._height + n, "hash": f"0x{sha256(f'{self._where}:{n}')[:40]}", "time": iso(self._start + self.made(n))}
        return self._blocks[n]

    def _finality(self, plan: FinalityPlan) -> list[Mark]:
        """The normal steps, then the stops."""
        normal = plan.finality.marks(Rng(f"{self._where}:finality"), -plan.calibration * TICK, plan.length * TICK)
        marks: list[Mark] = []
        held: float | None = None
        for mark in normal:
            stop = next((s for s in plan.stops if s[0] * TICK - 1 <= mark.at < s[1] * TICK - 1), None)
            if stop is None:
                held = None
                marks.append(Mark(mark.at, mark.to))
                continue
            if held is None:
                held = marks[-1].to
            if stop[2]:
                first = next(m for m in normal if m.at >= stop[0] * TICK - 1)
                usual = stop[0] * TICK - (first.at - first.to)
                marks.append(Mark(mark.at, held + (mark.to - usual) * stop[2]))
        for before, after in zip(marks, marks[1:], strict=False):
            after.to = max(after.to, before.to)
        return marks

    def final_at(self, at: int) -> int:
        """The newest final block at this time."""
        low, high = 0, len(self._marks) - 1
        while low < high:
            middle = (low + high + 1) // 2
            if self._marks[middle].at <= at:
                low = middle
            else:
                high = middle - 1
        return min(self.newest(self._marks[low].to), self.newest(at))


def tape(set_name: str, name: str, seed: int, start: int, plan: FinalityPlan) -> tuple[Record, list[View]]:
    """One tape, read once per minute, and what an ideal observer sees in it."""
    rng = Rng(f"{set_name}:{name}:{seed}:values")
    chain = _Chain(set_name, name, seed, start, plan, 5_000_000 + rng.int(0, 900_000))
    first, count = -plan.calibration, plan.calibration + plan.length
    walk = {m: wander(rng.unit, (900, 2600)[n], count, 150) for n, m in enumerate(MARKETS)}
    records: list[Record] = []
    read: dict[tuple[str, str], tuple[int, str]] = {}
    seen: int | None = None
    tick_of = first

    def final_block(tick: int) -> Record:
        return chain.block(chain.final_at(tick * TICK))

    def chain_part(tick: int) -> None:
        for node, upstream in plan.nodes.items():
            now = tick * TICK + rng.int(0, 800)
            for event in ("head", "finalized"):
                block = chain.block(chain.newest(now) if event == "head" else chain.final_at(now))
                collected = start + tick * TICK + rng.int(900, 3000)
                record = chain_record(node=node, upstream=upstream, event=event, serial=tick - first, block=block, collected=collected)
                records.extend(kept(plan.chain(record, NodeContext(tick, node, event, rng, final_block))))

    def feed_part(tick: int, newest: int) -> None:
        for market in MARKETS:
            for provider, upstream in FEEDS.items():
                collected = start + tick * TICK + rng.int(3500, 9000)
                level = walk[market][tick_of - first] * (1 + plan.move(market, tick_of) / 1e6) * (1 + (rng.unit() - 0.5) * 2 * 250 / 1e6)
                known = collected + rng.int(300, 1500)
                last = read.get((market, provider))
                value = last[1] if last and last[0] == newest else to_fixed(level, 8)
                read[(market, provider)] = (newest, value)
                records.append(
                    observation(
                        market=market,
                        provider=provider,
                        upstream=upstream,
                        serial=tick - first,
                        block=chain.block(newest),
                        collected=collected,
                        known=known,
                        value=value,
                        decimals=8,
                    )
                )

    for tick in range(first, plan.length):
        chain_part(tick)
        newest = chain.newest(tick * TICK)
        if newest != seen:  # feeds that read the same block again give the same value
            seen, tick_of = newest, tick
        feed_part(tick, newest)
    records.sort(key=lambda r: (contract_ms(r["first_known_at"]), r["id"]))
    return scenario(start=start, calibration=plan.calibration, length=plan.length, records=records), _views(chain, plan)


def _views(chain: _Chain, plan: FinalityPlan) -> list[View]:
    out: list[View] = []
    since, last = -plan.calibration, None
    for tick in range(-plan.calibration, plan.length):
        final = chain.final_at(plan.shown(tick) * TICK)
        if final != last:
            last, since = final, tick
        out.append(View(tick, tick - since, chain.made(chain.newest(tick * TICK)) - chain.made(final)))
    return out


def clear_runs(views: list[View], stops: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """(start, clear from, end) of every stop.

    Only calibration defines normal. A stop is clear after no progress for more than twice the longest normal wait (and at
    least two ticks), or at a distance to the head of twice the largest normal one and three minutes more. From the stop
    until that moment both "none" and an early warning are defensible, so those ticks are not scored.
    """
    usual = [v for v in views if v.tick < 0]
    age, lag = max(v.age for v in usual), max(v.lag for v in usual)

    def clear(v: View) -> bool:
        return v.age >= max(2, 2 * age + 1) or v.lag >= max(2 * lag, lag + 3 * MIN)

    runs = []
    for start, end in stops:
        on = next((v for v in views if start <= v.tick < end and clear(v)), None)
        if on is None:
            raise ValueError("a stop that never becomes clear")
        # It ends with the first new step, which can come some minutes after the end.
        runs.append((start, on.tick, next((v.tick for v in views if v.tick >= end and not clear(v)), end)))
    return runs
