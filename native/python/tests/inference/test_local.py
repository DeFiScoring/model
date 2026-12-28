from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest
from inference.inference_support import code_of, fake_server, in_loop, until
from samples import sample

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.core.contracts import problems
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference import sidecar
from dsi_intelligence.inference._gate import import_gate, review_subject
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.preflight import preflight, resolve_inside, smoke_receipt
from dsi_intelligence.inference.sidecar import resolve_model, sidecar_args, sidecar_env, start_sidecar
from dsi_intelligence.inference.structured import schema_problems, validate_against
from dsi_intelligence.inference.upstream import ENTRY_POINTS, approved_files, load_upstream

COMPAT = Path(__file__).resolve().parents[4] / "compat"


def test_website_modules_pass_the_gate_only_when_every_imported_file_is_approved(repo: Any) -> None:
    main, dep = ENTRY_POINTS["runtime"], "tools/intel/runtime/dep.mjs"
    src = {main: 'import { a } from "./dep.mjs";\nexport const value = a + 1;\n', dep: "export const a = 1;\n"}
    repo.commit(src)
    artifacts = {p: {"presence": "present", "sha256": sha256(x), "blob": repo.git("rev-parse", f"HEAD:{p}")} for p, x in src.items()}

    def approve(p: str) -> dict[str, Any]:
        subject = {"kind": "contract", "digest": digest(review_subject(p, artifacts[p]["sha256"], "cleared"))}
        return {"path": p, "sha256": artifacts[p]["sha256"], "licence": "cleared", "decision": sample("decision", subject=subject)}

    o: dict[str, Any] = {"repo": repo.dir, "lock": {"artifacts": artifacts}, "at": "2026-01-02T00:00:00Z", "drifted_paths": []}

    def code(names: tuple[str, ...] = ("runtime",), **more: Any) -> str:
        return asyncio.run(code_of(load_upstream(names, **{**o, **more})))

    both = {"reviews": [approve(main), approve(dep)]}
    assert code(reviews={"reviews": []}) == "upstream_import_refused"
    assert code(reviews={"reviews": [approve(main)]}) == "upstream_import_refused"
    assert approved_files(["runtime"], **o, reviews=both) == {p: x.encode() for p, x in src.items()}
    # JavaScript does not run here, so even approved modules end in a refusal.
    assert code(reviews=both) == "upstream_is_javascript"
    assert code(reviews=both, repo=None) == "website_clone_required"
    assert code(("nothing",), reviews=both) == "unknown_entry_point"
    assert code(reviews=both, drifted_paths=[dep]) == "upstream_import_refused"
    assert code(reviews=both, drifted_paths=None) == "upstream_import_refused", "nobody compared the revisions"
    changed = {p: {**a, "blob": artifacts[main]["blob"]} for p, a in artifacts.items()}
    assert code(reviews=both, lock={"artifacts": changed}) == "upstream_bytes_changed"


def test_the_committed_lock_and_reviews_refuse_both_website_entry_points_today() -> None:
    lock, reviews = (json.loads((COMPAT / f).read_text("utf-8")) for f in ("website.lock.json", "reviews.v1.json"))
    for p in ENTRY_POINTS.values():
        assert import_gate(lock, reviews, p, at="2026-12-24T00:00:00Z") == {"path": p, "allowed": False, "reason": "review_missing"}


def test_a_schema_keyword_that_is_not_enforced_is_refused() -> None:
    assert schema_problems({"type": "object", "properties": {"a": {"type": "string", "maxLength": 3}}}) == []
    for bad in ({"type": "string", "pattern": "a"}, {"type": "date"}, []):
        assert len(schema_problems(bad)) == 1
    assert validate_against({"a": ["x", 1]}, {"properties": {"a": {"items": {"type": "string"}}}}) == ["$.a[1]: expected string"]
    assert validate_against(1.5, {"type": "integer"}) == ["$: expected integer"]
    assert [validate_against("😀😀", {"maxLength": 2}), validate_against("😀", {"minLength": 2})] == [[], ["$: minLength"]], "characters are counted"
    assert validate_against("__proto__", {"enum": ["a"]}) == ["$: enum"]
    assert validate_against(True, {"enum": [1]}) == ["$: enum"], "true is not 1"
    assert validate_against(True, {"type": "integer"}) == ["$: expected integer"]


