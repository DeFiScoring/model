"""Synthetic gateway parts shared by the inference, routing and assistant tests."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import json
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from legacy import ROOT, legacy

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference.gateway import create_gateway
from dsi_intelligence.inference.ports import PORTS
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.telemetry.ledger import open_ledger
from dsi_intelligence.telemetry.meter import create_meter

ACTOR = {"id": "actor.analyst", "role": "repository-analyst", "kind": "model"}


def in_loop[**P](f: Callable[P, Awaitable[None]]) -> Callable[P, None]:
    """Runs an async test in its own event loop."""

    @functools.wraps(f)
    def run(*args: P.args, **kwargs: P.kwargs) -> None:
        asyncio.run(f(*args, **kwargs))

    return run


def task(**o: Any) -> dict[str, Any]:
    return {"task_id": "task.one", "attempt": 0, "kind": "triage", "risk": "low", "actor": ACTOR, "classification": "public", **o}


def ask(content: str = "hello", **o: Any) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": content}], "max_output_tokens": 50, "timeout_ms": 5000, **o}


def allow(p: dict[str, Any]) -> dict[str, Any]:
    """A policy tool that allows exactly the request it is given."""
    return {
        "schema": "dsi.decision.v1", "id": f"decision.{p['id']}", "kind": "permission", "subject": {"kind": "permission", "digest": digest(p)},
        "outcome": "allow", "reason": "synthetic_policy", "decided_by": {"id": "actor.policy", "role": "security-reviewer", "kind": "tool"},
        "policy_digest": "0" * 64, "evidence_ids": [], "decided_at": p["requested_at"], "expires_at": p["expires_at"],
    }


ALLOW_BROKER = SimpleNamespace(authorize=allow)


def broker(authorize: Callable[[dict[str, Any]], Any]) -> Any:
    return SimpleNamespace(authorize=authorize)


def entry(model_id: str, **o: Any) -> dict[str, Any]:
    good = {"qualified": True, "evidence_ref": "synthetic"}
    return {
        "model_id": model_id, "digest": "1" * 64, "licence_qualified": True, "revoked": False, "risk_ceiling": "medium", "max_context_tokens": 4096,
        "memory_mb": 1, "capabilities": {"triage": good, "code": good}, **o,
    }


BUDGETS = {
    "task_budget": {"max_tokens": 100_000, "max_wall_ms": 10_000_000, "max_steps": 100},
    "run_budget": {"max_tokens": 1_000_000, "max_wall_ms": 100_000_000, "max_steps": 1000},
}


def meter_with(**o: Any) -> Any:
    pool = {"memory_bytes": 10**9, "machine": "machine.a"}
    return create_meter(**{"ledger": o.pop("ledger", None) or open_ledger(), "pools": {"inference": pool, "simulation": dict(pool)}, **BUDGETS, **o})


def scripted(**o: Any) -> Any:
    return create_scripted_provider(model={"id": "tiny", "context_tokens": 4096, "max_output_tokens": 1024}, **o)


def rig(*, ledger: Any = None, meter: Any = None, provider: Any = None, gateway: dict[str, Any] | None = None, **script: Any) -> Any:
    """script: respond and latency_ms of the scripted provider."""
    ledger = ledger or open_ledger()
    meter = meter or meter_with(ledger=ledger)
    provider = provider or scripted(**script)
    model = {"model_id": "tiny", "provider": provider.id, "digest": "1" * 64, "synthetic": True, "shared_bytes": 1000, "own_bytes_per_token": 10}
    made = create_gateway(**{
        "upstream": PORTS, "providers": [provider], "models": [model], "registry": [entry("tiny")], "hardware": {"memory_mb_available": 100},
        "limits": {"max_concurrent": 1, "max_queued": 4}, "broker": ALLOW_BROKER, "meter": meter, "authorize_model": lambda *_: True, **(gateway or {}),
    })
    return SimpleNamespace(gateway=made, provider=provider, meter=meter, ledger=ledger)


class Reply:
    """What a handler of fake_server answers with."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer, self._begun = writer, False
        self.status, self.headers = 200, {}
        self.closed = asyncio.Event()
        self.ended = False

    def _head(self, framing: str) -> None:
        self._begun = True
        fields = "".join(f"{k}: {v}\r\n" for k, v in self.headers.items())
        self._writer.write(f"HTTP/1.1 {self.status} X\r\n{fields}{framing}\r\n\r\n".encode())

    def write(self, data: bytes | str) -> None:
        if not self._begun:
            self._head("Transfer-Encoding: chunked")
        data = data.encode() if isinstance(data, str) else data
        self._writer.write(b"%x\r\n%s\r\n" % (len(data), data))

    def end(self, data: bytes | str = b"") -> None:
        data = data.encode() if isinstance(data, str) else data
        self.ended = True
        if self._begun:
            self._writer.write(b"0\r\n\r\n")
        else:
            self._head(f"Content-Length: {len(data)}")
            self._writer.write(data)

    def raw(self, data: bytes) -> None:
        """Sends exactly these bytes, valid HTTP or not."""
        self._begun = True
        self._writer.write(data)

    def destroy(self) -> None:
        self._writer.transport.abort()


Handler = Callable[[Any, Reply], Any]


