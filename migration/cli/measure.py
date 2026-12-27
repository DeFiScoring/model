"""Measures the native dsi next to the frozen JavaScript version: latency, throughput and peak memory at one and two callers.

    python3 migration/cli/measure.py --legacy CHECKOUT --dsi PROGRAM --website CLONE [--runs N]

One result belongs to one computer. It is no limit for a test.
"""

import argparse
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "oracle"))
from legacy import Oracle, environment  # noqa: E402


def once(argv: list[str], cwd: Path) -> tuple[float, int]:
    """Milliseconds and peak memory in KiB of one process. Its own children, here Git, are not in the memory."""
    start = time.perf_counter()
    null = os.open(os.devnull, os.O_RDWR)
    try:
        actions = [(os.POSIX_SPAWN_DUP2, null, fd) for fd in (0, 1, 2)]
        pid = os.posix_spawnp("env", ["env", "-C", str(cwd), *argv], environment(), file_actions=actions)
    finally:
        os.close(null)
    _, status, usage = os.wait4(pid, 0)
    if status:
        raise SystemExit(f"{argv[-1]} ended with {os.waitstatus_to_exitcode(status)}")
    return (time.perf_counter() - start) * 1000, usage.ru_maxrss


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--legacy", type=Path, required=True)
    p.add_argument("--dsi", type=Path, required=True)
    p.add_argument("--website", type=Path, required=True)
    p.add_argument("--runs", type=int, default=20)
    a = p.parse_args()
    legacy = Oracle(a.legacy.resolve()).checkout
    programs = {"JavaScript": ["node", str(legacy / "src/cli/dsi.mjs")], "native": [str(a.dsi.resolve())]}
    commands = {"help": ["help"], "ownership": ["ownership"], "compat verify": ["compat", "verify", "--website", str(a.website.resolve())]}
    print("| Command | Version | Callers | p50 ms | p95 ms | Runs per second | Peak MiB |\n|---|---|---|---|---|---|---|")
    for name, argv in commands.items():
        for version, program in programs.items():
            once([*program, *argv], legacy)
            for callers in (1, 2):
                start = time.perf_counter()
                with ThreadPoolExecutor(callers) as pool:
                    results = list(pool.map(lambda _, x=[*program, *argv]: once(x, legacy), range(a.runs * callers)))
                seconds = time.perf_counter() - start
                times = [t for t, _ in results]
                p95 = statistics.quantiles(times, n=20)[-1]
                memory = max(m for _, m in results) / 1024
                print(f"| {name} | {version} | {callers} | {statistics.median(times):.1f} | {p95:.1f} | {len(results) / seconds:.1f} | {memory:.1f} |", flush=True)


if __name__ == "__main__":
    main()