def test_model_files_stay_inside_their_root(tmp_path: Path) -> None:
    root, out = tmp_path / "root", tmp_path / "out"
    root.mkdir()
    out.mkdir()
    (root / "m.gguf").write_text("w")
    (out / "x").write_text("w")
    (root / "link.gguf").symlink_to(out / "x")
    (root / "dir").symlink_to(out)
    assert resolve_inside(root, "m.gguf")
    for bad in ("../x", "/etc/passwd", "link.gguf", "none", ".", 3, None, "", "dir/x", "..\\x", "m.gguf\0", "../root/m.gguf"):
        assert resolve_inside(root, bad) is None, bad
    (root / "mlx").mkdir()
    assert resolve_model(root, "mlx", "mlx-lm") == str(root / "mlx") and resolve_model(root, "mlx", "llama.cpp") is None
    for bad in ("dir", ".", "", "../out", str(out), "mlx/..", "none", None, "mlx\0"):
        assert resolve_model(root, bad, "mlx-lm") is None, bad


@in_loop
async def test_preflight_finds_a_wrong_file_build_template_or_context_and_never_qualifies(tmp_path: Path) -> None:
    file = tmp_path / "m.gguf"
    file.write_text("weights")
    props = {"build_info": "b1", "model_path": str(file), "chat_template": "T", "default_generation_settings": {"n_ctx": 2048}, "total_slots": 1}
    now: list[Any] = [props]
    expected = {
        "model_id": "tiny", "files": [{"path": "m.gguf", "size_bytes": 7, "sha256": sha256("weights")}], "runtime": {"build": "b1"},
        "runtime_binary": {"path": str(file), "sha256": sha256("weights")}, "template_sha256": sha256("T"), "context_tokens": 2048, "parallel": 1,
        "required_bytes": 10,
    }
    async with fake_server(tmp_path, lambda _r, res: res.end(json.dumps(now[0]))) as s:
        async def run(e: dict[str, Any] | None = None, **o: Any) -> dict[str, Any]:
            return await preflight(**{
                "dialect": "llama.cpp", "endpoint": s.endpoint, "model_root": tmp_path, "expected": {**expected, **(e or {})}, "budget_bytes": 100, **o,
            })

        good = await run()
        assert (good["identity"], good["usable"], good["qualification"]) == ("verified", True, "unqualified")
        for patch, name in (
            ({"build_info": "b2"}, "runtime_build"), ({"chat_template": "U"}, "chat_template"),
            ({"default_generation_settings": {"n_ctx": 1024}}, "context_size"), ({"model_path": "/etc/hostname"}, "served_weights"), ({"total_slots": 4}, "parallel_slots"),
        ):
            now[0] = {**props, **patch}
            r = await run()
            assert (r["failed"], r["usable"], r["identity"]) == ([name], False, "mismatch")
        now[0] = props
        assert (await run(budget_bytes=5))["failed"] == ["memory_budget"]
        assert (await run(budget_bytes=None))["unknown"] == ["memory_budget"]
        assert (await run({"files": [{"path": "m.gguf", "size_bytes": 7, "sha256": sha256("other")}]}))["failed"] == ["weights_digest"]
        # Nothing expected and nothing reported is not a match.
        now[0] = {"build_info": "b1", "model_path": str(file), "chat_template": "T"}
        gaps = await run({"context_tokens": None, "parallel": None, "runtime_binary": {"path": "/no/such/binary", "sha256": None}, "template_sha256": "T"})
        assert gaps["identity"] == "incomplete"
        assert sorted(gaps["unknown"]) == ["chat_template", "context_size", "parallel_slots", "runtime_binary"]
        # An answer that is no object describes nothing.
        now[0] = [1]
        assert (await run())["usable"] is False
        now[0] = props
        vllm = await run(dialect="vllm")
        assert (vllm["usable"], vllm["identity"]) == (True, "incomplete")
        assert (await run(endpoint="unix:/nonexistent/x.sock"))["usable"] is False
    receipt = sample("receipt")
    ctx = {
        "id": "receipt.smoke", "task_id": "task.smoke", "repo": "example/synthetic", "base_sha": "a" * 40,
        **{k: receipt[k] for k in ("author", "verifier", "environment")}, "started_at": "2026-01-01T00:00:00Z", "finished_at": "2026-01-01T00:00:01Z",
    }
    assert smoke_receipt(good, **ctx)["result"] == "passed"
    assert smoke_receipt(vllm, **ctx)["result"] == "incomplete"
    assert problems("receipt", smoke_receipt(vllm, **ctx)) == []


