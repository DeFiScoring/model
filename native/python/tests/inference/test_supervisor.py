from __future__ import annotations

import asyncio
import contextlib
import os
import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from inference.inference_support import ask, code_of, in_loop, rig, task

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.supervisor import create_supervisor, model_digest


@contextlib.asynccontextmanager
async def setup(root: Path, sizes: dict[str, int], *, fail: Callable[[str], bool] = lambda _: False, load_ms: float = 0, **o: Any) -> AsyncIterator[Any]:
    root.mkdir(exist_ok=True)
    log: list[str] = []
    servers: dict[str, Any] = {}
    models = []
    for id, required_bytes in sizes.items():
        (root / id).write_text(id)
        target = {"dialect": "llama.cpp", "model_root": str(root), "model_file": id, "alias": id, "context_tokens": 100}
        models.append({"model_id": id, "required_bytes": required_bytes, "weights_sha256": sha256(id), "max_output_tokens": 10, "target": target})

    async def start(**target: Any) -> Any:
        alias = target["alias"]
        log.append(f"start {alias}")
        if fail(alias):
            raise InferenceError("backend_unavailable")
        await asyncio.sleep(load_ms / 1000)
        ended = asyncio.get_running_loop().create_future()

        def end() -> None:
            if not ended.done():
                ended.set_result(None)

        async def stop(**_: Any) -> None:
            log.append(f"stop {alias}")
            end()

        servers[alias] = SimpleNamespace(endpoint=f"unix:/{alias}.sock", cold_load_ms=1, exit=ended, crash=end, stop=stop)
        return servers[alias]

    clock = SimpleNamespace(ms=0)

    def now() -> int:
        clock.ms += 1
        return clock.ms

    sup = create_supervisor(**{"models": models, "budget_bytes": 100, "start": start, "now": now, **o})
    try:
        yield SimpleNamespace(sup=sup, log=log, servers=servers, clock=clock)
    finally:
        await sup.close()


async def use(sup: Any, id: str) -> None:
    (await sup.acquire(id)).release()


def starts(f: Any) -> int:
    return sum(x.startswith("start") for x in f.log)


@in_loop
async def test_a_model_loads_once_and_the_idle_one_used_longest_ago_makes_room(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 40, "b": 40, "c": 40}) as f:
        x, y = await asyncio.gather(f.sup.acquire("a"), f.sup.acquire("a"))
        assert f.log == ["start a"]
        for lease in (x, y, y):
            lease.release()
        for id in ("b", "a", "c"):
            await use(f.sup, id)
        assert f.log == ["start a", "start b", "stop b", "start c"]
        assert (f.sup.snapshot()["held_bytes"], f.sup.snapshot()["counts"]["evictions"]) == (80, 1)


@in_loop
async def test_a_model_in_use_is_never_evicted_and_a_refusal_evicts_nobody(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 60, "b": 30, "c": 60, "huge": 101}) as f:
        a = await f.sup.acquire("a")
        await use(f.sup, "b")
        assert await code_of(f.sup.acquire("c")) == "insufficient_memory"
        assert f.log == ["start a", "start b"], "stopping b would not have made enough room"
        assert await code_of(f.sup.acquire("huge")) == "insufficient_memory"
        assert await code_of(f.sup.acquire("nobody")) == "model_not_approved"
        a.release()
        await use(f.sup, "c")
        assert f.sup.snapshot()["held_bytes"] <= 100


@in_loop
async def test_two_requests_at_once_cannot_both_take_the_last_memory(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 60, "b": 60}) as f:
        r = await asyncio.gather(f.sup.acquire("a"), f.sup.acquire("b"), return_exceptions=True)
        assert [isinstance(x, Exception) for x in r] == [False, True]
        assert f.sup.snapshot()["held_bytes"] == 60
        assert [m["users"] for m in f.sup.snapshot()["models"]] == [1, 0]


@in_loop
async def test_a_crashed_server_is_started_again_but_not_for_ever(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 10}, max_restarts=2, restart_window_ms=1000) as f:
        for _ in range(3):
            await use(f.sup, "a")
            f.servers["a"].crash()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        assert await code_of(f.sup.acquire("a")) == "backend_unavailable"
        assert len(f.log) == 3
        assert f.sup.snapshot()["held_bytes"] == 0, "a dead server holds no memory"
        f.clock.ms += 2000
        assert await code_of(f.sup.acquire("a")) == "ok"
    async with setup(tmp_path / "n", {"a": 10}, max_restarts=1, fail=lambda _: True) as g:
        assert [await code_of(g.sup.acquire("a")) for _ in range(3)] == ["backend_unavailable"] * 3
        assert len(g.log) == 2
        g.sup.reset("a")
        await code_of(g.sup.acquire("a"))
        assert len(g.log) == 3


