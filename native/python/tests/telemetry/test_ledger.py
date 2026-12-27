from __future__ import annotations

import errno
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from telemetry.telemetry_support import Disk, make, stop_event, want

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.telemetry.ledger import LedgerError, open_ledger

PACKAGE = Path(__file__).parents[2]


def python(code: str, file: Path) -> subprocess.CompletedProcess[str]:
    head = f"import os, signal\nfrom dsi_intelligence.telemetry.ledger import LedgerError, open_ledger\nfile = {str(file)!r}\n"
    return subprocess.run([sys.executable, "-c", head + code], capture_output=True, text=True, cwd=PACKAGE, timeout=60)


def refuses(file: Path, code: str = "ledger_corrupt") -> None:
    with pytest.raises(LedgerError) as e:
        open_ledger(file=file)
    assert e.value.code == code


def test_prompts_paths_secrets_and_free_text_have_no_field_to_be_written_to(tmp_path: Path) -> None:
    file, canary = tmp_path / "l.jsonl", "CANARY sk-secret /home/someone/private"
    ledger, base = open_ledger(file=file), {"event_id": "halt:1", "kind": "halt", "reason": "operator"}

    def code(e: dict[str, Any]) -> str:
        try:
            ledger.append(e)
        except DsiError as x:
            assert "CANARY" not in f"{x} {x.detail}" and "/home" not in f"{x} {x.detail}"
            return x.code
        return "ok"

    for e, expected in (
        ({**base, "prompt": canary}, "field_not_allowed"), ({**base, canary: 1}, "field_not_allowed"), ({**base, "reason": canary}, "field_invalid"),
        ({**base, "model_id": "/home/someone/m.gguf"}, "field_invalid"), ({**base, "error_code": canary}, "field_invalid"),
        ({"event_id": "x", "kind": "settle"}, "field_missing"), ({**base, "reason": "operator\n"}, "field_invalid"), ({**base, "attempt": True}, "field_invalid"),
        ({**base, "wall_ms": float("nan")}, "field_invalid"), ({**base, "tokens_in": 1.5}, "field_invalid"), ({**base, "task_id": "zadanie.ż"}, "field_invalid"),
        ({**base, 5: 1}, "field_not_allowed"), ({**base, "kind": ["halt"]}, "field_invalid"), (base, "ok"),
    ):
        assert code(e) == expected, e
    assert "CANARY" not in file.read_text()
    assert file.stat().st_mode & 0o777 == 0o600 and Path(f"{file}.head").stat().st_mode & 0o777 == 0o600
    ledger.close()


