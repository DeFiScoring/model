"""Checks a local runtime against real server processes: limits, streaming, cancelling, forgetting, crashes and closing.

Each row is passed or failed, with what was measured. It shows how the software behaves and nothing about the quality of
a model. The committed result is `benchmarks/hardware/reliability-synthetic.v1.json`.
"""

from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Timer
from typing import Any

from ..core.canonical import seal
from ..core.errors import DsiError, fail
from . import host
from .served import Runtime, alive, call, code_of, connected, follows, idle_after, memory_holds, open_files, resident_bytes

SECRET = f"needle-{'q7x' * 6}-end"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["kind", "n"],
    "additionalProperties": False,
    "properties": {"kind": {"enum": ["a", "b"]}, "n": {"type": "integer"}},
}
Result = tuple[bool, dict[str, Any]]


def made_up(seed: str, characters: int) -> str:
    words = [f"{seed} "]
    size = len(words[0])
    while size < characters:
        words.append(f"line {len(words) - 1} of a made-up text. ")
        size += len(words[-1])
    return "".join(words)[:characters]


def _low(model: Mapping[str, Any]) -> dict[str, Any]:
    """The same model with a reservation that is far too small, and its own socket, because the first server uses the other one."""
    target = dict(model["target"])
    if isinstance(target.get("socket"), str):
        target["socket"] = f"{target['socket'].removesuffix('.sock')}-low.sock"
    return {**model, "required_bytes": 4_000_000, "target": target}


