from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from telemetry.telemetry_support import BIG, GB, make, want

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.telemetry.command import run, switch_file
from dsi_intelligence.telemetry.economics import accepted_tasks
from dsi_intelligence.telemetry.kill_switch import read_switch, set_switch, watch_switch
from dsi_intelligence.telemetry.ledger import LedgerError, open_ledger


def test_two_requests_share_weights_but_each_adds_its_own_cache_and_pools_do_not_mix() -> None:
    m = make()
    assert m.reserve(**want("task.a", own_bytes=2 * GB))["ok"] is True
    assert m.reserve(**want("task.b", own_bytes=2 * GB))["ok"] is True
    assert m.snapshot()["pools"]["inference"]["used_bytes"] == 10 * GB
    assert m.reserve(**want("task.c", own_bytes=1))["reason"] == "pool_full"
    assert m.reserve(**want("task.d", pool="simulation", shared_bytes=0, own_bytes=2 * GB))["ok"] is True
    assert m.reserve(**want("task.e", pool="simulation", shared_bytes=0, own_bytes=1))["reason"] == "pool_full"
    assert m.reserve(**want("task.f", pool="constructor"))["reason"] == "unknown_pool"
    with pytest.raises(ValueError, match="machine"):
        make(pools={"inference": {"memory_bytes": GB}})


def test_a_size_that_is_not_a_whole_number_reserves_nothing() -> None:
    m = make()
    for bad in ({"tokens": float("nan")}, {"tokens": -1}, {"own_bytes": 1.5}, {"wall_ms": True}, {"shared_bytes": None}, {"steps": "1"}, {"attempt": -1}):
        assert m.reserve(**want("task.a", **bad))["code"] == "invalid_request", bad
    assert (m.snapshot()["run"], m.snapshot()["open"]) == ({"tokens": 0, "wall": 0, "steps": 0}, 0)


def test_a_second_completion_changes_nothing() -> None:
    m = make()
    r = m.reserve(**want("task.a"))["reservation_id"]
    assert m.settle(r, outcome="completed", tokens_in=10, tokens_out=5, wall_ms=20)["tokens_charged"] == 15
    assert m.settle(r, outcome="failed", tokens_in=99, tokens_out=99) == {"ok": True, "duplicate": True}
    assert m.settle("task.x:0", outcome="completed") == {"ok": False, "duplicate": False}
    assert m.snapshot()["run"]["tokens"] == 15
    assert m.release_memory(r) is False
    assert m.reserve(**want("task.a"))["code"] == "duplicate_attempt"


def test_a_dead_workers_reservation_is_closed_at_full_charge_after_a_restart(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    before = open_ledger(file=file)
    make(ledger=before, owner="run-1").reserve(**want("task.a"))
    before.close()
    after = open_ledger(file=file)
    m = make(ledger=after, owner="run-2")
    assert m.snapshot()["pools"]["inference"]["used_bytes"] == 7 * GB
    assert (m.recover(), m.recover()) == (["task.a:0"], [])
    assert m.snapshot()["pools"]["inference"]["used_bytes"] == 0
    assert m.snapshot()["run"]["tokens"] == 100
    assert next(e for e in after.events() if e["kind"] == "settle")["outcome"] == "orphaned"
    after.close()


def test_a_breach_is_recorded_survives_a_restart_and_blocks_only_its_scope() -> None:
    o = {"ledger": open_ledger(), "task_budget": {**BIG, "max_tokens": 150}, "run_budget": {**BIG, "max_steps": 3}}
    m = make(**o)
    m.reserve(**want("task.a", own_bytes=0))
    assert m.reserve(**want("task.a", attempt=1))["reason"] == "task_tokens_budget"
    assert make(**o).reserve(**want("task.a", attempt=2, tokens=1))["code"] == "budget_exceeded"
    assert m.reserve(**want("task.b", own_bytes=0))["ok"] is True
    r = m.reserve(**want("task.c", own_bytes=0))
    m.settle(r["reservation_id"], outcome="completed", tokens_in=1000, tokens_out=1000)
    assert m.snapshot()["breached"]["task.c"] == "task_actual_over_budget"
    assert m.reserve(**want("task.d", own_bytes=0))["reason"] == "run_steps_budget"
    assert m.reserve(**want("task.e", own_bytes=0, tokens=1))["reason"] == "run_steps_budget"


def test_a_halt_reaches_listeners_and_needs_a_named_person_to_resume() -> None:
    m, heard = make(), []
    m.on_halt(heard.append)
    m.halt("operator")
    assert m.reserve(**want("task.a"))["code"] == "halted"
    with pytest.raises(LedgerError):
        m.resume(reason="checked")
    m.resume(actor="actor.owner", reason="checked")
    assert m.reserve(**want("task.a"))["ok"] is True
    assert heard == ["operator"]


def test_a_missing_or_unreadable_switch_means_stopped(tmp_path: Path) -> None:
    f = tmp_path / "s"
    assert read_switch(f) == "stopped"
    set_switch(f, "enabled")
    assert read_switch(f) == "enabled"
    for text in ("enabled?", "ENABLED", "", "enabled\0", "\ufeffenabledx"):
        f.write_text(text)
        assert read_switch(f) == "stopped"
    assert read_switch(tmp_path) == "stopped"
    with pytest.raises(ValueError):
        set_switch(f, "on")
    assert os.listdir(tmp_path) == ["s"]


def test_the_watch_reports_a_stop_once_and_nothing_after_its_end(tmp_path: Path) -> None:
    f, heard = tmp_path / "s", []

    async def go() -> None:
        set_switch(f, "enabled")
        ended = watch_switch(f, lambda why: heard.append("ended"), interval_ms=2)
        watch_switch(f, heard.append, interval_ms=2)
        await asyncio.sleep(0.02)
        ended()
        f.unlink()
        await asyncio.sleep(0.03)

    asyncio.run(go())
    assert heard == ["kill_switch"]


def test_the_command_stops_enables_and_shows_the_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DSI_HOME", str(tmp_path / "home"))
    out: list[str] = []
    io = SimpleNamespace(out=out.append, err=out.append)
    for action in ("status", "enable", "status", "stop"):
        assert run([action], io) == 0
    assert out == ["stopped\n", "enabled\n", "enabled\n", "stopped\n"]
    assert switch_file().is_relative_to(tmp_path)
    for bad in ([], ["start"], ["stop", "stop"]):
        with pytest.raises(DsiError) as e:
            run(bad, io)
        assert (e.value.kind, e.value.code) == ("usage", "unknown_action")


def test_one_reviewer_can_review_two_attempts_and_cannot_change_a_review() -> None:
    ledger = open_ledger()
    m, writers = make(ledger=ledger), {"t": ["w"]}
    m.review(task_id="t", attempt=0, actor="r", decision="rejected")
    m.review(task_id="t", attempt=1, actor="r", decision="accepted")
    assert accepted_tasks(ledger.events(), writers=writers) == [], "no attempt has run"
    for attempt in (0, 1):
        m.settle(m.reserve(**want("t", attempt=attempt))["reservation_id"], outcome="completed", tokens_in=1, tokens_out=1)
    assert accepted_tasks(ledger.events(), writers=writers) == ["t"]
    with pytest.raises(LedgerError) as e:
        m.review(task_id="t", attempt=1, actor="r", decision="rejected")
    assert e.value.code == "event_conflict"
