"""Measures the path of a local runtime itself, with random weights.

The output of such a model is noise, so task success, cost and energy stay None. The times hold for one machine, one
build and one model shape. The committed result is `benchmarks/hardware/runtime-synthetic.v1.json`.
"""

from __future__ import annotations

import os
import platform
import signal
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event, Timer
from typing import Any

from ..core.canonical import seal
from ..core.errors import DsiError, fail
from . import host
from .served import Lease, Runtime, Supervisor, call, code_of, connected, follows, idle_after, middle, rounded
from .sheets import whole
from .trials import filler, proc_memory

SCHEMAS: tuple[dict[str, Any], ...] = (
    {"type": "object", "required": ["ok"], "additionalProperties": False, "properties": {"ok": {"type": "boolean"}}},
    {
        "type": "object",
        "required": ["kind", "n"],
        "additionalProperties": False,
        "properties": {"kind": {"enum": ["a", "b", "c"]}, "n": {"type": "integer"}},
    },
    {
        "type": "object",
        "required": ["items"],
        "additionalProperties": False,
        "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 12}}},
    },
)
Memory = Callable[[int], Mapping[str, Any]]


@dataclass
class _Bench:
    models: Sequence[Mapping[str, Any]]
    contexts: Sequence[int]
    levels: Sequence[int]
    repeats: int
    supervisor: Supervisor
    lease: Lease
    memory: Memory
    base: int = 0  # tokens of a prompt with 400 characters
    per: float = 1.0  # tokens for one more character

    def ask(self, content: str, **how: Any) -> dict[str, Any]:
        return call(self.lease.provider, content, **how)

    def size(self) -> None:
        """Tokenizers differ, so the characters for a wanted prompt length are measured."""
        one, two = (self.ask(filler("size", n), out=1)["tokens_in"] for n in (400, 800))
        if two <= one:
            fail("failed", "token_counts_do_not_grow")
        self.base, self.per = one, (two - one) / 400

    def characters(self, tokens: float) -> int:
        return max(20, int(400 + (tokens - self.base) // self.per))

    def context(self) -> list[dict[str, Any]]:
        """Prompt length, and what a kept prefix saves. The second prompt shares all but its last 40 characters."""
        rows = []
        for tokens in self.contexts:
            fresh, reused = [], []
            for i in range(self.repeats):
                body = filler(f"c{tokens}r{i}", self.characters(tokens) - 40)
                fresh.append(self.ask(body + ("first question " * 3)[:40]))
                reused.append(self.ask(body + ("other question " * 3)[:40]))
            rows.append(
                {
                    "prompt_tokens": fresh[0]["tokens_in"],
                    "first_token_ms_p50": middle([r["ttft_ms"] for r in fresh]),
                    "first_token_same_prefix_ms_p50": middle([r["ttft_ms"] for r in reused]),
                    "prompt_tokens_per_s_p50": middle([r["tokens_in"] * 1000 / r["prompt_ms"] if r["prompt_ms"] else None for r in fresh]),
                    "output_tokens_per_s_p50": middle([_speed(r) for r in fresh]),
                    "wall_ms_p50": middle([r["wall_ms"] for r in fresh]),
                    "output_tokens": [r["tokens_out"] for r in fresh],
                }
            )
        return rows

    def concurrency(self) -> list[dict[str, Any]]:
        """Requests at once, each with its own prompt."""
        jobs = [filler(f"job {i}", self.characters(512)) for i in range(max(self.levels) * 2)]
        rows = []
        for level in self.levels:
            if level > (self.models[0]["target"].get("parallel") or 1):
                continue
            started = time.perf_counter()
            with ThreadPoolExecutor(level) as pool:
                said = list(pool.map(lambda body: self.ask(body, out=64, seed=1), jobs))
            wall = (time.perf_counter() - started) * 1000
            rows.append(
                {
                    "at_once": level,
                    "requests": len(said),
                    "wall_ms": rounded(wall),
                    "output_tokens_per_s": rounded(sum(r["tokens_out"] for r in said) * 1000 / wall),
                    "latency_ms_p50": middle([r["wall_ms"] for r in said]),
                    "latency_ms_max": rounded(max(r["wall_ms"] for r in said)),
                    "first_token_ms_p50": middle([r["ttft_ms"] for r in said]),
                }
            )
        return rows

    def same_budget(self) -> dict[str, Any]:
        """One long call against four short ones that read the same number of prompt tokens in total."""
        total, alone, split = self.contexts[-1], [], []
        for i in range(self.repeats):
            alone.append(self.ask(filler(f"solo{i}", self.characters(total)), out=32, seed=1))
            bodies = [filler(f"split{i}{j}", self.characters(total / 4)) for j in range(4)]
            started = time.perf_counter()
            with ThreadPoolExecutor(4) as pool:
                said = list(pool.map(lambda body: self.ask(body, out=8, seed=1), bodies))
            split.append({"wall_ms": (time.perf_counter() - started) * 1000, "tokens": sum(map(_tokens, said))})
        return {
            "one_call": {"tokens": _tokens(alone[0]), "wall_ms_p50": middle([r["wall_ms"] for r in alone])},
            "four_calls": {"tokens": split[0]["tokens"], "wall_ms_p50": middle([r["wall_ms"] for r in split])},
            "quality": None,
        }

    def cancel(self) -> dict[str, Any]:
        """Until the caller is free, and until the server stops using the processor."""
        return {phase: self._cancelled([self._cancel(phase, i) for i in range(self.repeats)]) for phase in ("prompt", "answer")}

    def _cancel(self, phase: str, i: int) -> tuple[float, float | None] | None:
        stop, asked = Event(), [0.0]

        def halt(_: str = "") -> None:
            if not stop.is_set():
                asked[0] = time.perf_counter()
                stop.set()

        body = filler(f"cancel{phase}{i}", self.characters(self.contexts[-1] if phase == "prompt" else 256))
        timer = Timer(0.06, halt)
        if phase == "prompt":
            timer.start()
        code = code_of(lambda: self.ask(body, out=512, seed=1, stop=stop, on_text=halt if phase == "answer" else None))
        returned = (time.perf_counter() - asked[0]) * 1000
        timer.cancel()
        return (returned, idle_after(self.lease.pid, asked[0])) if code == "cancelled" else None

    def _cancelled(self, seen: Sequence[tuple[float, float | None] | None]) -> dict[str, Any]:
        done = [x for x in seen if x is not None]
        idle = [i for _, i in done]
        return {
            "cancelled": len(done),
            "attempts": self.repeats,
            "caller_free_ms_max": rounded(max((r for r, _ in done), default=None)),
            "server_idle_ms_max": None if None in idle else rounded(max((i for i in idle if i is not None), default=None)),
        }

    def structured(self, room: int) -> dict[str, int]:
        count = {"attempts": 0, "valid": 0, "cut_off": 0, "invalid": 0, "backend_error": 0}
        for schema in SCHEMAS:
            for seed in range(1, self.repeats * 2 + 1):
                count["attempts"] += 1
                try:
                    said = self.ask("Return the object.", out=room, seed=seed, schema=schema)
                except DsiError as error:
                    if error.code != "backend_error":
                        raise
                    count["backend_error"] += 1
                    continue
                count["valid" if follows(said["text"], schema) else "cut_off" if said["finish"] == "length" else "invalid"] += 1
        return count

    def growth(self) -> dict[str, Any]:
        """Many different prompts, one after another. The memory of the server must stay where it is."""
        before = self.memory(self.lease.pid).get("peak_bytes")
        for i in range(24):
            self.ask(filler(f"other {i}", self.characters(1000)), out=1)
        after = self.memory(self.lease.pid)
        peak = after.get("peak_bytes")
        return {"growth_over_24_prompts_bytes": None if before is None or peak is None else peak - before, **after, "reserved_bytes": self.models[0]["required_bytes"]}

    def restart(self) -> dict[str, Any]:
        """A killed server is replaced on the next request."""
        old, body = self.lease.pid, filler("crash", self.characters(self.contexts[-1]))
        killer = Timer(0.05, lambda: os.kill(old, signal.SIGKILL))
        killer.start()
        lost = code_of(lambda: self.ask(body, out=256, seed=1))
        started = time.perf_counter()
        self.lease.release()
        while self.supervisor.counts()["crashes"] == 0:
            if time.perf_counter() - started > 10:
                fail("failed", "crash_not_seen")
            time.sleep(0.001)
        self.lease = self.supervisor.acquire(self.models[0]["model_id"])
        back = self.ask("hello", out=4)
        return {
            "running_request": "finished" if lost == "ok" else lost,
            "new_pid": self.lease.pid != old,
            "answering_again_ms": rounded((time.perf_counter() - started) * 1000),
            "tokens_out": back["tokens_out"],
        }


def _load(supervisor: Supervisor, models: Sequence[Mapping[str, Any]], repeats: int) -> tuple[Lease, dict[str, Any]]:
    """A new process each time. The weights are in the page cache, so this is not a cold disk."""
    main, switches = models[0]["model_id"], []
    if len(models) == 1:
        lease = supervisor.acquire(main)
    for i in range(repeats if len(models) > 1 else 0):
        if i:
            lease.release()
        supervisor.acquire(models[1]["model_id"]).release()
        started = time.perf_counter()
        lease = supervisor.acquire(main)
        switches.append((time.perf_counter() - started) * 1000)
    return lease, {
        "page_cache": "warm",
        "server_ready_ms_p50": middle(supervisor.load_times(main)),
        "switch_ms_p50": middle(switches),
        "evictions": supervisor.counts()["evictions"],
    }


def _tokens(said: Mapping[str, Any]) -> int:
    return int(said["tokens_in"] + said["tokens_out"])


def _speed(said: Mapping[str, Any]) -> float | None:
    after_first = said["wall_ms"] - said["ttft_ms"] if said["ttft_ms"] is not None else 0
    return (said["tokens_out"] - 1) * 1000 / after_first if said["tokens_out"] > 1 and after_first > 0 else None


def _shape(model: Mapping[str, Any]) -> dict[str, Any]:
    target = model["target"]
    return {
        "model_id": model["model_id"],
        "weights_sha256": model["weights_sha256"],
        "runtime_sha256": target.get("binary_sha256"),
        "context_tokens": target["context_tokens"],
        "parallel": target.get("parallel", 1),
        "batch_tokens": target.get("batch_tokens", 512),
        "prompt_cache_mb": target.get("prompt_cache_mb", 0),
        "extra": target.get("extra", []),
    }


def measure(runtime: Runtime | None, spec: Mapping[str, Any], *, memory: Memory = proc_memory, on_step: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """spec: synthetic: True, models: [{model_id, required_bytes, weights_sha256, target}], contexts, concurrency and repeats."""
    runtime = connected(runtime, spec)
    models, repeats, here = spec["models"], spec.get("repeats", 3), host.describe()
    if not whole(repeats) or repeats < 1:
        fail("usage", "bad_count")
    out: dict[str, Any] = {
        "schema": "dsi.runtime-bench.v1",
        "synthetic": True,
        **({"stub": True} if runtime.stub else {}),
        "weights": "random",
        "task_success": None,
        "cost_per_correct_task": None,
        "energy_wh": None,
        "machine": {**{k: here[k] for k in ("cpu", "cpus", "memory_bytes")}, "kernel": platform.release()},
        "models": [_shape(m) for m in models],
    }
    supervisor = runtime.supervisor(models, budget_bytes=spec.get("budget_bytes", models[0]["required_bytes"]))
    try:
        lease, out["load"] = _load(supervisor, models, repeats)
        bench = _Bench(models, spec.get("contexts", [500, 1500, 3500]), spec.get("concurrency", [1, 2, 4]), repeats, supervisor, lease, memory)
        bench.size()
        steps: tuple[tuple[str, Callable[[], Any]], ...] = (
            ("context", bench.context),
            ("concurrency", bench.concurrency),
            ("same_token_budget", bench.same_budget),
            ("cancel", bench.cancel),
            ("structured", lambda: {"room_for_256_tokens": bench.structured(256), "room_for_8_tokens": bench.structured(8)}),
            ("memory", bench.growth),
            ("restart", bench.restart),
        )
        for name, step in steps:
            on_step(name)
            out[name] = step()
        bench.lease.release()
        out["supervisor"] = dict(supervisor.counts())
    finally:
        supervisor.close()
    return seal(out)