def test_the_ledger_detects_edits_drops_a_torn_tail_and_treats_repeats_as_one_event(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    ledger = open_ledger(file=file)
    ledger.append(stop_event(1))
    assert ledger.append(stop_event(1))["duplicate"] is True
    with pytest.raises(LedgerError) as e:
        ledger.append({**stop_event(1), "reason": "other"})
    assert e.value.code == "event_conflict"
    ledger.append({"event_id": "resume:1", "kind": "resume", "actor": "owner", "reason": "checked"})
    ledger.close()
    with pytest.raises(LedgerError) as e:
        ledger.append(stop_event(2))
    assert e.value.code == "ledger_unavailable"
    with file.open("ab") as f:
        f.write(b'{"seq":2,"pre')
    ledger = open_ledger(file=file)
    assert (ledger.recovered_torn_line, len(ledger.events())) == (True, 2)
    ledger.close()
    good = file.read_text()
    file.write_text(good.replace("operator", "operatorx", 1))
    refuses(file)
    file.write_text("\n".join(good.split("\n")[1:]))
    refuses(file)


def test_every_changed_byte_of_a_ledger_is_noticed(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    ledger = open_ledger(file=file)
    for n in (1, 2):
        ledger.append(stop_event(n))
    ledger.close()
    good = file.read_bytes()
    for i in range(0, len(good), 3):
        file.write_bytes(good[:i] + bytes([good[i] ^ 1]) + good[i + 1:])
        refuses(file)
    file.write_bytes(good)
    open_ledger(file=file).close()


def test_one_ledger_has_one_writer_also_across_processes_and_a_dead_writer_frees_it(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    first = open_ledger(file=file)
    first.append(stop_event(1))
    refuses(file, "ledger_locked")
    attempt = "try:\n    open_ledger(file=file)\n    print('open')\nexcept LedgerError as e:\n    print(e.code)"
    assert python(attempt, file).stdout == "ledger_locked\n"
    first.append(stop_event(2))
    first.close()
    died = python(f"l = open_ledger(file=file)\nl.append({stop_event(3)!r})\nos.kill(os.getpid(), signal.SIGKILL)", file)
    assert died.returncode == -signal.SIGKILL
    last = open_ledger(file=file)
    assert len(last.events()) == 3
    last.close()


CONTENDER = """
import time
from telemetry.telemetry_support import make, want
me, done = {me}, 0
while done < 10:
    try:
        ledger = open_ledger(file=file)
    except LedgerError as e:
        assert e.code == "ledger_locked", e.code
        time.sleep(0.002)
        continue
    m = make(ledger=ledger, task_budget={{"max_tokens": 10**6, "max_wall_ms": 10**9, "max_steps": 25}})
    r = m.reserve(**want("task.shared", attempt=me * 1000 + done, own_bytes=0))
    if r["ok"]:
        m.settle(r["reservation_id"], outcome="completed", tokens_in=1, tokens_out=1, wall_ms=1)
    print("ok" if r["ok"] else r["code"])
    done += 1
    ledger.close()
"""


def test_processes_that_compete_for_one_ledger_never_go_over_its_budget(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    head = f"import os, signal\nfrom dsi_intelligence.telemetry.ledger import LedgerError, open_ledger\nfile = {str(file)!r}\n"
    env = {**os.environ, "PYTHONPATH": str(PACKAGE / "tests")}
    work = [subprocess.Popen([sys.executable, "-c", head + CONTENDER.format(me=n)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=PACKAGE, env=env) for n in range(4)]
    said = []
    for p in work:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
        said += out.split()
    assert (said.count("ok"), said.count("budget_exceeded")) == (25, 15)
    ledger = open_ledger(file=file)
    assert sum(e["kind"] == "reserve" for e in ledger.events()) == 25
    ledger.close()


def test_a_ledger_that_lost_its_last_lines_or_its_record_of_them_is_refused(tmp_path: Path) -> None:
    file, head, old = tmp_path / "l.jsonl", tmp_path / "l.jsonl.head", tmp_path / "old"
    ledger = open_ledger(file=file)
    for n in (1, 2, 3):
        ledger.append(stop_event(n))
    ledger.close()
    lines = file.read_text().split("\n")
    for text in (f"{lines[0]}\n", f"{lines[0]}\n{lines[1]}\n{lines[2][:30]}", ""):
        file.write_text(text)
        refuses(file)
    file.write_text("\n".join(lines))
    head.rename(old)
    refuses(file)
    old.replace(head)
    again = open_ledger(file=file)
    assert len(again.events()) == 3
    again.close()


def test_a_crash_between_the_line_and_its_record_loses_nothing(tmp_path: Path) -> None:
    file, head = tmp_path / "l.jsonl", tmp_path / "l.jsonl.head"
    ledger = open_ledger(file=file)
    ledger.append(stop_event(1))
    ledger.close()
    before = head.read_bytes()
    ledger = open_ledger(file=file)
    ledger.append(stop_event(2))
    ledger.close()
    head.write_bytes(before)
    ledger = open_ledger(file=file)
    assert len(ledger.events()) == 2
    ledger.close()


def test_disk_pressure_stops_dispatch_leaves_the_file_readable_and_never_reports_success(tmp_path: Path) -> None:
    file, full = tmp_path / "l.jsonl", False

    def write(fd: int, b: bytes) -> int:
        if not full:
            return os.write(fd, b)
        os.write(fd, b[:20])
        raise OSError(errno.ENOSPC, "full")

    ledger = open_ledger(file=file, io=Disk(write))
    m = make(ledger=ledger)
    a = m.reserve(**want("task.a"))
    full = True
    assert m.reserve(**want("task.b"))["code"] == "meter_unavailable"
    with pytest.raises(LedgerError) as e:
        m.settle(a["reservation_id"], outcome="completed")
    assert e.value.code == "ledger_unavailable"
    assert m.reserve(**want("task.c"))["code"] == "meter_unavailable"
    m.halt()
    assert m.snapshot()["halted"] == "operator"
    ledger.close()
    again = open_ledger(file=file)
    assert len(again.events()) == 1
    again.close()


def test_a_short_write_is_finished_and_one_that_cannot_finish_is_a_failure(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    ledger = open_ledger(file=file, io=Disk(lambda fd, b: os.write(fd, b[:20])))
    ledger.append(stop_event(1))
    ledger.append(stop_event(2))
    ledger.close()
    ledger = open_ledger(file=file)
    assert (len(ledger.events()), ledger.recovered_torn_line) == (2, False)
    ledger.close()
    calls: list[int] = []

    def once(fd: int, b: bytes) -> int:
        calls.append(fd)
        return os.write(fd, b[:20]) if len(calls) == 1 else 0

    ledger = open_ledger(file=file, io=Disk(once))
    with pytest.raises(LedgerError):
        ledger.append(stop_event(3))
    assert len(ledger.events()) == 2
    ledger.close()
    ledger = open_ledger(file=file)
    assert len(ledger.events()) == 2
    ledger.close()


def test_a_ledger_that_cannot_be_opened_has_a_typed_error_without_its_path(tmp_path: Path) -> None:
    for file in (tmp_path / "none" / "l.jsonl", tmp_path):
        with pytest.raises(LedgerError) as e:
            open_ledger(file=file)
        assert e.value.code == "ledger_unavailable" and str(tmp_path) not in f"{e.value} {e.value.detail}"