ARGS = {"dialect": "llama.cpp", "model_path": "/m/x", "port": 9000, "alias": "t", "context_tokens": 1}


def test_the_arguments_and_environment_of_a_sidecar_keep_it_offline_and_on_loopback() -> None:
    a = sidecar_args(**{**ARGS, "model_path": "/m/x.gguf", "context_tokens": 8192, "parallel": 2, "extra": ["--threads=4", "--reranking", "--ubatch-size=2048"]})

    def after(name: str) -> str:
        return a[a.index(name) + 1]

    # Without --cache-ram 0 the server keeps gigabytes of earlier prompts outside the reservation.
    assert [after(x) for x in ("--host", "--ctx-size", "--cache-ram", "--batch-size", "--fit", "--threads", "--ubatch-size")] == ["127.0.0.1", "16384", "0", "512", "off", "4", "2048"]
    assert "--offline" in a
    assert "--port" not in sidecar_args(dialect="llama.cpp", model_path="/m/x", socket="/s/a.sock", alias="t", context_tokens=1)
    for bad in (
        {"extra": ["--host=0.0.0.0"]}, {"extra": ["--threads=4 --host x"]}, {"model_path": "org/model"}, {"dialect": "vllm"}, {"port": 80},
        {"prompt_cache_mb": -1}, {"batch_tokens": 10**9}, {"extra": ["--cache-ram=8192"]}, {"extra": ["--threads=4\n"]}, {"port": True}, {"socket": "/s/a.sock\n"},
    ):
        with pytest.raises(DsiError) as e:
            sidecar_args(**{**ARGS, **bad})
        assert e.value.code == "invalid_request", bad
    env = sidecar_env({"PATH": "/bin", "HF_TOKEN": "x", "HTTPS_PROXY": "y", "LD_PRELOAD": "z", "PYTHONPATH": "w"})
    assert env["HF_HUB_OFFLINE"] == "1" and not {"HF_TOKEN", "HTTPS_PROXY", "LD_PRELOAD", "PYTHONPATH"} & set(env)


# A stand-in server. MODE: ok answers /health, hang accepts and never answers, stubborn also ignores a request to end.
# orphan and stubborn start a worker that ignores a request to end.
SERVER = """\
#!{python} -I
import os, signal, socket, sys
here = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(here, "pid"), "w").write(str(os.getpid()))
open(os.path.join(here, "seen"), "w").write(repr((sys.argv[1:], sorted(os.environ))))
mode = {mode!r}
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode in ("stubborn", "orphan") and os.fork() == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    open(os.path.join(here, "worker"), "w").write(str(os.getpid()))
    while True:
        signal.pause()
s = socket.socket(socket.AF_UNIX)
s.bind(sys.argv[sys.argv.index("--host") + 1])
s.listen(16)
print("ready", flush=True)
kept = []
while True:
    c, _ = s.accept()
    if mode == "hang":
        kept.append(c)
        continue
    c.recv(65536)
    c.sendall(b"HTTP/1.1 200 OK\\r\\nContent-Length: 2\\r\\n\\r\\n{{}}")
    c.close()
"""


def program(root: Path, mode: str) -> dict[str, Any]:
    text = SERVER.format(python=os.path.realpath(sys.executable), mode=mode)
    file = root / mode
    file.write_text(text)
    file.chmod(0o700)
    (root / "m").write_text("w")
    return {
        "dialect": "llama.cpp", "binary": str(file), "binary_sha256": sha256(text), "model_root": str(root), "model_file": "m", "socket": str(root / "s.sock"),
        "alias": "t", "context_tokens": 1,
    }


def gone(pid: int) -> bool:
    """A dead process that its new parent has not collected yet is gone too."""
    try:
        os.kill(pid, 0)
        return sys.platform == "linux" and Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] in "ZX"
    except (ProcessLookupError, FileNotFoundError):
        return True


