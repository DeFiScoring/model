"""A restored copy against the watermarks that stayed on the machine."""

from __future__ import annotations

import base64
import contextlib
import json
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from knowledge.knowledge_support import import_members
from moved_home import files_of

from dsi_intelligence.core.canonical import canonical
from dsi_intelligence.core.errors import EXIT, DsiError
from dsi_intelligence.core.journal import Journal
from dsi_intelligence.intake.store import index_digest, open_store
from dsi_intelligence.recovery import command
from dsi_intelligence.recovery.check import JOURNALS, check_restored
from dsi_intelligence.telemetry.kill_switch import set_switch
from dsi_intelligence.telemetry.ledger import open_ledger

FIXTURE = Path(__file__).parent / "fixtures" / "moved-home.v1.json"
#: The fixture has two stores elsewhere, because its tests open them by hand.
PLACES = {
    "queue/journal.jsonl": "research/queue/journal.jsonl", "marks/q.json": "watermarks/research-queue.json",
    "marks/attempts.json": "watermarks/attempts.json", "marks/verified.json": "watermarks/verified.json",
}


class Crash(Exception):
    pass


class Machine:
    """A home in use, its watermarks, and a copy that was restored elsewhere."""

    def __init__(self, tmp_path: Path) -> None:
        self.home, self.copy, self.marks = tmp_path / "home", tmp_path / "copy", tmp_path / "home" / "watermarks"
        for name, data in json.loads(FIXTURE.read_text("utf-8"))["files"].items():
            file = self.home / PLACES.get(name, name)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(base64.b64decode(data))

    def backup(self) -> None:
        shutil.copytree(self.home, self.copy, ignore=shutil.ignore_patterns("watermarks"))

    def check(self, marks: Path | None = None) -> tuple[int, Any]:
        said: list[str] = []
        before = files_of(self.home), files_of(self.copy), sorted(self.copy.rglob("*"))
        code = command.run(["check", str(self.copy), "--watermarks", str(marks or self.marks)], SimpleNamespace(out=said.append))
        assert (files_of(self.home), files_of(self.copy), sorted(self.copy.rglob("*"))) == before
        return code, json.loads("".join(said))

    def journal(self, folder: str) -> Journal:
        return Journal(dir=self.home / folder, watermark=self.marks / JOURNALS[folder])


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def line(out: Any, store: str) -> Any:
    return next((s["state"], s["code"]) for s in out["stores"] if s["store"] == store)


def test_a_newest_copy_is_current_where_a_watermark_can_say_so(machine: Machine) -> None:
    machine.backup()
    code, out = machine.check()
    assert (code, out["state"]) == (EXIT["failed"], "unproven")
    journals = {s["store"]: s["state"] for s in out["stores"] if s["store"] in JOURNALS}
    assert journals == dict.fromkeys(("attempts", "research/admissions", "research/queue", "research/review", "verified"), "current")
    assert {s["store"]: s["code"] for s in out["stores"] if s["state"] == "unproven"} == dict.fromkeys(
        ("attempts/ledgers", "research"), "no_watermark")
    for f in ("attempts/calls.jsonl", "attempts/calls.jsonl.head", "attempts/inference.switch", "research/index.json"):
        (machine.copy / f).unlink()
    shutil.rmtree(machine.copy / "research" / "objects")
    assert machine.check()[0] == EXIT["ok"]


@pytest.mark.parametrize("folder", sorted(JOURNALS))
def test_a_copy_from_before_the_last_entry_is_refused(machine: Machine, folder: str) -> None:
    machine.journal(folder).append({"type": "synthetic", "n": 1})
    machine.backup()
    machine.journal(folder).append({"type": "synthetic", "n": 2})
    code, out = machine.check()
    assert (code, line(out, folder)) == (EXIT["refused"], ("refused", "journal_behind_watermark"))
    # A store that is missing from the copy has lost its withdrawals too.
    shutil.rmtree(machine.copy / folder)
    assert line(machine.check()[1], folder) == ("refused", "journal_behind_watermark")


