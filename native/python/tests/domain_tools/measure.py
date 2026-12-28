"""What a Python specialist waits for, with the real programs. Synthetic input only.

    DSI_AUTHORITY_BIN=FILE DSI_DOMAIN_TOOLS_BIN=FILE PYTHONPATH=.:tests uv run python tests/domain_tools/measure.py

Each message starts one process, asks the authority, calculates and writes the audit to disk.
"""

from __future__ import annotations

import statistics
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from domain_tools.world import World, question

SWAP = {"amount_in": "1000000000000000000", "reserve_in": "811131000000000213000", "reserve_out": "526459000000000000"}


def timed(work: Callable[[], object]) -> float:
    t = time.perf_counter()
    work()
    return (time.perf_counter() - t) * 1000


def row(name: str, ms: list[float], calls: int, wall_ms: float) -> None:
    ms = sorted(ms)
    print(f"{name} | {len(ms)} | {statistics.median(ms):.1f} | {ms[len(ms) * 95 // 100]:.1f} | {calls / wall_ms * 1000:.0f}")


def main() -> None:
    print("message | messages | median ms | p95 ms | calculations/s")
    with tempfile.TemporaryDirectory() as d:
        tools, q = World(Path(d)).connect(), question("liquidity.constant_product", SWAP)
        ms = [timed(tools.methods) for _ in range(100)]
        row("start and catalogue, no authority decision", ms, 0, sum(ms))
        for n in (1, 2, 32, 64):
            ms = [timed(lambda n=n: tools.calculate_all([q] * n, classification="public")) for _ in range(50)]
            row(f"{n} calculations", ms, n * 50, sum(ms))
        for clients in (2, 4):
            with ThreadPoolExecutor(clients) as pool:
                t = time.perf_counter()
                ms = list(pool.map(lambda _: timed(lambda: tools.calculate(q, classification="public")), range(100)))
                row(f"1 calculation, {clients} clients at once", ms, 100, (time.perf_counter() - t) * 1000)


if __name__ == "__main__":
    main()