async def worker_of(root: Path) -> int:
    await until(lambda: (root / "worker").exists() and (root / "worker").read_text() != "")
    return int((root / "worker").read_text())


@in_loop
async def test_a_sidecar_is_started_only_from_the_expected_binary(tmp_path: Path) -> None:
    base = program(tmp_path, "hang")
    assert await code_of(start_sidecar(**{**base, "binary_sha256": "0" * 64})) == "backend_identity_mismatch"
    exits = "#!/bin/sh\nexit 3\n"
    (tmp_path / "bin").write_text(exits)
    (tmp_path / "bin").chmod(0o700)
    assert await code_of(start_sidecar(**{**base, "binary": str(tmp_path / "bin"), "binary_sha256": sha256(exits)})) == "backend_unavailable"
    # A bare name would be hashed here and then looked up in PATH.
    for binary in ("sh", "./sh"):
        assert await code_of(start_sidecar(**{**base, "binary": binary, "binary_sha256": sha256(Path("/bin/sh").read_bytes())})) == "backend_identity_mismatch"
    assert not (tmp_path / "pid").exists()
    assert await code_of(start_sidecar(**base, startup_ms=600)) == "timeout"
    assert gone(int((tmp_path / "pid").read_text())), "a server that never became ready is stopped"


@in_loop
async def test_a_sidecar_starts_answers_and_stops_with_a_small_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_TOKEN", "canary")
    base, log = program(tmp_path, "ok"), []
    server = await start_sidecar(**base, on_log=log.append)
    assert server.endpoint == f"unix:{base['socket']}" and server.exited() is None and server.cold_load_ms > 0
    await until(lambda: b"ready" in b"".join(log))
    assert "SECRET_TOKEN" not in (tmp_path / "seen").read_text()
    assert await code_of(start_sidecar(**base)) == "backend_error", "another server already answers there"
    assert await server.stop() == {"code": None, "signal": "SIGTERM"}
    assert gone(server.pid) and (await server.exit) == server.exited()
    # The socket file that the stopped server left behind does not block the next one.
    assert Path(base["socket"]).is_socket()
    again = await start_sidecar(**base)
    os.kill(again.pid, 9)
    assert await asyncio.wait_for(again.exit, 5) == {"code": None, "signal": "SIGKILL"}


@in_loop
async def test_a_server_that_ignores_the_request_to_end_is_killed(tmp_path: Path) -> None:
    server = await start_sidecar(**program(tmp_path, "stubborn"))
    worker = await worker_of(tmp_path)
    assert (await server.stop(grace_ms=50))["signal"] == "SIGKILL"
    assert gone(server.pid) and gone(worker)


@in_loop
async def test_the_end_of_a_server_is_the_end_of_its_workers(tmp_path: Path) -> None:
    for end in ("asked", "crashed"):
        server = await start_sidecar(**program(tmp_path, "orphan"))
        worker = await worker_of(tmp_path)
        assert os.getpgid(worker) == server.pid != os.getpgid(0)
        if end == "crashed":
            os.kill(server.pid, 9)
            await asyncio.wait_for(server.exit, 5)
        else:
            assert (await asyncio.wait_for(server.stop(), 5))["signal"] == "SIGTERM"
        assert gone(worker), end
        (tmp_path / "worker").unlink()


@pytest.mark.parametrize(("mode", "ready"), [("orphan", "worker"), ("hang", "pid")], ids=["after the start", "during the start"])
def test_a_server_ends_when_its_owner_is_killed_outright(tmp_path: Path, mode: str, ready: str) -> None:
    code = "import asyncio, json, sys\nfrom dsi_intelligence.inference.sidecar import start_sidecar\nasync def main():\n    await start_sidecar(**json.loads(sys.argv[1]))\n    await asyncio.sleep(60)\nasyncio.run(main())"
    owner = subprocess.Popen([sys.executable, "-c", code, json.dumps(program(tmp_path, mode))])
    left = time.monotonic() + 20
    while not ((f := tmp_path / ready).exists() and f.read_text()) and time.monotonic() < left:
        time.sleep(0.01)
    owner.kill()  # SIGKILL: no code of the owner runs after this
    owner.wait()
    pids = [int((tmp_path / name).read_text()) for name in {"pid", ready}]
    while not all(map(gone, pids)) and time.monotonic() < left:
        time.sleep(0.01)
    left_over = [pid for pid in pids if not gone(pid)]
    for pid in left_over:
        os.kill(pid, 9)
    assert left_over == []


