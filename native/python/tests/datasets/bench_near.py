"""Measure exact counts and resource refusals in isolated processes with a 384 MiB address-space cap."""

from __future__ import annotations

import json
import resource
import subprocess
import sys
import time
from dataclasses import asdict
from random import Random

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets.near import ScanStats, near_duplicates

MIB = 1024**2
CAP = 384 * MIB
SEED = 292


def fixture(size: int, density: int, pattern: str = "variants") -> dict[str, str]:
    rng = Random(SEED)
    common = "reserve ratios may fall when markets halt despite fixed liquidity guarantees".split()
    copies = tuple(" ".join([*common, topic] * 5) for topic in ("oracle", "pool", "collateral", "liquidation"))
    out = {}
    for n in range(size):
        role = n % 20
        word = f"example{chr(0x4e00+n)}"
        if rng.randrange(100) >= density:
            text = " ".join(f"{word}{chr(97+i)}" for i in range(15))
        elif pattern == "copies":
            text = copies[n % len(copies)]
        elif role == 0:
            text = " ".join(common[:7])
        elif role == 1:
            text = " ".join(common).upper()
        elif role == 2:
            text = "reservas límite después del precio calculado según el informe oficial"
        else:
            text = f"{' '.join(common)} {word} 123"
        out[f"synthetic.{n:05}"] = text
    return out


def worker(size: int, density: int, pattern: str) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (CAP, CAP))
    texts = fixture(size, density, pattern)
    stats = ScanStats()
    before = time.perf_counter()
    try:
        found = near_duplicates(texts, stats=stats)
        state, emitted = "complete", len(found)
    except DsiError as error:
        state, emitted = error.detail, 0
    print(json.dumps({
        "rows": size, "template_percent": density, "pattern": pattern, "seed": SEED, "cap_mib": CAP // MIB, "state": state,
        "seconds": round(time.perf_counter() - before, 4), "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
        "emitted": emitted, **asdict(stats),
    }))


if __name__ == "__main__":
    if len(sys.argv) == 4:
        worker(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3])
    else:
        for size in (1_000, 5_000, 10_000):
            for density, pattern in ((0, "variants"), (5, "variants"), (90, "variants"), (90, "copies")):
                process = [sys.executable, "-m", "tests.datasets.bench_near", str(size), str(density), pattern]
                print(subprocess.check_output(process, text=True).strip(), flush=True)
