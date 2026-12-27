"""Times native commands on a synthetic repository of one size and of twice that size, and says how much the median grew.

    python3 migration/cli/growth.py --dsi PROGRAM [--files N] [--runs N]

About 2 means that the time grows with the size, and about 4 that it grows with its square. Every run checks the result of the command,
so a fast wrong answer is an error. One result belongs to one computer. It is no limit for a test.
"""

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "stack"), str(HERE.parent / "contracts/clients/python")]

from combine import git  # noqa: E402
from scenarios import Wrong, commit, dsi, expect  # noqa: E402

__all__ = ["Wrong", "measure", "summary"]
Sample = Callable[[int], Mapping[str, float]]


def summary(values: list[float]) -> dict[str, float]:
    return {"median": round(statistics.median(values), 2), "min": round(min(values), 2), "max": round(max(values), 2)}


def measure(sample: Sample, size: int, runs: int) -> dict[str, Any]:
    """The two sizes take turns, so that a busy moment does not hit only one of them. The first run fills caches and is not counted."""
    if size < 1 or runs < 1:
        raise ValueError("size and runs are positive")
    sizes = (size, size * 2)
    seen: dict[int, list[Mapping[str, float]]] = {n: [] for n in sizes}
    sample(size)
    for _ in range(runs):
        for n in sizes:
            seen[n].append(sample(n))
    out = {}
    for metric in sorted(seen[size][0]):
        small, large = (summary([s[metric] for s in seen[n]]) for n in sizes)
        out[metric] = {str(size): small, str(size * 2): large, "growth": round(large["median"] / small["median"], 2)}
    return {"sizes": list(sizes), "runs": runs, "platform": f"{platform.system()}-{platform.machine()}-{os.cpu_count()}", "milliseconds": out}


def module(i: int, more: str = "") -> str:
    if i == 0:
        return "export const f0 = (x) => x;\n"
    body = f"  const b = a.map((x) => x + {i});\n  return f{i - 1}(b);\n"
    return f'import {{ f{i - 1} }} from "./m{i - 1}.js";\nexport function f{i}(a) {{\n{body}}}\n{more}'


def commands(program: Path, files: int) -> dict[str, float]:
    """A full index, an update after one changed file, and the comparison of a website lock with a changed website."""
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        repo, checkout = work / "repo", work / "checkout"
        names = [f"src/m{i}.js" for i in range(files)]
        first = commit(repo, {n: module(i) for i, n in enumerate(names)})
        blobs = {n: git(repo, "rev-parse", f"{first}:{n}") for n in names}
        second = commit(repo, {names[-1]: module(files - 1, "export const added = 1;\n")})
        capabilities = [{"id": "INT-001", "artifacts": names, "consumers": [9]}]
        lock = {"schema": "dsi.compat-lock.v1", "product": {"commit": first}, "capabilities": capabilities, "related": []}
        lock["artifacts"] = {n: {"presence": "present", "blob": b} for n, b in blobs.items()}
        commit(checkout, {"contracts/ownership.v1.json": "{}", "compat/website.lock.json": json.dumps(lock)})

        def timed(cwd: Path, wanted: int, *args: str) -> tuple[float, Any]:
            start = time.perf_counter()
            code, text = dsi(program, cwd, *args)
            spent = (time.perf_counter() - start) * 1000
            expect(code, wanted)
            return spent, json.loads(text)

        place = ("--repo", str(repo), "--name", "example/growth", "--rev")
        full, built = timed(work, 0, "index", "build", *place, first)
        expect((built["files"], built["parsed"]), (files, files))
        update, changed = timed(work, 0, "index", "update", *place, second, "--from", first)
        expect((changed["files"], changed["parsed"], changed["reused"]), (files, 1, files - 1))
        drift, found = timed(checkout, 4, "compat", "drift", "--website", str(repo), "--rev", second)
        expect([c["path"] for c in found["changes"]], [names[-1]])
        return {"index build": full, "index update": update, "compat drift": drift}


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--dsi", type=Path, required=True)
    p.add_argument("--files", type=int, default=200)
    p.add_argument("--runs", type=int, default=5)
    a = p.parse_args()
    print(json.dumps(measure(lambda n: commands(a.dsi.resolve(), n), a.files, a.runs), indent=2))


if __name__ == "__main__":
    main()