class _Checks:
    def __init__(self, runtime: Runtime, models: Sequence[Mapping[str, Any]]) -> None:
        self.runtime, self.models = runtime, models
        self.main, self.second = models[0], models[1]
        self.pids: set[int] = set()
        self.supervisor = self.make(models)
        try:
            self.lease = self.supervisor.acquire(self.main["model_id"])
            one, two = (self.ask(made_up("m", n), out=1)["tokens_in"] for n in (400, 800))
            if two <= one:
                fail("failed", "token_counts_do_not_grow")
        except BaseException:
            self.supervisor.close()
            raise
        # How many characters fill most of the context. Tokenizers differ, so it is measured.
        self.most = int(self.main["target"]["context_tokens"] * 0.9 * 400 / (two - one))

    def make(self, models: Sequence[Mapping[str, Any]], max_restarts: int = 3) -> Any:
        budget = max(m["required_bytes"] for m in models)
        return self.runtime.supervisor(models, budget_bytes=budget, max_restarts=max_restarts, memory_of=resident_bytes)

    def ask(self, content: str, **how: Any) -> dict[str, Any]:
        return call(self.lease.provider, content, **how)

    def together(self, jobs: Sequence[Callable[[], dict[str, Any]]]) -> list[dict[str, Any]]:
        with ThreadPoolExecutor(len(jobs)) as pool:
            return [f.result() for f in [pool.submit(job) for job in jobs]]

    def again(self) -> None:
        self.lease = self.supervisor.acquire(self.main["model_id"])

    def remember(self) -> None:
        self.pids |= {pid for _, pid in self.supervisor.started()}

    def memory_within_reservation(self) -> Result:
        n = self.main["target"].get("parallel") or 1
        self.together([lambda i=i: self.ask(made_up(f"full{i}", self.most), out=64, seed=1) for i in range(n)])  # type: ignore[misc]
        used, reserved = resident_bytes(self.lease.pid), self.main["required_bytes"]
        return used is not None and used <= reserved, {"used_bytes": used, "reserved_bytes": reserved}

    def wrong_reservation_is_refused(self) -> Result:
        model = _low(self.second)
        supervisor = self.make([model])
        try:
            first, again = (code_of(lambda: supervisor.acquire(model["model_id"])) for _ in range(2))
            started = [pid for _, pid in supervisor.started()]
            self.pids |= set(started)
            stopped = bool(started) and not any(map(alive, started))
            return first == again == "insufficient_memory" and stopped, {"first": first, "again": again}
        finally:
            supervisor.close()

    def prompt_over_the_context_is_refused(self) -> Result:
        code = code_of(lambda: self.ask(made_up("long", self.most * 2), out=8))
        after = code_of(lambda: self.ask("short", out=4))
        return (code, after) == ("context_exceeded", "ok"), {"code": code, "next_request": after}

    def answer_stops_at_the_limit_and_says_so(self) -> Result:
        said = self.ask("Count.", out=24, seed=3)
        tokens, finish = said["tokens_out"], said["finish"]
        return tokens <= 24 and (finish == "length") == (tokens == 24), {"tokens_out": tokens, "finish": finish}

    def token_counts_match_for_the_same_prompt(self) -> Result:
        body = made_up("count", 900)
        alone = self.ask(body, out=16, seed=5)
        bodies = [body if i == 2 else made_up(f"other{i}", 300 * (i + 1)) for i in range(4)]
        many = self.together([lambda b=b: self.ask(b, out=16, seed=5) for b in bodies])  # type: ignore[misc]
        counts = [r["tokens_in"] for r in (alone, many[2], self.ask(body, out=16))]
        others = [r["tokens_in"] for i, r in enumerate(many) if i != 2]
        return len(set(counts)) == 1 and counts[0] > 0, {"prompt_tokens": counts, "others": others}

    def streamed_pieces_equal_the_answer(self) -> Result:
        seen: list[str] = []
        said = self.ask("Say something.", out=96, seed=7, on_text=seen.append)
        return "".join(seen) == said["text"] and len(seen) > 1, {"pieces": len(seen), "characters": len(said["text"])}

    def nothing_is_streamed_after_a_stop(self) -> Result:
        stop, before, late = Event(), 0, 0

        def piece(_: str) -> None:
            nonlocal before, late
            if stop.is_set():
                late += 1
                return
            before += 1
            if before == 3:
                stop.set()

        code = code_of(lambda: self.ask("Say more.", out=400, seed=9, stop=stop, on_text=piece))
        time.sleep(0.2)
        return code == "cancelled" and late == 0, {"code": code, "pieces_before": before, "pieces_after": late}

    def structured_output_is_valid_or_refused(self) -> Result:
        count = {"valid": 0, "cut_off": 0, "refused": 0, "wrong": 0}
        for seed in range(1, 9):
            try:
                said = self.ask("Return the object.", out=64 if seed % 2 else 4, seed=seed, schema=SCHEMA)
            except DsiError:
                count["refused"] += 1
                continue
            count["valid" if follows(said["text"], SCHEMA) else "cut_off" if said["finish"] == "length" else "wrong"] += 1
        return count["wrong"] == 0 and count["valid"] > 0, count

    def the_server_keeps_the_last_prompt_in_memory(self) -> Result:
        """This row records a property of the runtime, so it passes either way. `forget` is the answer to it."""
        self.ask(f"{SECRET} {made_up('s', 300)}", out=4)
        pid = self.lease.pid
        return True, {"holds_prompt_text": memory_holds(pid, SECRET), "open_files": open_files(pid)}

    def forget_ends_the_process_and_its_memory(self) -> Result:
        old, started = self.lease.pid, time.perf_counter()
        self.lease.release(forget=True)
        stopped, gone = time.perf_counter() - started, not alive(old)
        self.again()
        clean = memory_holds(self.lease.pid, SECRET) is False
        measured = {"stopped_ms": round(stopped * 1000), "ready_again_ms": round((time.perf_counter() - started) * 1000)}
        return gone and self.lease.pid != old and clean, measured

    def cancel_with_forget_frees_the_processor(self) -> Result:
        plain: list[int | None] = []
        forget: list[int] = []
        for i in range(4):
            for forgetting in (False, True):
                stop, asked, pid = Event(), [0.0], self.lease.pid

                def halt(stop: Event = stop, asked: list[float] = asked) -> None:
                    asked[0] = time.perf_counter()
                    stop.set()

                body = made_up(f"stop{i}{str(forgetting).lower()}", self.most)
                timer = Timer(0.06, halt)
                timer.start()
                code = code_of(lambda: self.ask(body, out=64, seed=1, stop=stop))  # noqa: B023
                timer.cancel()
                if code != "cancelled":
                    return False, {"code": code}
                if not forgetting:
                    idle = idle_after(pid, asked[0])
                    plain.append(None if idle is None else round(idle))
                    continue
                self.lease.release(forget=True)
                if alive(pid):
                    return False, {}
                forget.append(round((time.perf_counter() - asked[0]) * 1000))
                self.again()
        return max(forget) < 200, {"plain_idle_ms": plain, "forget_idle_ms": forget}

    def a_crash_ends_the_request_and_the_next_one_works(self) -> Result:
        pid = self.lease.pid
        Timer(0.08, lambda: os.kill(pid, signal.SIGKILL)).start()
        code = code_of(lambda: self.ask(made_up("crash", self.most), out=200, seed=1))
        self.lease.release()
        time.sleep(0.02)
        self.again()
        works = code_of(lambda: self.ask("again", out=4)) == "ok"
        return code in ("backend_unavailable", "backend_error") and works, {"code": code, "crashes": self.supervisor.counts()["crashes"]}

    def a_model_in_use_is_not_evicted_and_an_idle_one_is(self) -> Result:
        busy, old = code_of(lambda: self.supervisor.acquire(self.second["model_id"])), self.lease.pid
        self.lease.release()
        other = self.supervisor.acquire(self.second["model_id"])
        gone, pid = not alive(old), other.pid
        other.release()
        self.again()
        return busy == "insufficient_memory" and gone and not alive(pid), {"while_busy": busy, "evictions": self.supervisor.counts()["evictions"]}

    def repeated_crashes_stop_the_restarts(self) -> Result:
        self.lease.release()
        self.supervisor.close()
        self.remember()
        self.supervisor = self.make(self.models, max_restarts=1)

        def crash() -> None:
            self.again()
            os.kill(self.lease.pid, signal.SIGKILL)
            self.lease.release()
            time.sleep(0.03)

        codes = [code_of(crash) for _ in range(3)]
        return codes == ["ok", "ok", "backend_unavailable"], {"codes": codes}

    def closing_leaves_no_process(self) -> Result:
        self.supervisor.close()
        time.sleep(0.02)
        self.remember()
        left = sum(map(alive, self.pids))
        return bool(self.pids) and left == 0, {"left": left}