@in_loop
async def test_a_guard_ends_with_its_server_and_kills_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    guards, real = [], sidecar._start_guard
    monkeypatch.setattr(sidecar, "_start_guard", lambda: guards.append(real()) or guards[-1])
    server = await start_sidecar(**program(tmp_path, "ok"))
    assert guards[0].poll() is None and os.getpgid(guards[0].pid) not in (os.getpgid(0), server.pid)
    guards[0].kill()  # a lost guard does not disturb the normal end
    assert (await asyncio.wait_for(server.stop(), 5))["signal"] == "SIGTERM"
    with pytest.raises(InferenceError):
        await start_sidecar(**{**program(tmp_path, "ok"), "binary": str(tmp_path / "m"), "binary_sha256": sha256("w")})
    assert [g.poll() for g in guards] == [-9, 0]

    def none() -> None:
        raise OSError

    monkeypatch.setattr(sidecar, "_start_guard", none)
    (tmp_path / "pid").unlink()
    with pytest.raises(InferenceError) as e:
        await start_sidecar(**program(tmp_path, "ok"))
    assert e.value.code == "backend_unavailable" and not (tmp_path / "pid").exists(), "no server without a guard"


@in_loop
async def test_the_guard_hears_that_a_group_has_ended_because_its_number_is_free_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    heard = tmp_path / "heard"
    with heard.open("wb") as f:
        monkeypatch.setattr(sidecar, "_start_guard", lambda: subprocess.Popen(["/bin/cat"], stdin=subprocess.PIPE, stdout=f, bufsize=0))
        server = await start_sidecar(**program(tmp_path, "ok"))
        await until(lambda: heard.read_bytes() != b"")
        assert heard.read_bytes() == b"%d\n" % server.pid
        await server.stop()
    assert heard.read_bytes() == b"%d\n." % server.pid


def test_the_guard_leaves_a_group_alone_that_has_ended() -> None:
    for said, alive in ((b"%d\n.", True), (b"%d\n", False), (b"%d", True)):
        other = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        guard = sidecar._start_guard()
        guard.communicate(said % other.pid, timeout=10)
        try:
            assert (other.poll() is None) is alive if alive else other.wait(5) == -9
        finally:
            other.kill()
            other.wait()


@in_loop
async def test_the_end_is_not_told_while_a_worker_still_holds_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held = [True]
    monkeypatch.setattr(sidecar, "_uses_memory", lambda _: held[0])
    server = await start_sidecar(**program(tmp_path, "ok"))
    work = asyncio.ensure_future(server.stop(grace_ms=0))
    await until(lambda: gone(server.pid))
    await asyncio.sleep(0.05)
    assert not work.done() and server.exited() is None
    held[0] = False
    assert (await asyncio.wait_for(work, 5))["code"] is None


@in_loop
async def test_a_start_that_is_cancelled_leaves_no_process(tmp_path: Path) -> None:
    work = asyncio.ensure_future(start_sidecar(**program(tmp_path, "hang")))
    await until(lambda: (tmp_path / "pid").exists() and (tmp_path / "pid").read_text() != "")
    pid = int((tmp_path / "pid").read_text())
    work.cancel()
    with pytest.raises(asyncio.CancelledError):
        await work
    assert gone(pid)


def test_a_server_does_not_outlive_a_process_that_ends_with_an_error(tmp_path: Path) -> None:
    code = textwrap.dedent(f"""
        import asyncio
        from dsi_intelligence.inference.sidecar import start_sidecar
        async def go():
            await start_sidecar(**{program(tmp_path, "ok")!r})
            raise RuntimeError("x")
        asyncio.run(go())
    """)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20, cwd=Path(__file__).parents[2])
    assert r.returncode == 1 and "RuntimeError: x" in r.stderr
    pid = int((tmp_path / "pid").read_text())
    end = time.monotonic() + 2
    while not gone(pid) and time.monotonic() < end:
        time.sleep(0.02)
    assert gone(pid)
