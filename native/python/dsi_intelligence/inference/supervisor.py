"""Keeps local model servers within one memory budget: loads on demand, evicts idle ones, restarts crashed ones.

    lease = await supervisor.acquire(model_id, signal=token)   -> lease.endpoint, lease.provider, lease.release(forget=)

- A model is loaded once, however many requests use it. A model in use is never evicted.
- The least recently used idle model goes first. When nothing idle is left, the request is refused and not queued.
- A crashed server is started again only a few times in a window. After that the model stays refused until reset().
- A server that uses more memory than it reserved is stopped, when memory_of is given.
- release(forget=True) stops the server when nobody else uses it. A slot keeps the text of its last prompt, and a cancelled
  prompt can keep the processor busy for about a second. Stopping the process ends both at once.
- The binary and the weights are checked against their digests before every start, so a restart cannot serve other bytes.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.cancel import CancelToken
from ..core.canonical import digest, u16
from ..core.errors import DsiError
from ..core.kit import is_digest, is_int
from ..telemetry.economics import finite
from .errors import InferenceError
from .ports import now_ms, start, value_of
from .preflight import sha256_file
from .providers.loopback import create_loopback_provider
from .sidecar import resolve_model, start_sidecar


def _hash_folder(folder: str) -> str:
    files = []

    def refuse(e: OSError) -> None:
        raise e  # a part that nobody can read is a part that nobody checked

    for here, folders, names, fd in os.fwalk(folder, onerror=refuse, follow_symlinks=False):
        if any(stat.S_ISLNK(os.stat(d, dir_fd=fd, follow_symlinks=False).st_mode) for d in folders):
            raise ValueError("link in a model folder")
        for name in names:
            # O_NOFOLLOW refuses a link, and O_NONBLOCK does not wait for the other end of a pipe.
            with open(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    raise ValueError("not a file")
                sha256 = hashlib.file_digest(f, "sha256").hexdigest()
                files.append({"path": os.path.relpath(os.path.join(here, name), folder).replace(os.sep, "/"), "size_bytes": f.tell(), "sha256": sha256})
    return digest(sorted(files, key=lambda x: u16(x["path"])))


async def model_digest(path: str) -> str:
    """The digest of a model file. For a folder: the digest of the sorted list of {path, size_bytes, sha256} of every file in it.

    So a file that is added, removed or renamed changes it too. A link or anything else that is no regular file is refused.
    """
    return await asyncio.to_thread(_hash_folder, path) if os.path.isdir(path) else await sha256_file(path)


@dataclass(eq=False)
class _Slot:
    id: str
    state: str = "stopped"  # stopped, starting, ready or stopping. Every state but the first holds its memory.
    users: int = 0
    last_used: float = 0
    forget: bool = False
    over: bool = False
    server: Any = None
    crashes: list[float] = field(default_factory=list)


@dataclass(frozen=True, eq=False)
class Lease:
    model_id: str
    endpoint: str
    provider: Any
    #: release(forget=False) counts at once. Await the result to know that a server which had to stop is gone.
    release: Callable[..., Awaitable[None]]


class Supervisor:
    """Use create_supervisor()."""

    def __init__(
        self, models: Sequence[dict[str, Any]], budget_bytes: int, max_restarts: int, restart_window_ms: float, start_server: Callable[..., Awaitable[Any]],
        hash: Callable[[str], Awaitable[str]], now: Callable[[], float], memory_of: Callable[[Any], Any] | None, on_event: Callable[[dict[str, Any]], object],
    ) -> None:
        if not is_int(budget_bytes, 1):
            raise InferenceError("insufficient_memory", "budget")
        self._known = {m["model_id"]: m for m in models}
        if len(self._known) != len(models) or not all(is_int(m.get("required_bytes"), 1) and is_digest(m.get("weights_sha256")) for m in models):
            raise InferenceError("invalid_request", "models")
        self._budget, self._max_restarts, self._window = budget_bytes, max_restarts, restart_window_ms
        self._start, self._hash, self._now, self._memory_of, self._on_event = start_server, hash, now, memory_of, on_event
        self._slots: dict[str, _Slot] = {}
        self._closed = False
        # Loads and evictions happen one at a time and in order, so two requests cannot both count the same free memory.
        self._turn = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._counts = dict.fromkeys(("loads", "hits", "evictions", "crashes", "refused", "over_reservation", "forgotten"), 0)

    def _slot(self, id: str) -> _Slot:
        return self._slots.setdefault(id, _Slot(id))

    def _need(self, s: _Slot) -> int:
        return self._known[s.id]["required_bytes"]

    def _held(self) -> int:
        return sum(self._need(s) for s in self._slots.values() if s.state != "stopped")

    def _recent(self, s: _Slot) -> int:
        s.crashes = [t for t in s.crashes if self._now() - t < self._window]
        return len(s.crashes)

    def _crashed(self, s: _Slot) -> None:
        s.crashes.append(self._now())
        self._counts["crashes"] += 1

    def _exceeds(self, s: _Slot) -> bool:
        """True when the process uses more than its reservation. An unknown value is no proof of either."""
        used = self._memory_of(s.server) if s.server is not None and self._memory_of else None
        if not finite(used) or used <= self._need(s):
            return False
        self._counts["over_reservation"] += 1
        s.over = True
        self._on_event({"event": "over_reservation", "model_id": s.id, "used_bytes": used, "reserved_bytes": self._need(s)})
        return True

    async def _stop(self, s: _Slot, reason: str, **how: Any) -> None:
        server, s.state, s.server = s.server, "stopping", None
        try:
            if server is not None:
                await server.stop(**how)
        finally:
            s.state, s.forget = "stopped", False
            self._on_event({"event": "stopped", "model_id": s.id, "reason": reason})

    async def _retire(self, s: _Slot, reason: str) -> None:
        """Stops an unused server in its turn, so that no load counts its memory as free too early."""
        async with self._turn:
            if s.users == 0 and s.state == "ready":
                await self._stop(s, reason, grace_ms=0)

    async def _make_room(self, s: _Slot) -> None:
        need, free = self._need(s), self._budget - self._held()
        if need > self._budget:
            raise InferenceError("insufficient_memory", "model_over_budget")
        idle = sorted((x for x in self._slots.values() if x is not s and x.state == "ready" and x.users == 0), key=lambda x: x.last_used)
        out = []
        for x in idle:
            if free >= need:
                break
            out.append(x)
            free += self._need(x)
        if free < need:
            raise InferenceError("insufficient_memory", "models_in_use")  # nothing is evicted unless that makes enough room
        for x in out:
            self._counts["evictions"] += 1
            await self._stop(x, "evicted")

    async def _load(self, s: _Slot) -> None:
        await self._make_room(s)
        m, s.state = self._known[s.id], "starting"
        try:
            path = resolve_model(m["target"]["model_root"], m["target"]["model_file"], m["target"].get("dialect", "llama.cpp"))
            try:
                same = path is not None and await self._hash(path) == m["weights_sha256"]
            except (OSError, ValueError):
                same = False
            if not same:
                raise InferenceError("backend_identity_mismatch", "weights")
            server = await self._start(**m["target"])
            if self._closed:
                await server.stop()
                raise InferenceError("halted")
            s.server, s.state = server, "ready"
            self._counts["loads"] += 1
            if self._exceeds(s):
                await self._stop(s, "over_reservation")
                raise InferenceError("insufficient_memory", "reservation_exceeded")
            self._on_event({"event": "ready", "model_id": s.id, "load_ms": server.cold_load_ms})
            server.exit.add_done_callback(lambda _: self._ended(s, server))
        except BaseException as e:
            s.state = "stopped"
            if isinstance(e, DsiError) and e.code in ("backend_unavailable", "timeout"):
                self._crashed(s)
            raise

    def _ended(self, s: _Slot, server: Any) -> None:
        if s.server is not server:
            return  # stopped on purpose
        s.server, s.state = None, "stopped"
        self._crashed(s)
        self._on_event({"event": "crashed", "model_id": s.id})

    async def _ready(self, s: _Slot) -> None:
        async with self._turn:
            if self._closed:
                raise InferenceError("halted")
            if s.over:
                # Its reservation is wrong, so it could push another model out of memory. Somebody has to correct the number.
                raise InferenceError("insufficient_memory", "reservation_exceeded")
            if s.state == "ready":
                self._counts["hits"] += 1
                return
            if self._recent(s) > self._max_restarts:
                raise InferenceError("backend_unavailable", "restart_limit")
            await self._load(s)

    def _background(self, work: Awaitable[Any]) -> asyncio.Task[Any]:
        task = start(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _releaser(self, s: _Slot) -> Callable[..., Awaitable[None]]:
        done = False

        async def quietly(work: Awaitable[None]) -> None:
            try:
                await work
            except Exception:
                return

        def release(*, forget: bool = False) -> Awaitable[None]:
            nonlocal done
            nothing = asyncio.get_running_loop().create_future()
            nothing.set_result(None)
            if done:
                return nothing
            done = True
            s.users -= 1
            s.last_used = self._now()
            s.forget = s.forget or forget
            over = s.state == "ready" and not s.over and self._exceeds(s)
            if s.users > 0 or s.state != "ready" or not (over or s.over or s.forget):
                return nothing
            if s.forget:
                self._counts["forgotten"] += 1
            # Nobody waits for an answer of this server, so it does not get time to finish one.
            return self._background(quietly(self._retire(s, "over_reservation" if s.over else "forgotten")))

        return release

    async def acquire(self, model_id: str, *, signal: CancelToken | None = None) -> Lease:
        m = self._known.get(model_id)
        if m is None:
            raise InferenceError("model_not_approved")
        if self._closed:
            raise InferenceError("halted")
        if signal is not None and signal.cancelled:
            raise InferenceError("cancelled")
        s = self._slot(model_id)
        # Counted before waiting, so that nobody evicts the model between the load and its first use.
        s.users += 1
        release = self._releaser(s)
        try:
            # A load that another request also waits for does not end with the task of this one.
            await asyncio.shield(self._background(self._ready(s)))
            if signal is not None and signal.cancelled:
                raise InferenceError("cancelled")
            if s.server is None:
                raise InferenceError("backend_unavailable", "crashed")
            return Lease(model_id, s.server.endpoint, self._provider(m, s.server.endpoint), release)
        except BaseException:
            self._counts["refused"] += 1
            release()
            raise

    @staticmethod
    def _provider(m: dict[str, Any], endpoint: str) -> Any:
        t = m["target"]
        model = {"id": m["model_id"], "wire_id": t["alias"], "context_tokens": t["context_tokens"], "max_output_tokens": m["max_output_tokens"]}
        model |= {n: True for n in ("embeddings", "reranking") if m.get(n)}
        return create_loopback_provider(id=f"local-{m['model_id']}", dialect=t["dialect"], endpoint=endpoint, model=model)

    async def run_grouped(
        self, jobs: Sequence[dict[str, Any]], work: Callable[[dict[str, Any], Lease], Any], *, signal: CancelToken | None = None,
    ) -> list[dict[str, Any]]:
        """Runs jobs so that each model is loaded once: jobs for a loaded model first, then the rest grouped by model."""
        order = sorted(dict.fromkeys(j["model_id"] for j in jobs), key=lambda id: self._slot(id).state != "ready")
        out: list[Any] = [None] * len(jobs)
        for id in order:
            for i, job in enumerate(jobs):
                if job["model_id"] == id:
                    out[i] = await self._run_one(job, work, signal)
        return out

    async def _run_one(self, job: dict[str, Any], work: Callable[[dict[str, Any], Lease], Any], signal: CancelToken | None) -> dict[str, Any]:
        try:
            lease = await self.acquire(job["model_id"], signal=signal)
            try:
                return {"ok": True, "value": await value_of(work(job, lease))}
            finally:
                lease.release()
        except Exception as e:
            code = getattr(e, "code", None)
            return {"ok": False, "code": code if isinstance(code, str) else "backend_error"}

    def reset(self, model_id: str) -> None:
        """Somebody has looked at the crashes, or corrected the reservation."""
        s = self._slots.get(model_id)
        if s is not None:
            s.crashes, s.over = [], False

    def snapshot(self) -> dict[str, Any]:
        def row(id: str) -> dict[str, Any]:
            s = self._slots.get(id) or _Slot(id)
            return {"model_id": id, "state": s.state, "users": s.users, "recent_crashes": self._recent(s)}

        return {
            "budget_bytes": self._budget, "held_bytes": self._held(), "closed": self._closed, "counts": dict(self._counts),
            "models": [row(id) for id in self._known],
        }

    async def close(self) -> None:
        """Refuses new work and stops every server."""
        self._closed = True
        async with self._turn:
            await asyncio.gather(*(self._stop(s, "closed") for s in self._slots.values() if s.server is not None))


def create_supervisor(
    *, models: Sequence[dict[str, Any]], budget_bytes: int, max_restarts: int = 3, restart_window_ms: float = 600_000,
    start: Callable[..., Awaitable[Any]] = start_sidecar, hash: Callable[[str], Awaitable[str]] = model_digest, now: Callable[[], float] = now_ms,
    memory_of: Callable[[Any], Any] | None = None, on_event: Callable[[dict[str, Any]], object] = lambda _: None,
) -> Supervisor:
    """models: [{model_id, required_bytes, weights_sha256, max_output_tokens, target}]

    target: the arguments of start_sidecar(): dialect, binary, binary_sha256, model_root, model_file, socket or port, alias,
    context_tokens, parallel, extra. required_bytes covers weights, the cache of every slot and runtime buffers.
    weights_sha256: model_digest() of the file, or of the folder for a server that loads one.
    memory_of(server): bytes that its process uses now, or None when unknown. It is read after a load and after each release.
    on_event({event, model_id, ...}) gets fixed codes and numbers only.
    """
    return Supervisor(models, budget_bytes, max_restarts, restart_window_ms, start, hash, now, memory_of, on_event)
