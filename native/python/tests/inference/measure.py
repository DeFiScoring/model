"""Time, requests per second and peak memory of the model gateway at a fixed and at doubled load, with a failure and a cancellation in between.

    python tests/inference/measure.py

No model runs. The answers come from a script in the process or from a stand-in for a local server. So the figures say what the
gateway costs, and nothing about a model. They prove no limit.
"""

from __future__ import annotations

import asyncio
import json
import platform
import resource
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).parents[2]), str(Path(__file__).parents[1])]

from inference.inference_support import ask, clean, fake_server, meter_with, rig, say, scripted, sse, task

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import pretty
from dsi_intelligence.inference.providers.loopback import create_loopback_provider

Row = dict[str, Any]
AT_ONCE = 4
ROOMY = {"max_tokens": 10**9, "max_wall_ms": 10**12, "max_steps": 10**6}


def kind_of(i: int) -> str:
    """Of ten requests, one fails in the backend and one is cancelled while it runs."""
    return {3: "fails", 7: "cancelled"}.get(i % 10, "answers")


@asynccontextmanager
async def backend(where: str, base: Path) -> AsyncIterator[Any]:
    """A request says in its text what has to happen to it."""
    if where == "script":
        async def respond(call: dict[str, Any]) -> str:
            text = call["messages"][0]["content"]
            if text == "fails":
                raise RuntimeError("synthetic failure")
            if text == "cancelled":
                await asyncio.sleep(0.02)
            return "a synthetic answer"

        yield scripted(respond=respond)
        return

    async def handler(r: Any, res: Any) -> None:
        text = r.body["messages"][0]["content"]
        if text == "fails":
            res.status = 500
            res.end("synthetic failure")
        elif text == "answers":
            sse(res, say("a synthetic answer"))
        # A cancelled request gets no answer. The stand-in waits until the gateway hangs up.

    async with fake_server(base, handler) as s:
        yield create_loopback_provider(id="local", dialect="llama.cpp", endpoint=s.endpoint, model={"id": "tiny", "context_tokens": 4096, "max_output_tokens": 1024})


async def load(where: str, requests: int, base: Path) -> Row:
    async with backend(where, base) as provider:
        meter = meter_with(run_budget=ROOMY)
        f = rig(provider=provider, meter=meter, gateway={"limits": {"max_concurrent": AT_ONCE, "max_queued": AT_ONCE}})
        took: dict[str, list[float]] = {"answers": [], "fails": [], "cancelled": []}
        first: list[float] = []
        codes: Counter[str] = Counter()
        numbers = iter(range(requests))

        async def client() -> None:
            for i in numbers:
                kind, stop = kind_of(i), CancelToken()
                if kind == "cancelled":
                    asyncio.get_running_loop().call_later(0.005, stop.cancel)
                started = time.perf_counter()
                preview: list[float] = []

                def on_text(_text: str) -> None:
                    if not preview:
                        preview.append((time.perf_counter() - started) * 1000)

                r = await f.gateway.submit(task(task_id=f"task.n{i}"), ask(kind), signal=stop, on_text=on_text)
                took[kind].append((time.perf_counter() - started) * 1000)
                codes["ok" if r["ok"] else r["error"]["code"]] += 1
                if r["ok"]:
                    first.extend(preview)

        started = time.perf_counter()
        await asyncio.gather(*(client() for _ in range(AT_ONCE)))
        seconds = time.perf_counter() - started
        await f.gateway.idle()
        clean(meter)

    def at(q: float, ms: list[float]) -> float:
        ms = sorted(ms)
        return round(ms[min(len(ms) - 1, int(q * len(ms)))], 1)

    return {
        "backend": where, "requests": requests, "at_once": AT_ONCE, "results": dict(sorted(codes.items())), "per_second": round(requests / seconds),
        "first_text_ms": {"samples": len(first), "p50": at(0.5, first), "p95": at(0.95, first)} if first else None,
        **{f"{k}_ms": {"p50": at(0.5, v), "p95": at(0.95, v)} for k, v in took.items()},
    }


def measure(size: float = 1) -> Row:
    """Each row runs in a process of its own, so that its peak memory is its own."""
    rows = []
    for where in ("script", "server"):
        for k in (1, 2):
            given = [sys.executable, __file__, "--row", where, str(max(10, round(500 * size)) * k)]
            rows.append(json.loads(subprocess.run(given, capture_output=True, check=True).stdout))
    return {"schema": "dsi.inference-measure.v1", "python": platform.python_version(), "cpu": platform.machine(), "model": None, "rows": rows}


if __name__ == "__main__":
    if sys.argv[1:2] == ["--row"]:
        with tempfile.TemporaryDirectory() as d:
            row = asyncio.run(load(sys.argv[2], int(sys.argv[3]), Path(d)))
        print(json.dumps({**row, "peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)}))
    else:
        sys.stdout.write(pretty(measure()))
