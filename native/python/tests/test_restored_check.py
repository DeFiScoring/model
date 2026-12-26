"""A restored copy against the watermarks that stayed on the machine."""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from knowledge.knowledge_support import import_members
from moved_home import files_of

from dsi_intelligence.core.canonical import canonical
from dsi_intelligence.core.errors import EXIT, DsiError
from dsi_intelligence.core.journal import Journal
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.recovery import command
from dsi_intelligence.recovery.check import JOURNALS

FIXTURE = Path(__file__).parent / "fixtures" / "moved-home.v1.json"
#: The fixture has two stores elsewhere, because its tests open them by hand.
PLACES = {
    "queue/journal.jsonl": "research/queue/journal.jsonl", "marks/q.json": "watermarks/research-queue.json",
    "marks/attempts.json": "watermarks/attempts.json", "marks/verified.json": "watermarks/verified.json",
}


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
        ("attempts/calls.jsonl", "attempts/inference.switch", "research"), "no_watermark")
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