@in_loop
async def test_changed_weights_are_refused_at_every_start(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 10}) as f:
        await use(f.sup, "a")
        (tmp_path / "m" / "a").write_text("other")
        f.servers["a"].crash()
        await asyncio.sleep(0.001)
        assert await code_of(f.sup.acquire("a")) == "backend_identity_mismatch"
        assert len(f.log) == 1


@in_loop
async def test_a_folder_of_weights_is_pinned_by_the_name_size_and_bytes_of_every_file(tmp_path: Path) -> None:
    root = tmp_path / "m"
    async with setup(root, {"a": 10}) as f:
        folder = root / "mlx"
        (folder / "sub").mkdir(parents=True)
        (folder / "model.safetensors").write_text("w")
        (folder / "sub" / "b.json").write_text("{}")
        rows = [{"path": p, "size_bytes": len(x), "sha256": sha256(x)} for p, x in (("model.safetensors", "w"), ("sub/b.json", "{}"))]
        assert await model_digest(str(folder)) == digest(rows)
        target = {"dialect": "mlx-lm", "model_root": str(root), "model_file": "mlx", "alias": "a", "context_tokens": 100}
        model = {"model_id": "a", "required_bytes": 10, "weights_sha256": digest(rows), "max_output_tokens": 10, "target": target}

        async def answer() -> str:
            sup = create_supervisor(models=[model], budget_bytes=100, start=f.sup._start)
            try:
                return await code_of(sup.acquire("a"))
            finally:
                await sup.close()

        assert await answer() == "ok"

        def put(name: str, how: Callable[[Path], object]) -> Path:
            how(folder / name)
            return folder / name

        for extra in (
            lambda: put("more.py", Path.touch), lambda: put("link", lambda p: p.symlink_to("model.safetensors")), lambda: put("way", lambda p: p.symlink_to("sub")),
            lambda: put("pipe", os.mkfifo),
        ):
            added = extra()
            assert await answer() == "backend_identity_mismatch", added.name
            added.unlink()
        assert await answer() == "ok"
        (folder / "sub" / "b.json").rename(tmp_path / "away")
        (folder / "sub" / "b.json").symlink_to(tmp_path / "away")
        assert await answer() == "backend_identity_mismatch", "a link to the same bytes can be turned later"
        (folder / "sub" / "b.json").unlink()
        (tmp_path / "away").rename(folder / "sub" / "b.json")
        assert await answer() == "ok"
        (folder / "sub" / "b.json").rename(folder / "sub" / "c.json")
        assert await answer() == "backend_identity_mismatch", "a new name"
        target["model_file"] = "none"
        assert await answer() == "backend_identity_mismatch", "a missing folder"


@in_loop
async def test_jobs_are_grouped_by_model_so_mixed_work_loads_each_model_once(tmp_path: Path) -> None:
    jobs = [{"model_id": id, "n": n} for n, id in enumerate("ababa")]

    async def work(job: dict[str, Any], _lease: Any) -> int:
        if job["n"] == 3:
            raise RuntimeError("x")
        return job["n"]

    async with setup(tmp_path / "m", {"a": 60, "b": 60}) as f:
        r = await f.sup.run_grouped(jobs, work)
        assert [x["value"] if x["ok"] else x["code"] for x in r] == [0, 1, 2, "backend_error", 4]
        assert starts(f) == 2
    async with setup(tmp_path / "n", {"a": 60, "b": 60}) as g:
        for j in jobs:
            await use(g.sup, j["model_id"])
        assert starts(g) == 5, "in the order given, every job loads again"


@in_loop
async def test_close_stops_every_server_and_refuses_later_work(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 10, "b": 10}) as f:
        await f.sup.acquire("a")
        await f.sup.acquire("b")
        await f.sup.close()
        assert (sum(x.startswith("stop") for x in f.log), await code_of(f.sup.acquire("a"))) == (2, "halted")


@in_loop
async def test_a_server_that_was_still_loading_when_the_supervisor_closed_is_stopped(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 10}, load_ms=20) as f:
        work = asyncio.ensure_future(code_of(f.sup.acquire("a")))
        while not f.log:
            await asyncio.sleep(0.001)
        await f.sup.close()
        assert (await work, f.log) == ("halted", ["start a", "stop a"])