CHECKS = tuple(name for name in vars(_Checks) if not name.startswith("_") and name not in ("make", "ask", "together", "again", "remember"))


def _row(name: str, work: Callable[[], Result]) -> dict[str, Any]:
    try:
        ok, measured = work()
    except Exception as error:  # a check that breaks is a failed row; only its stable code is kept
        ok, measured = False, {"error": error.code if isinstance(error, DsiError) else "error"}
    return {"id": name, "outcome": "passed" if ok else "failed", "measured": measured}


def reliability(runtime: Runtime | None, spec: Mapping[str, Any]) -> dict[str, Any]:
    """The spec of `runtime.measure`, with two models. Linux only, because the checks look at processes."""
    runtime = connected(runtime, spec)
    models, here = spec["models"], host.describe()
    if len(models) < 2:
        fail("usage", "two_models_required")
    checks = _Checks(runtime, models)
    try:
        rows = [_row(name, getattr(checks, name)) for name in CHECKS]
    finally:
        checks.supervisor.close()
    passed = sum(r["outcome"] == "passed" for r in rows)
    return seal(
        {
            "schema": "dsi.runtime-reliability.v1",
            "synthetic": True,
            **({"stub": True} if runtime.stub else {}),
            "weights": "random",
            "quality": None,
            "machine": {"cpu": here["cpu"], "cpus": here["cpus"]},
            "runtime_sha256": models[0]["target"].get("binary_sha256"),
            "weights_sha256": [m["weights_sha256"] for m in models],
            "passed": passed,
            "failed": len(rows) - passed,
            "rows": rows,
        }
    )