def test_another_history_a_lost_watermark_and_damage_are_refused(machine: Machine, tmp_path: Path) -> None:
    machine.backup()
    marks = shutil.copytree(machine.marks, tmp_path / "marks")
    file = marks / "verified.json"
    good = file.read_text()
    for text, code in ((canonical({**json.loads(good), "head": "0" * 64}), "journal_forked"), ("{", "store_unreadable"), ("[]", "store_unreadable")):
        file.write_text(text)
        assert line(machine.check(marks)[1], "verified") == ("refused", code)
    file.unlink()
    assert line(machine.check(marks)[1], "verified") == ("refused", "watermark_missing")
    file.write_text(good)
    journal = machine.copy / "verified" / "journal.jsonl"
    journal.write_bytes(journal.read_bytes().replace(b'"seq":1', b'"seq":9'))
    assert line(machine.check(marks)[1], "verified") == ("refused", "journal_corrupt")


def test_an_old_watermark_proves_nothing(machine: Machine, tmp_path: Path) -> None:
    marks = shutil.copytree(machine.marks, tmp_path / "marks")
    for n in (1, 2):
        machine.journal("verified").append({"type": "synthetic", "n": n})
        shutil.rmtree(machine.copy, ignore_errors=True)
        machine.backup()
        # One entry can be ahead after a crash. Two cannot.
        assert line(machine.check(marks)[1], "verified") == (("current", None) if n == 1 else ("unproven", "watermark_older"))


def test_watermarks_out_of_the_copy_prove_nothing(machine: Machine) -> None:
    machine.backup()
    shutil.copytree(machine.marks, machine.copy / "watermarks")
    code, out = machine.check(machine.copy / "watermarks")
    assert (code, out["state"], out["code"]) == (EXIT["failed"], "unproven", "watermarks_inside_copy")


def test_a_damaged_or_missing_research_file_is_refused(machine: Machine) -> None:
    machine.backup()
    objects = [p for p in (machine.copy / "research" / "objects").rglob("*") if p.is_file()]
    assert len(objects) == 4
    for file in objects:
        data = file.read_bytes()
        file.write_bytes(data + b"x")
        assert line(machine.check()[1], "research") == ("refused", "object_corrupt")
        file.unlink()
        assert line(machine.check()[1], "research") == ("refused", "object_missing")
        file.write_bytes(data)
    index = machine.copy / "research" / "index.json"
    index.write_bytes(index.read_bytes().replace(b'"proposed"', b'"verified"', 1))
    assert line(machine.check()[1], "research") == ("refused", "index_corrupt")
    index.unlink()
    assert line(machine.check()[1], "research") == ("refused", "index_missing")


def test_an_old_permission_for_inference_is_refused_and_a_stop_is_not(machine: Machine) -> None:
    switch = "attempts/inference.switch"
    set_switch(machine.home / switch, "enabled")
    machine.backup()
    set_switch(machine.home / switch, "stopped")
    code, out = machine.check()
    assert (code, line(out, switch)) == (EXIT["refused"], ("refused", "inference_enabled"))
    set_switch(machine.copy / switch, "stopped")
    assert line(machine.check()[1], switch) == ("current", None)
    # Without the file nothing runs either, and there is nothing to report.
    (machine.copy / switch).unlink()
    assert switch not in {s["store"] for s in machine.check()[1]["stores"]}


def test_every_ledger_is_read_and_open_reservations_are_counted(machine: Machine) -> None:
    ledger = open_ledger(file=machine.home / "attempts" / "ask-1.jsonl", now=lambda: 0.0)
    held = {"task_id": "t", "pool": "ask", "owner": "o", "tokens_reserved": 5, "wall_reserved_ms": 1, "steps": 1, "shared_bytes": 0, "own_bytes": 0}
    for n in (1, 2):
        ledger.append({"event_id": f"r{n}", "kind": "reserve", "reservation_id": f"t:{n}", "attempt": n, **held})
    ledger.append({
        "event_id": "s1", "kind": "settle", "reservation_id": "t:1", "attempt": 1, "task_id": "t", "outcome": "completed", "tokens_charged": 5,
        "tokens_basis": "reserved", "wall_ms": 1})
    ledger.close()
    machine.backup()
    copy = machine.copy / "attempts" / "ask-1.jsonl"
    good = copy.read_bytes()

    def seen() -> Any:
        return next(s for s in machine.check()[1]["stores"] if s["store"] == "attempts/ledgers")

    assert seen() == {"store": "attempts/ledgers", "state": "unproven", "code": "no_watermark", "entries": 4, "unsettled": 1}
    # An append that a crash cut short was never confirmed. The check leaves it there.
    copy.write_bytes(good + b'{"seq":3,')
    assert (seen()["state"], seen()["entries"]) == ("unproven", 4)
    for bad in (good[: good[:-1].rfind(b"\n") + 1], good.replace(b'"tokens_charged":5', b'"tokens_charged":0'), b""):
        copy.write_bytes(bad)
        assert (seen()["state"], seen()["code"]) == ("refused", "ledger_corrupt")
    copy.unlink()
    assert (seen()["state"], seen()["code"]) == ("refused", "ledger_missing")
    copy.write_bytes(good)
    head = machine.copy / "attempts" / "ask-1.jsonl.head"
    head.write_bytes(b"not a database, although it is long enough")
    assert (seen()["state"], seen()["code"]) == ("refused", "ledger_unavailable")
    head.unlink()
    assert (seen()["state"], seen()["code"]) == ("refused", "ledger_corrupt")