@contextlib.asynccontextmanager
async def fake_server(tmp_path: Path, handler: Handler, *, health: Handler = lambda _r, res: res.end(), tcp: bool = False) -> AsyncIterator[Any]:
    """A stand-in for a local model server. It listens on a Unix socket, so no TCP port is opened unless a test asks for one."""
    seen: list[Any] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writers.append(writer)
        res = Reply(writer)
        try:
            lines = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
            method, url, _ = lines[0].split(" ")
            fields = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:] if x)}
            body = await reader.readexactly(int(fields.get("content-length", 0)))
            r = SimpleNamespace(method=method, url=url, headers=fields, body=json.loads(body) if body else None, closed=False)
            seen.append(r)
            work = (health if url == "/health" else handler)(r, res)
            if inspect.isawaitable(work):
                await work
            while not res.ended and await reader.read(1024):
                pass
            r.closed = True
            res.closed.set()
        except (ConnectionError, asyncio.IncompleteReadError):
            res.closed.set()
        finally:
            writer.close()

    writers: list[asyncio.StreamWriter] = []
    if tcp:
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        endpoint = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    else:
        file = tmp_path / f"m{len(list(tmp_path.glob('m*.sock')))}.sock"
        server = await asyncio.start_unix_server(serve, file)
        endpoint = f"unix:{file}"
    try:
        yield SimpleNamespace(endpoint=endpoint, seen=seen)
    finally:
        server.close()
        # Server.close_clients() is new in Python 3.13.
        for w in writers:
            w.close()


def event(c: Any) -> str:
    return f"data: {c if isinstance(c, str) else json.dumps(c)}\n\n"


def sse(res: Reply, chunks: list[Any]) -> None:
    res.headers["Content-Type"] = "text/event-stream"
    for c in chunks:
        res.write(event(c))
    res.end()


USAGE = {"prompt_tokens": 5, "completion_tokens": 3}


def say(text: str, *, finish: str = "stop", model: str = "tiny", usage: dict[str, Any] | None = USAGE) -> list[Any]:
    def chunk(**choice: Any) -> dict[str, Any]:
        return {"model": model, "choices": [{"delta": {}, **choice}]}

    counted = [{"model": model, "choices": [], "usage": usage}] if usage else []
    return [chunk(delta={"role": "assistant"}), chunk(delta={"content": text}), chunk(finish_reason=finish), *counted, "[DONE]"]


async def code_of(work: Awaitable[Any]) -> str:
    try:
        await work
    except Exception as e:
        return e.code
    return "ok"


async def within(work: Awaitable[Any], ms: float = 2000) -> Any:
    try:
        return await asyncio.wait_for(work, ms / 1000)
    except TimeoutError:
        return {"error": {"code": "STILL_PENDING"}}


async def until(check: Callable[[], bool], ms: float = 5000) -> None:
    async with asyncio.timeout(ms / 1000):
        while not check():
            await asyncio.sleep(0.003)


def clean(meter: Any) -> None:
    s = meter.snapshot()
    assert (s["open"], s["pools"]["inference"]["used_bytes"]) == (0, 0)


def node_argv(script: str) -> list[str]:
    """The command for a script that gets `root`, the legacy checkout, and `data`, the JSON on its input."""
    head = 'import { readFileSync } from "node:fs"; const { root, data } = JSON.parse(readFileSync(0, "utf8")); const load = (f) => import(`${root}/src/${f}.mjs`);'
    return ["node", "--no-warnings", "--input-type=module", "-e", f"{head}\n{script}"]


def node_input(data: Any) -> bytes:
    return json.dumps({"root": ROOT, "data": data}).encode()


def node(script: str, data: Any) -> Any:
    """Runs a script on the legacy modules. What it writes with `say` comes back."""
    script = f"const say = (x) => process.stdout.write(JSON.stringify(x));\n{script}"
    return json.loads(subprocess.run(node_argv(script), input=node_input(data), capture_output=True, check=True, timeout=120).stdout)


def outcome(f: Callable[[], Any]) -> dict[str, Any]:
    """The result of a call in the form that the bridge of tests/legacy.py uses."""
    try:
        return {"ok": f()}
    except DsiError as e:
        return {"error": e.code}


def timeless(x: dict[str, Any]) -> dict[str, Any]:
    """The result and the ledger of a run without the measured times."""
    r = {k: v for k, v in x["r"].items() if k != "timing"}
    measured = ("at", "wall_ms", "queue_ms", "ttft_ms", "decode_ms")
    return {"r": r, "timing": sorted(x["r"].get("timing", {})), "events": [{k: v for k, v in e.items() if k not in measured} for e in x["events"]]}


class Answers:
    """Known answers: calls of legacy functions with the results that the legacy gave."""

    def __init__(self, file: Path) -> None:
        self.data = json.loads(file.read_text("utf-8"))
        self.calls = self.data["calls"]

    def check(self, port: dict[str, Callable[..., Any]]) -> None:
        """port: the exported name of the legacy -> a function that takes the same arguments."""
        for c in self.calls:
            got = outcome(lambda c=c: port[c["name"]](*c["args"]))
            assert json.loads(json.dumps(got)) == c["result"], (c["name"], c["args"])

    def check_legacy(self) -> None:
        assert legacy([(c["file"], c["name"], c["args"]) for c in self.calls]) == [c["result"] for c in self.calls]