@in_loop
async def test_a_caller_that_leaves_during_a_load_does_not_hold_the_model(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 60, "b": 60}, load_ms=20) as f:
        leaving, staying = asyncio.ensure_future(f.sup.acquire("a")), asyncio.ensure_future(f.sup.acquire("a"))
        while not f.log:
            await asyncio.sleep(0.001)
        leaving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await leaving
        lease = await staying
        assert (f.log, f.sup.snapshot()["models"][0]["users"]) == (["start a"], 1)
        lease.release()
        c = CancelToken()
        work = asyncio.ensure_future(code_of(f.sup.acquire("b", signal=c)))
        await asyncio.sleep(0.005)
        c.cancel()
        assert (await work, f.sup.snapshot()["models"][1]["users"]) == ("cancelled", 0)


@in_loop
async def test_a_preview_arrives_in_pieces_never_with_a_schema_and_never_after_a_stop() -> None:
    got: list[str] = []
    a = rig(respond=lambda _: "hello there")
    r = await a.gateway.submit(task(), ask(), on_text=got.append)
    assert (r["ok"], "".join(got)) == (True, "hello there")
    s = await a.gateway.submit(task(attempt=1), ask("x", schema={"type": "object"}), on_text=got.append)
    assert (s["error"]["code"], len(a.provider.calls)) == ("invalid_request", 1)

    def display(_: str) -> None:
        raise RuntimeError("display")

    assert (await a.gateway.submit(task(attempt=2), ask(), on_text=display))["ok"] is True
    late, c = [], CancelToken()

    async def respond(_: Any) -> str:
        c.cancel()
        await asyncio.sleep(0.01)
        return "late"

    x = await rig(latency_ms=0, respond=respond).gateway.submit(task(), ask(), signal=c, on_text=late.append)
    await asyncio.sleep(0.03)
    assert (x["error"]["code"], late) == ("cancelled", [])


@in_loop
async def test_a_server_that_uses_more_than_it_reserved_is_stopped_and_stays_refused_until_somebody_corrects_it(tmp_path: Path) -> None:
    used: dict[str, Any] = {"a": 30, "b": 10}

    def memory_of(server: Any) -> Any:
        return used[re.search(r"/(\w)\.sock", server.endpoint)[1]]

    async with setup(tmp_path / "m", {"a": 40, "b": 40}, memory_of=memory_of) as f:
        a, again = await f.sup.acquire("a"), await f.sup.acquire("a")
        used["a"] = 41
        await a.release()
        assert f.log == ["start a"], "a request that is still running keeps its server"
        assert await code_of(f.sup.acquire("a")) == "insufficient_memory"
        await again.release()
        assert (f.log, f.sup.snapshot()["held_bytes"]) == (["start a", "stop a"], 0)
        used["b"] = 41
        assert await code_of(f.sup.acquire("b")) == "insufficient_memory"
        assert f.sup.snapshot()["counts"]["over_reservation"] == 2
        used["a"] = 20
        f.sup.reset("a")
        assert await code_of(f.sup.acquire("a")) == "ok"
        # Memory that cannot be read is not called a fault.
        used["b"] = None
        f.sup.reset("b")
        assert await code_of(f.sup.acquire("b")) == "ok"


@in_loop
async def test_forget_stops_the_server_after_its_last_user_and_the_next_request_gets_a_new_process(tmp_path: Path) -> None:
    async with setup(tmp_path / "m", {"a": 10}) as f:
        x, y = await f.sup.acquire("a"), await f.sup.acquire("a")
        await x.release(forget=True)
        assert f.log == ["start a"]
        await y.release()
        assert f.log == ["start a", "stop a"]
        await (await f.sup.acquire("a")).release()
        counts = f.sup.snapshot()["counts"]
        assert (f.log, counts["crashes"], counts["forgotten"]) == (["start a", "stop a", "start a"], 0, 1)
        # A request that arrives while the old process is being stopped waits for the new one.
        z = await f.sup.acquire("a")
        gone = z.release(forget=True)
        following = await f.sup.acquire("a")
        await gone
        assert (following.model_id, f.sup.snapshot()["models"][0]["state"]) == ("a", "ready")


@in_loop
async def test_a_bad_budget_or_model_list_is_refused(tmp_path: Path) -> None:
    good = {"model_id": "a", "required_bytes": 1, "weights_sha256": "0" * 64}
    for models, budget, code in (([good], 0, "insufficient_memory"), ([good, good], 9, "invalid_request"), ([{**good, "required_bytes": True}], 9, "invalid_request"), ([{**good, "weights_sha256": None}], 9, "invalid_request")):
        with pytest.raises(InferenceError) as e:
            create_supervisor(models=models, budget_bytes=budget)
        assert e.value.code == code
