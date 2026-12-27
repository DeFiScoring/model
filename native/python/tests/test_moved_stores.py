"""The private stores that the JavaScript version wrote, moved to another place and opened by Python.

What was withdrawn, held or stopped before the move stays so. An older copy of one journal is refused, because its watermark moved too.
fixtures/moved-home.v1.json is a home that the reference wrote with moved_home.py, so every run checks this without Node.
"""

from __future__ import annotations

import base64
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from intake.intake_support import command
from knowledge.test_prepare_parity import open_log
from legacy import needs_legacy
from memory.legacy_memory import in_python as memory
from memory.memory_support import FP, submission
from moved_home import GAPS, GONE, HALT, KEPT, SERVED, files_of, make
from research.legacy_research import in_python as research
from research.research_support import AT, closing

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.telemetry.kill_switch import read_switch
from dsi_intelligence.telemetry.ledger import LedgerError, open_ledger

FIXTURE = Path(__file__).parent / "fixtures" / "moved-home.v1.json"
ASK = {"as_of": "2026-02-01T00:00:00Z", "fingerprint": FP}


def committed(tmp_path: Path) -> Path:
    home = tmp_path / "written"
    for name, data in json.loads(FIXTURE.read_text("utf-8"))["files"].items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_bytes(base64.b64decode(data))
    return home


def fresh(tmp_path: Path) -> Path:
    make(tmp_path / "written", tmp_path / "work")
    return tmp_path / "written"


@pytest.fixture(params=[pytest.param(committed, id="committed"), pytest.param(fresh, id="fresh", marks=needs_legacy)])
def moved(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    """A copy in another place. The original has to stay as it was."""
    home: Path = request.param(tmp_path)
    before = files_of(home)
    shutil.copytree(home, tmp_path / "moved")
    yield tmp_path / "moved"
    assert files_of(home) == before


def test_research_keeps_what_was_held_after_its_import(moved: Path) -> None:
    store = open_store(moved / "research")
    assert [c["text"] for c in list_candidates(store)] == ["Text that stays."]
    assert command(moved, "status")[0] == 0


def test_the_review_log_keeps_the_newest_decision(moved: Path, tmp_path: Path) -> None:
    code, _, report = command(moved, "review")
    assert code == 0 and report["open_for_import"] == 1
    folder = tmp_path / "again"
    folder.mkdir()
    for name, text in (("kept.md", "Text that stays."), ("withdrawn.md", "Text that was withdrawn.")):
        (folder / name).write_text(text)
    # The key moved too, so the same files have the same names, and their reviews still count.
    assert command(moved, "inventory", folder, "--exported-by", "owner")[2]["files"] == {"unchanged": 2}
    command(moved, "import", folder, "--approved")
    assert [c["text"] for c in list_candidates(open_store(moved / "research"))] == ["Text that stays."]


def test_the_admission_log_keeps_each_admission_and_its_number(moved: Path) -> None:
    log = open_log(moved)
    entries = log.entries()
    assert [e["decision_id"] for e in entries] == [1, 2, 3, 4] and log.next() == 5
    assert all(e["record"]["data"]["decision_checked"] is True for e in entries)


def test_memory_and_attempts_keep_a_withdrawal(moved: Path) -> None:
    found, tries, again = memory(moved, [["lookup", ASK], ["attempts", ASK], ["admit", submission({**GONE, "id": "exp.again"})]])
    assert ([h["id"] for h in found["ok"]["hits"]], found["ok"]["withheld"]) == ([KEPT["id"]], 1)
    assert [a["id"] for a in tries["ok"]] == ["attempt.timeout"]
    # The same withdrawn input under a new name is refused as well.
    assert again == {"error": "refused:input_withdrawn"}


def test_the_queue_keeps_a_closed_gap_closed_and_a_withdrawn_source_out(moved: Path) -> None:
    closed, withdrawn, waiting, again, twice = research(moved, [
        ["served", SERVED], ["list", {"at": AT, "status": "closed"}], ["withdrawn", None], ["list", {"at": AT}], ["submit", {"gaps": GAPS, "at": AT}],
        ["close", closing(GAPS[0], ["doc.new"])],
    ])[1:]
    assert [i["gap"]["id"] for i in closed["ok"]] == [GAPS[0]["id"]]
    assert withdrawn["ok"] == GAPS[1]["evidence"]["source_ids"]
    assert [i["gap"]["id"] for i in waiting["ok"]] == [GAPS[2]["id"]]
    assert (again["ok"]["added"], again["ok"]["excluded"]) == (0, 1)
    assert twice == {"error": "refused:gap_not_open"}


def test_the_emergency_stop_and_the_ledger_of_calls_stay(moved: Path) -> None:
    assert read_switch(moved / "attempts" / "inference.switch") == "stopped"
    ledger = open_ledger(file=moved / "attempts" / "calls.jsonl")
    [event] = ledger.events()
    assert {k: event[k] for k in HALT} == HALT and ledger.recovered_torn_line is False
    ledger.close()


JOURNALS: dict[str, Callable[[Path], Any]] = {
    "research/review/journal.jsonl": lambda home: command(home, "review"),
    "research/admissions/journal.jsonl": lambda home: open_log(home).entries(),
    "verified/journal.jsonl": lambda home: _raise(memory(home, [["lookup", ASK]])),
    "attempts/journal.jsonl": lambda home: _raise(memory(home, [["attempts", ASK]])),
    "queue/journal.jsonl": lambda home: _raise(research(home, [["list", {"at": AT}]])),
}


def _raise(answers: list[dict[str, Any]]) -> None:
    if "error" in answers[0]:
        raise DsiError("refused", answers[0]["error"].split(":")[1])


@pytest.mark.parametrize("name", JOURNALS)
def test_a_journal_that_lost_its_last_entry_in_the_move_is_refused(moved: Path, name: str) -> None:
    JOURNALS[name](moved)
    file = moved / name
    file.write_bytes(b"".join(file.read_bytes().splitlines(keepends=True)[:-1]))
    with pytest.raises(DsiError):
        JOURNALS[name](moved)


def test_a_ledger_of_calls_that_lost_its_last_entry_is_refused(moved: Path) -> None:
    (moved / "attempts" / "calls.jsonl").write_bytes(b"")
    with pytest.raises((LedgerError, DsiError)):
        open_ledger(file=moved / "attempts" / "calls.jsonl")