def test_a_ledger_that_was_copied_during_a_write_is_read_with_its_journal(machine: Machine) -> None:
    machine.backup()
    head = machine.copy / "attempts" / "calls.jsonl.head"
    with contextlib.closing(sqlite3.connect(head, isolation_level=None)) as db:
        # A change that is larger than the cache reaches the file before it is confirmed.
        for sql in ("PRAGMA cache_size = 5", "BEGIN", "UPDATE head SET count = count + 5", "CREATE TABLE large (x)", "INSERT INTO large VALUES (zeroblob(3000000))"):
            db.execute(sql)
        kept = {f.name: f.read_bytes() for f in head.parent.glob("calls.jsonl.head*")}
        db.execute("ROLLBACK")
    assert set(kept) == {"calls.jsonl.head", "calls.jsonl.head-journal"}
    for name, data in kept.items():
        (head.parent / name).write_bytes(data)
    assert line(machine.check()[1], "attempts/ledgers") == ("unproven", "no_watermark")
    head.with_name("calls.jsonl.head-journal").unlink()
    assert line(machine.check()[1], "attempts/ledgers")[0] == "refused"


def test_metering_requires_a_separate_exact_and_complete_baseline(machine: Machine) -> None:
    machine.backup()
    kept = machine.home / "attempts"
    restored = machine.copy / "attempts"
    ledger = restored / "calls.jsonl"
    good = ledger.read_bytes()

    def check(baseline: Path) -> Any:
        before = files_of(machine.home), files_of(machine.copy)
        said: list[str] = []
        command.run(["check", str(machine.copy), "--watermarks", str(machine.marks), "--metering-baseline", str(baseline)],
                    SimpleNamespace(out=said.append))
        assert (files_of(machine.home), files_of(machine.copy)) == before
        return line(json.loads("".join(said)), "attempts/ledgers")

    assert check(kept) == ("current", None)
    assert check(restored) == ("refused", "metering_baseline_not_separate")
    ledger.write_bytes(good + b'{"incomplete":')
    assert check(kept) == ("refused", "ledger_incomplete")
    ledger.write_bytes(good)
    with contextlib.closing(open_ledger(file=kept / "calls.jsonl", now=lambda: 0.0)) as active:
        active.append({
            "event_id": "later", "kind": "reserve", "reservation_id": "t:2", "attempt": 2, "task_id": "t",
            "pool": "ask", "owner": "o", "tokens_reserved": 5, "wall_reserved_ms": 1, "steps": 1, "shared_bytes": 0, "own_bytes": 0,
        })
    assert check(kept) == ("refused", "ledger_not_current")
    other = open_ledger(file=kept / "another.jsonl", now=lambda: 0.0)
    other.close()
    assert check(kept) == ("refused", "ledger_inventory_changed")


def test_the_original_and_its_extracted_text_are_both_checked(machine: Machine) -> None:
    store = open_store(machine.home / "research")
    import_members(store, [{"path": "lines.md", "data": "Synthetic.\r\nTwo lines."}])
    versions = [v for r in store.load_index()["records"].values() for v in r["versions"] if v["outcome"] == "candidate"]
    pairs = [(v, json.loads(store.read_object(v["documents_digest"]))[0]["text_digest"]) for v in versions]
    # Line ends are unified, so this text is not the file.
    [(version, text)] = [(v, t) for v, t in pairs if t != v["object_digest"]]
    machine.backup()
    assert line(machine.check()[1], "research") == ("unproven", "no_watermark")
    for name in (text, version["object_digest"]):
        file = machine.copy / "research" / "objects" / name[:2] / name
        data = file.read_bytes()
        file.unlink()
        assert line(machine.check()[1], "research") == ("refused", "object_missing")
        file.write_bytes(data)


