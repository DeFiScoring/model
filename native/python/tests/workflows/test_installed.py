"""The installed programs together: `dsi-intelligence` as a process, `dsi-anomaly` and `dsi-authority` in Rust, and with
DSI_ENGINEERING_BIN an index from the Go program. Only the model is a stand-in: a local server that answers from the prompt."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import BIN, now_ms
from approvals.test_sessions import WHO, Rust
from conftest import Repo
from inference.inference_support import fake_server, say, sse
from workflows.workflow_support import ANOMALY, MINUTE, Case, Json, StandIn, good_model, rust

from dsi_intelligence.approvals.worker import pin_of
from dsi_intelligence.assistant.backend import create_backend

PROGRAM = Path(sys.executable).with_name("dsi-intelligence")
calculators = [
    pytest.param(StandIn, id="stand-in"), pytest.param(rust, id="rust", marks=pytest.mark.skipif(not ANOMALY, reason="set DSI_ANOMALY_BIN to the built dsi-anomaly"))]


@pytest.fixture(params=calculators)
def case(request: pytest.FixtureRequest, repo: Repo, tmp_path: Path) -> Case:
    return Case(repo, tmp_path, request.param, now=now_ms() // MINUTE * MINUTE)


def env(case: Case) -> dict[str, str]:
    # Nothing here is Node, and no PATH leads to it.
    return {"DSI_HOME": str(case.home), "DSI_WEBSITE_REPO": str(case.repo.dir), "PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}


async def program(case: Case, *argv: str, stop: Any = None) -> tuple[int, str, str]:
    child = await asyncio.create_subprocess_exec(
        str(PROGRAM), "workflow", *argv, env=env(case), cwd="/", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if stop:
        # A program that ends before it asks the model must fail the test and not hold it.
        await asyncio.wait_for(stop(), 60)
        child.terminate()
    out, err = await asyncio.wait_for(child.communicate(), 60)
    assert child.returncode is not None
    return child.returncode, out.decode(), err.decode()


def with_server(case: Case, *more: str, office: Any = None, stop: bool = False, **over: Any) -> tuple[Json, int]:
    """Runs the program against a local model server. Returns its report and how often the model was asked."""

    async def go() -> tuple[tuple[int, str, str], int]:
        asked = asyncio.Event()

        def reply(r: Any, res: Any) -> None:
            asked.set()
            if not stop:
                text, size = good_model({"messages": r.body["messages"]}), len(json.dumps(r.body["messages"]))
                # The gateway refuses a server whose counts are too low for the text.
                sse(res, say(text, model=r.body["model"], usage={"prompt_tokens": size // 3, "completion_tokens": len(text) // 3}))

        async with fake_server(case.base, reply) as s:
            config = {**json.loads(case.backend.read_text()), "endpoint": s.endpoint}
            case.backend.write_text(json.dumps(config))
            if office:
                backend = create_backend(config)
                assert backend is not None
                office.places["tools"].write_text(json.dumps(pin_of(backend.tool)))
                backend.close()
            done = await program(case, *case.written(**over), "--backend", str(case.backend), *more, stop=asked.wait if stop else None)
            return done, sum(r.url != "/health" and r.method == "POST" for r in s.seen)

    (code, out, err), calls = asyncio.run(go())
    assert out, err
    return case.read(code, out, err), calls


def test_the_installed_programs_answer_and_repeat_the_answer(case: Case) -> None:
    r, calls = with_server(case)
    report = r["report"]
    assert (r["code"], report["status"], calls, r["err"]) == (0, "answered", 1, ""), report["reason"]
    assert [c["support"] for c in report["answer"]["claims"]] == ["needs_review"] * 2
    replay = ("replay", r["bundle"], "--calculator", str(case.tool.program), "--knowledge", str(case.knowledge))
    # The server is gone, so nothing asks a model again.
    assert asyncio.run(program(case, *replay)) == (0, f"same report\nbundle {r['bundle']}\n", "")
    assert asyncio.run(program(case, "verify", r["bundle"]))[0] == 0


def test_the_termination_of_the_program_ends_the_run_in_a_report(case: Case) -> None:
    r, calls = with_server(case, stop=True)
    assert (r["code"], r["report"]["status"], r["report"]["reason"], calls) == (1, "cancelled", "cancelled", 1)
    assert r["report"]["steps"][3]["status"] == "cancelled" and r["report"]["calculation"]


def test_a_failure_prints_no_private_place(case: Case) -> None:
    argv = [x if x != str(case.knowledge) else str(case.base / "missing.json") for x in case.written()]
    code, out, err = asyncio.run(program(case, *argv))
    assert code != 0 and str(case.base) not in out + err


@pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority")
def test_internal_research_needs_the_rust_authority(repo: Repo, tmp_path: Path) -> None:
    make = rust if ANOMALY else StandIn
    case = Case(repo, tmp_path, make, access="programme-internal", now=now_ms() // MINUTE * MINUTE)
    r, calls = with_server(case, specialist="repository-analyst")
    assert (r["code"], r["report"]["reason"], calls) == (3, "inference_policy_denied", 0)
    root = tmp_path / "office"
    root.mkdir()
    office = Rust(root)
    # The answer has to fit the role of the session.
    r, calls = with_server(case, "--authority", str(office.file()), office=office, specialist="repository-analyst")
    assert (r["report"]["status"], calls, r["err"]) == ("answered", 1, "")
    r, calls = with_server(case, "--authority", str(office.file(sessions=[{**WHO, "task_id": "task.other", "session": office.token}])), office=office, specialist="repository-analyst")
    assert (r["report"]["status"], calls, r["err"]) == ("refused", 0, "authority: session_mismatch\n")
    office.halt()
    r, calls = with_server(case, "--authority", str(office.file()), office=office, specialist="repository-analyst")
    assert (r["report"]["status"], calls) == ("refused", 0) and r["err"].startswith("authority: ")
    assert office.token not in json.dumps(r, default=str) and os.environ.get("DSI_HOME") != str(case.home)
