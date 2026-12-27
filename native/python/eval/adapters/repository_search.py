"""Answers one job of the search bench (dsi_eval.benchmarks.search) with the native assistant and the Go index.

    python3 -m dsi_eval.benchmarks search [FILES ...] -- PYTHON adapters/repository_search.py DSI_ENGINEERING

PYTHON has the packages of the runtime, and DSI_ENGINEERING is the built Go program. The bench adds the job as the last argument.
This file is not a part of dsi_eval, which never imports it. It imports the runtime, because `dsi-intelligence ask` answers
one question for each process and prints neither its steps nor its memory. No model is called.
"""

import asyncio
import json
import os
import resource
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

NOW = "2026-06-01T00:00:00.000Z"
REVISION_TIME = "2026-01-01T00:00:00.000Z"


def build_index(program: str, job: dict) -> dict:
    argv = [program, "index", "build", "--repo", job["clone"], "--name", job["repo"], "--rev", job["revision"]]
    subprocess.run(argv, env={**os.environ, "DSI_HOME": job["home"]}, stdout=subprocess.DEVNULL, check=True)
    return {}


def peak_bytes() -> int:
    """Linux counts the memory of the starting process in ru_maxrss, so its own record of this process comes first."""
    status = Path("/proc/self/status")
    if status.exists():
        (line,) = (x for x in status.read_text("ascii", "replace").splitlines() if x.startswith("VmHWM:"))
        return int(line.split()[1]) * 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


async def answer(job: dict) -> dict:
    # The code of this checkout, also when another version is installed.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from dsi_intelligence.assistant.ask import ask, render
    from dsi_intelligence.assistant.sources import open_sources
    from dsi_intelligence.core.canonical import digest

    asked = {k: job[k] for k in ("repo", "revision")} | {"release": "none"}
    clock = datetime.fromisoformat(NOW).astimezone(UTC).timestamp() * 1000
    env = {**os.environ, "DSI_HOME": job["home"]}
    s = open_sources(clone=job["clone"], **asked, env=env, clock=lambda: clock, now=NOW, use_cache=job.get("use_cache", True))
    runtime = {"platform": sys.platform, "runtime": f"python {sys.version.split()[0]}", "isolation": "none", "network": "unverified"}
    ctx = {"started_at": NOW, "clock": lambda: NOW, "revision_time": REVISION_TIME, "environment": runtime}
    each_ms, receipts = [], []
    for question in job["questions"]:
        started = time.perf_counter()
        a = await ask({"question": question, **asked, "as_of": None}, source=s.source, facts=s.facts, infer=None, ctx=ctx)
        render(a)
        each_ms.append((time.perf_counter() - started) * 1000)
        receipts.append(a["receipt"]["id"])
    return {"each_ms": each_ms, "answers": digest(receipts), "timing": s.timing, **s.size(), "peak_bytes": peak_bytes()}


if __name__ == "__main__":
    _, engineering, text = sys.argv
    given = json.loads(text)
    print(json.dumps(build_index(engineering, given) if given.get("index") else asyncio.run(answer(given))))