def test_a_source_whose_bytes_were_never_stored_is_no_damage(machine: Machine) -> None:
    store = open_store(machine.home / "research")
    import_members(store, [
        {"path": "closed.md", "data": "Synthetic, withheld.", "access_class": "withheld"}, {"path": "held.md", "data": "Synthetic, held.", "disposition": "hold"},
    ])
    named = {v["object_digest"]: v["outcome"] for r in store.load_index()["records"].values() for v in r["versions"]}
    absent = sorted(x for d, x in named.items() if not (machine.home / "research" / "objects" / d[:2] / d).exists())
    assert absent == ["held", "withheld"]
    machine.backup()
    assert line(machine.check()[1], "research") == ("unproven", "no_watermark")


def test_the_index_of_the_last_import_is_the_only_current_one(machine: Machine) -> None:
    research, mark = machine.home / "research", machine.marks / "research-index.json"
    before = (research / "index.json").read_bytes()

    def restored(faults: Any = lambda _: None, name: str = "a") -> Any:
        shutil.rmtree(machine.copy, ignore_errors=True)
        with contextlib.suppress(Crash):
            import_members(open_store(research, watermark=mark, faults=faults), [{"path": f"{name}.md", "data": f"Synthetic {name}."}])
        machine.backup()
        return line(machine.check()[1], "research")

    def crash(at: str) -> Any:
        def fault(step: str) -> None:
            if step == at:
                raise Crash
        return fault

    # The digest says which index it was, and the store reads it as before.
    assert restored() == ("current", None)
    assert json.loads(mark.read_text()) == {"index": index_digest(research), "next": None}
    index = machine.copy / "research" / "index.json"
    index.write_bytes(before)
    assert line(machine.check()[1], "research") == ("refused", "index_not_the_newest")
    shutil.rmtree(machine.copy / "research")
    assert line(machine.check()[1], "research") == ("refused", "index_not_the_newest")
    # Between the marks: the new index is in place, or a copy could still be from before.
    old = (research / "index.json").read_bytes()
    assert restored(crash("renamed"), "b") == ("current", None)
    index.write_bytes(old)
    assert line(machine.check()[1], "research") == ("unproven", "import_unfinished")
    index.write_bytes(before)
    assert line(machine.check()[1], "research") == ("refused", "index_not_the_newest")
    assert restored(name="c") == ("current", None)
    for text, code in (("{", "store_unreadable"), ("{}", "watermark_malformed"), ('{"index":"x","next":null}', "watermark_malformed")):
        mark.write_text(text)
        assert line(machine.check()[1], "research") == ("refused", code)


def test_the_first_import_that_stopped_and_a_mark_inside_the_store(tmp_path: Path) -> None:
    root, mark = tmp_path / "research", tmp_path / "marks" / "research-index.json"
    store = open_store(root, watermark=mark)
    write = store._write_atomic

    def stop(file: Path, data: bytes) -> None:
        if file.name == "index.json":
            raise Crash
        write(file, data)

    store._write_atomic = stop  # type: ignore[method-assign]
    with pytest.raises(Crash):
        import_members(store, [{"path": "a.md", "data": "Synthetic."}])
    assert json.loads(mark.read_text())["index"] is None
    (tmp_path / "copy" / "research").mkdir(parents=True)
    out = check_restored(tmp_path / "copy", mark.parent)
    assert line(out, "research") == ("unproven", "import_unfinished")
    for inside in (root, root / "mark.json"):
        with pytest.raises(DsiError, match="watermark_inside_store"):
            open_store(root, watermark=inside)


def test_an_empty_copy_is_not_a_pass_and_folders_are_named(tmp_path: Path) -> None:
    for d in ("copy", "marks"):
        (tmp_path / d).mkdir()
    said: list[str] = []
    io = SimpleNamespace(out=said.append)
    assert command.run(["check", str(tmp_path / "copy"), "--watermarks", str(tmp_path / "marks")], io) == EXIT["failed"]
    assert json.loads(said[0])["code"] == "nothing_found"
    for argv, code in (
        (["check", str(tmp_path / "copy")], "invalid_arguments"), (["check", "--watermarks", "x"], "invalid_arguments"), (["verify", "a", "--watermarks", "b"], "invalid_arguments"),
        (["check", str(tmp_path / "none"), "--watermarks", str(tmp_path / "marks")], "folder_missing"),
        (["check", str(tmp_path / "copy"), "--watermarks", str(tmp_path / "none")], "folder_missing"),
    ):
        with pytest.raises(DsiError, match=code):
            command.run(argv, io)
