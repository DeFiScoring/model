"""Whole trials with a stand-in server as a real process. They prove the order, the limits and the clean-up, and nothing about a model."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import BIN
from inference.trials.trial_support import Bench
from model_registry.registry_support import file_of, gguf

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference.trials import machine, trial
from dsi_intelligence.inference.trials.load import CASES, PROMPTS
from dsi_intelligence.inference.trials.receipt import check_receipt
from dsi_intelligence.model_registry.decisions import evidence_problem
from dsi_intelligence.telemetry.kill_switch import set_switch

rust = pytest.param(True, id="rust", marks=pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority"))


@pytest.mark.parametrize("real_sessions", [pytest.param(False, id="stand-in"), rust])
def test_a_trial_measures_both_arms_with_the_same_requests(tmp_path: Path, real_sessions: bool) -> None:
    b = Bench(tmp_path, rust=real_sessions)
    r = b.run()
    assert (r["result"], r["reasons"], r["identity"], r["authority_refusals"]) == ("completed", [], "verified", [])
    assert all(c["state"] == "pass" for c in r["preflight"]) and r["cold_load_ms"] >= 0
    for arm in r["arms"].values():
        assert [x["at_once"] for x in arm["loads"]] == [2, 4]
        assert [x["structured"] for x in arm["loads"]] == [{"asked": 8, "valid": 8, "right": 8}] * 2
        assert all(x["results"] == {"ok": 8} and x["cases_with_one_answer"] == x["cases"] == 4 and x["total_ms"]["n"] == 8 for x in arm["loads"])
        assert arm["cancellation"]["code"] == "cancelled"
    candidate = r["arms"]["candidate"]
    assert candidate["loads"][0]["ttft_ms"]["p50"] > 0 and candidate["loads"][0]["output_tokens_per_second"] > 0
    assert 0 < r["memory"]["after_load_bytes"] <= r["memory"]["peak_bytes"] < r["memory"]["reserved_bytes"]
    assert len(b.lines("asked")) == 1 + 8 + 8 + 1, "every request went to the server once"
    assert (r["cost"]["per_accepted_status"], r["cost"]["per_accepted_micros"], r["cost"]["accepted"]) == ("unknown", None, 0)
    # A receipt of a stand-in supports nothing.
    assert evidence_problem(b.shelf.qualification(evidence=[digest(r)]), [r]) == "evidence_wrong_form"
    assert evidence_problem(b.shelf.qualification(evidence=[digest({**r, "synthetic": False})]), [{**r, "synthetic": False}]) == "evidence_wrong_form"


@pytest.mark.parametrize(("mode", "o", "why"), [
    ("crash", {}, ["server_ended"]), ("hang", {"request_ms": 150}, ["no_usable_answer"]), ("prose", {}, ["no_usable_answer"]),
    ("other-build", {}, ["backend_identity_mismatch"]), ("never-ready", {"startup_ms": 400}, ["timeout"]), ("hang", {"total_ms": 700}, ["trial_timeout"]),
])
def test_every_failure_ends_with_its_reason_and_without_a_process(tmp_path: Path, mode: str, o: dict[str, Any], why: list[str]) -> None:
    b = Bench(tmp_path, mode=mode)
    r = b.run(**o)
    assert (r["result"], r["reasons"]) == ("failed", why)
    assert len(b.lines("pids")) == 1
    if mode == "other-build":
        assert b.lines("asked") == [] and r["identity"] == "mismatch", "no prompt goes to a server that is not the pinned one"


def test_a_server_that_grows_over_its_reservation_is_stopped_while_it_works(tmp_path: Path) -> None:
    r = Bench(tmp_path, mode="grow").run(repeats=200)
    assert (r["result"], r["reasons"]) == ("failed", ["reservation_exceeded"])
    assert r["memory"]["peak_bytes"] > r["memory"]["reserved_bytes"]


def test_a_worker_of_the_server_ends_with_it(tmp_path: Path) -> None:
    b = Bench(tmp_path, mode="worker")
    assert b.run()["result"] == "completed" and len(b.lines("pids")) == 2


def test_the_operator_can_stop_a_trial_in_every_phase(tmp_path: Path) -> None:
    for phase, mode, when in (
        ("control", "ok", lambda b: True), ("load", "never-ready", lambda b: b.lines("pids")), ("answer", "ok", lambda b: len(b.lines("asked")) > 3),
        ("queue", "hang-at-double-load", lambda b: len(b.lines("asked")) == 11), ("long", "ok", lambda b: any(x.startswith("Count") for x in b.lines("asked"))),
    ):
        b = Bench(tmp_path / phase, mode=mode)
        t0 = time.monotonic()
        r = b.run(stop_when=lambda b=b, when=when: when(b))
        assert (r["result"], r["reasons"]) == ("cancelled", ["cancelled_by_operator"]), phase
        assert time.monotonic() - t0 < 20, phase
        if phase == "queue":
            assert r["arms"]["candidate"]["loads"][1]["results"] == {"cancelled": 4}, "two at work and two waiting"


@pytest.mark.parametrize("real_sessions", [pytest.param(False, id="stand-in"), rust])
def test_an_authority_that_stops_ends_the_trial(tmp_path: Path, real_sessions: bool) -> None:
    b = Bench(tmp_path, rust=real_sessions)

    def halt() -> None:
        while len(b.lines("asked")) < 3:
            time.sleep(0.005)
        b.office.halt()

    threading.Thread(target=halt, daemon=True).start()
    r = b.run(repeats=300)
    assert (r["result"], r["reasons"]) == ("failed", ["authority_refused"])
    assert "halted" in r["authority_refusals"] and len(b.lines("asked")) < 100


def test_a_backend_that_the_authority_has_not_pinned_gets_no_prompt(tmp_path: Path) -> None:
    b = Bench(tmp_path)
    b.office.pin({})
    r = b.run()
    assert (r["result"], r["reasons"], r["authority_refusals"], b.lines("asked")) == ("failed", ["authority_refused"], ["tool_unpinned"], [])


def test_the_switch_for_models_stops_a_trial(tmp_path: Path) -> None:
    b, switch = Bench(tmp_path), tmp_path / "switch"
    r = b.run(switch_file=switch)
    assert (r["result"], r["reasons"]) == ("blocked", ["kill_switch"])
    set_switch(switch, "enabled")

    def stop() -> None:
        while len(b.lines("asked")) < 3:
            time.sleep(0.005)
        set_switch(switch, "stopped")

    threading.Thread(target=stop, daemon=True).start()
    r = b.run(switch_file=switch, repeats=300)
    assert (r["result"], r["reasons"]) == ("failed", ["kill_switch"])


def test_a_blocked_trial_names_every_reason_and_starts_nothing(tmp_path: Path) -> None:
    def blocked(change: Any = None, **o: Any) -> list[str]:
        base = tmp_path / f"b{len(list(tmp_path.iterdir()))}"
        b = Bench(base)
        if change is not None:
            change(b)
        r = b.run(**o)
        assert r["result"] == "blocked" and b.lines("pids") == [] and r["arms"] == {"control": None, "candidate": None}
        return r["reasons"]

    def profile(**serving: Any) -> Any:
        def change(b: Bench) -> None:
            b.shelf.profile["serving"] |= serving
            b.admit()

        return change

    def adapter(b: Bench) -> None:
        away = b.shelf.base / "adapter"
        d = {
            "schema": "dsi.model-adapter.v1", "id": "lora", "synthetic": True, "weights": b.shelf.profile["weights"], "files": [file_of(away, "a.gguf", b"x")],
            "licence": b.shelf.weights["licence"],
        }
        old = b.shelf.places
        b.shelf.adapters, b.shelf.profile["adapter"] = [d], digest(d)
        b.shelf.places = lambda: {**old(), digest(d): str(away)}  # type: ignore[method-assign]
        b.admit()

    assert blocked(lambda b: b.shelf.admissions.clear()) == ["not_admitted"]
    assert blocked(lambda b: b.world.halt()) == ["halted"]
    assert blocked(lambda b: (b.shelf.models / "tiny/tiny.gguf").write_bytes(b"x")) == ["weights:size_differs"]
    assert blocked(lambda b: (b.shelf.server / "llama-server").chmod(0o777)) == ["runtime:writable_by_others"]
    assert blocked(budget_bytes=10**8) == ["memory_over_budget"]
    assert blocked(profile(memory_bytes=2**50), budget_bytes=2**50) == ["memory_not_free"]
    assert blocked(profile(max_output_tokens=50)) == ["output_limit_too_small"]
    assert blocked(adapter) == ["adapter_cannot_be_loaded"]
    assert blocked(sessions=None) == ["session_missing"]
    assert blocked(role="defi-researcher") == ["session_missing"]
    assert blocked(system="Sort.") == ["prompt_not_in_profile"]

    def prompt(b: Bench) -> None:
        b.shelf.profile["prompt"] = digest(b.shelf.prompt)
        b.admit()

    assert blocked(prompt) == ["prompt_text_missing"] and blocked(prompt, system="Sort!") == ["prompt_text_differs"]


def test_the_prompt_of_the_profile_is_the_system_message(tmp_path: Path) -> None:
    b = Bench(tmp_path)
    b.shelf.profile["prompt"] = digest(b.shelf.prompt)
    b.admit()
    assert b.run(system="Sort.")["result"] == "completed"


def test_a_server_that_does_not_say_what_it_is_can_be_measured_but_never_qualifies(tmp_path: Path) -> None:
    r = Bench(tmp_path / "a", dialect="mlx-lm").run()
    assert (r["result"], r["reasons"], r["identity"], r["arms"]["candidate"]) == ("failed", ["identity_incomplete"], "incomplete", None)
    b = Bench(tmp_path / "b", dialect="mlx-lm")
    r = b.run(allow_incomplete=True)
    assert (r["result"], r["identity"]) == ("completed", "incomplete")
    r["synthetic"] = False
    assert evidence_problem(b.shelf.qualification(evidence=[digest(r)]), [r]) == "evidence_wrong_form"
    assert Bench(tmp_path / "c", dialect="vllm").run()["reasons"] == ["runtime_cannot_be_started"]


@pytest.mark.parametrize("name", ["server/llama-server", "models/tiny/tiny.gguf"])
def test_files_that_change_between_the_check_and_the_start_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    b, real = Bench(tmp_path), trial.control_arm

    async def meanwhile(*a: Any) -> Any:
        (b.shelf.base / name).write_bytes(b"#!/bin/sh\n")
        return await real(*a)

    monkeypatch.setattr(trial, "control_arm", meanwhile)
    r = b.run()
    assert (r["result"], r["reasons"], b.lines("pids")) == ("failed", ["backend_identity_mismatch"], [])


def test_the_reservation_must_cover_the_declared_weight_files(tmp_path: Path) -> None:
    b = Bench(tmp_path)
    b.shelf.profile["serving"]["memory_bytes"] = b.shelf.weights["files"][0]["size_bytes"] - 1
    b.admit()
    r = b.run()
    assert (r["result"], r["reasons"], b.lines("pids")) == ("blocked", ["reservation_below_weight_size"], [])


def test_unknown_host_memory_blocks_a_trial_even_with_an_operator_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b = Bench(tmp_path)
    with monkeypatch.context() as mp:
        mp.setattr(trial.machine, "free_memory", lambda: None)
        r = b.run()
    assert (r["result"], r["reasons"], b.lines("pids")) == ("blocked", ["host_memory_unknown"], [])


def test_no_process_starts_with_an_unlisted_gguf_shard(tmp_path: Path) -> None:
    b = Bench(tmp_path)
    b.shelf.weights["files"] = [file_of(b.shelf.models, "tiny/tiny-00001-of-00002.gguf", gguf(more={"split.count": 2}))]
    b.shelf.profile["weights"] = digest(b.shelf.weights)
    b.admit()
    r = b.run()
    assert "weights:gguf_shard_count_differs" in r["reasons"]
    assert r["result"] == "blocked" and b.lines("pids") == []


def test_admission_revoked_during_the_control_prevents_the_candidate_from_loading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b, real = Bench(tmp_path), trial.control_arm

    async def meanwhile(*args: Any) -> Any:
        result = await real(*args)
        b.world.revoke("actor", "owner-1")
        return result

    monkeypatch.setattr(trial, "control_arm", meanwhile)
    r = b.run()
    assert (r["result"], r["reasons"], b.lines("pids")) == ("blocked", ["reviewer_withdrawn"], [])
    assert r["arms"]["control"] is not None


def test_artifact_changed_after_backend_preflight_gets_no_candidate_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b, check = Bench(tmp_path), trial._Server.check

    async def meanwhile(server: trial._Server) -> Any:
        found = await check(server)
        (b.shelf.models / "tiny/tiny.gguf").write_bytes(gguf(tail=b"substituted"))
        return found

    monkeypatch.setattr(trial._Server, "check", meanwhile)
    r = b.run()
    assert (r["result"], r["reasons"], b.lines("asked")) == ("failed", ["weights:changed_since_verified"], [])
    assert len(b.lines("pids")) == 1 and r["cleanup"]["server_gone"]


def test_a_server_that_stays_is_never_called_erased(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b, real = Bench(tmp_path), machine.group_memory
    monkeypatch.setattr(trial.machine, "group_memory", lambda g: real(g) or 1)
    registry, m, sessions = b.open()
    r = asyncio.run(trial.run_trial(registry, m, trial.Settings(**b.settings), sessions=sessions))
    assert (r["result"], r["reasons"]) == ("failed", ["server_not_ended"])
    assert r["cleanup"] == {"server_started": True, "server_gone": False, "prompts_erased": False}


def test_the_figures_of_the_receipt_have_one_closed_form(tmp_path: Path) -> None:
    good = Bench(tmp_path).run()
    assert check_receipt(good) is good
    for change in (
        {"identity": None}, {"reasons": ["x"]}, {"result": "blocked", "reasons": ["x"]}, {"result": "failed"}, {"qualification": "qualified"}, {"path": "/x"},
        {"arms": {"control": None, "candidate": None}}, {"cleanup": {"server_started": True, "server_gone": False, "prompts_erased": True}},
        {"profile": None}, {"limitations": []},
    ):
        with pytest.raises(DsiError) as e:
            check_receipt({**good, **change})
        assert e.value.code == "invalid_trial_receipt", change


def test_the_memory_of_a_group_counts_every_process_in_it() -> None:
    assert machine.group_memory(os.getpgid(0)) > 5_000_000 and machine.group_memory(2**30) == 0
    assert machine.total_memory() > (machine.free_memory() or 0) >= 0


def test_the_fixed_prompts_do_not_change_by_accident() -> None:
    assert digest(PROMPTS)[:16] == "00700441e25451ca" and len(CASES) == 4


@pytest.mark.parametrize("real_sessions", [pytest.param(False, id="stand-in"), rust])
def test_revoking_the_selected_admission_at_launch_starts_no_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real_sessions: bool,
) -> None:
    bench = Bench(tmp_path, rust=real_sessions)
    selected = digest(bench.shelf.admissions[0]["statement"])
    invoke = trial._Server._start

    async def withdraw_at_launch(self: Any, **target: Any) -> Any:
        if real_sessions:
            bench.world.revoke("record-digest", selected)
        else:
            bench.world.revoke("actor", "owner-1")
        return await invoke(self, **target)

    monkeypatch.setattr(trial._Server, "_start", withdraw_at_launch)
    result = bench.run(total_ms=120_000)
    assert result["reasons"] == ["decision_revoked" if real_sessions else "reviewer_withdrawn"]
    assert result["arms"]["control"] is not None
    assert result["arms"]["candidate"] is None
    assert not result["cleanup"]["server_started"]
    assert bench.lines("pids") == []
