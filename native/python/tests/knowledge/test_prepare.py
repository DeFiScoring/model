"""The worklist before a release, the admission log and the command. Translated from the legacy tests."""

from __future__ import annotations

import asyncio
import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from knowledge.knowledge_support import (
    AT,
    NONE,
    USE,
    Channel,
    StandInLedger,
    code,
    context,
    decision_for,
    framing_for,
    grant_for,
    import_members,
    ports,
    request_for,
)

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.knowledge.release import command
from dsi_intelligence.knowledge.release.admissions import AdmissionLog, decision_version, logged_admission, open_admission_log
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.gate import build_proven_release, unproven_admissions
from dsi_intelligence.knowledge.release.prepare import prepare_release, releasable, rights_report
from dsi_intelligence.knowledge.release.record import admission_subject, admit, record_id

TWO = [{"path": "a.md", "data": "Bridges can halt."}, {"path": "b.md", "data": "Prices can be stale."}]
ONE = {"path": "a.md", "data": "Text.", "attribution": {"author": None, "publisher": None, "published_at": None, "licence": "MIT"}}


class Desk:
    def __init__(self, base: Path, members: list[Any] = TWO) -> None:
        self.base, self.intake = base, Channel(base).intake
        self.log = open_admission_log(dir=base / "admissions", watermark=base / "marks" / "admissions.json")
        import_members(self.intake, members)
        cs = self.candidates()
        self.grants = [grant_for(c["citation"]["source_id"]) for c in cs]
        self.framings = {record_id(c): framing_for() for c in cs}

    def candidates(self) -> list[Any]:
        return list_candidates(self.intake)

    def prepare(self, **o: Any) -> dict[str, Any]:
        given = {"grants": self.grants, "framings": self.framings, "exclusion": NONE, "log": self.log, "at": AT, **o}
        return prepare_release(candidates=self.candidates(), **given)

    def input(self, c: Any, **o: Any) -> dict[str, Any]:
        return {"candidate": c, "grant": grant_for(c["citation"]["source_id"]), "framing": framing_for(), "exclusion": NONE, "at": AT, **ports(self.intake), **o}


class Office:
    """Admissions through the stand-in ledger into the log."""

    def __init__(self, log: AdmissionLog) -> None:
        self.ledger, self.service, self.log = StandInLedger(), logged_admission(log), log
        self.ctx = {k: v for k, v in context().items() if k != "authors"}

    def full(self, x: Any) -> dict[str, Any]:
        return {**x, "context": self.ctx, "authors": ["host-1"]}

    def admit(self, x: Any, envelope: Any = None, service: Any = None) -> dict[str, Any]:
        r = request_for(self.service, self.full(x), self.ctx)
        return self.ledger.run(service or self.service, self.full(x), envelope or self.ledger.approve(r), r)

    def port(self) -> dict[str, Any]:
        return {"standing": self.ledger.standing, "admission_of": self.log.port()}


def line_of(worklist: Any, id: str) -> dict[str, Any]:
    return next(x for x in worklist["lines"] if x["record_id"] == id)


def test_a_file_that_can_be_read_has_no_right_to_any_use_until_someone_grants_it(tmp_path: Path) -> None:
    cs = Desk(tmp_path, [ONE]).candidates()
    source = cs[0]["citation"]["source_id"]

    def of(grants: list[Any], at: str = AT) -> dict[str, Any]:
        return rights_report(candidates=cs, grants=grants, **USE, at=at)["lines"][0]

    none = of([])
    assert none["readable"] is True and none["stated_licence"] == "MIT" and set(none["uses"].values()) == {"unknown"}
    assert of([grant_for(source, rights={"embedding": False})])["uses"] == {
        "storage": "granted", "indexing": "granted", "rag": "granted", "embedding": "refused", "training": "refused", "redistribution": "refused",
    }
    assert of([grant_for(source)], "2030-01-01T00:00:00Z")["uses"]["rag"] == "expired"
    bad = of([grant_for(source, licence="unknown")])
    assert bad["invalid_grants"] == 1 and bad["uses"]["rag"] == "unknown"
    assert of([grant_for(f"src_{'0' * 32}")])["uses"]["rag"] == "unknown"


def test_the_worklist_says_what_each_passage_still_needs(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    c = d.candidates()[0]
    id, source = record_id(c), c["citation"]["source_id"]

    def of(**o: Any) -> dict[str, Any]:
        return line_of(d.prepare(**o), id)

    assert of()["status"] == "needs_decision"
    assert of(grants=[], framings={})["blockers"] == ["no_grant", "no_framing"]
    assert of(grants=[*d.grants, grant_for(source, grant_id="grant-2")])["blockers"] == ["several_grants"]
    nothing = grant_for(source, rights={"storage": False, "indexing": False, "rag": False, "embedding": False})
    assert of(grants=[nothing])["blockers"] == ["storage_not_granted"]
    assert of(at="2030-01-01T00:00:00Z")["blockers"] == ["grant_not_in_force", "review_expired"]
    assert of(framings={id: framing_for(note="x")})["blockers"] == ["framing_malformed"]
    held = of(exclusion=exclusion_list(version="x", ids=[c["candidate_id"]]))
    assert held["blockers"] == ["evaluation_material"] and "source_id" not in held
    assert d.prepare(exclusion=None)["counts"] == {"blocked": 2}
    assert "Bridges" not in json.dumps(d.prepare())


def test_a_decision_for_the_old_subject_admits_nothing_and_is_named_as_such(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    c = d.candidates()[0]
    x, o = d.input(c), Office(d.log)
    kept = {k: c[k] for k in ("candidate_id", "citation", "passage_digest", "source_state", "access_class", "lineage")}
    old = {"schema": "dsi.admission-subject.v1", **kept, "grant": digest(x["grant"]), "framing": x["framing"]}
    v1, v2 = decision_for(old), decision_for(admission_subject(candidate=c, grant=x["grant"], framing=x["framing"]))
    assert [decision_version(y, x) for y in (v1, v2, decision_for({"a": 1}), None)] == ["v1", "v2", None, None]
    assert code(lambda: admit(**x, simulated=True, decision=v1, decision_id=1)) == "not_admitted"
    assert admit(**x, simulated=True, decision=v2, decision_id=1)["record_id"] == record_id(c)
    assert line_of(d.prepare(decisions=[v1]), record_id(c))["reason"] == "decision_for_old_subject"
    r = request_for(o.service, o.full(x), o.ctx)
    envelope = o.ledger.approve({**r, "input_digest": digest(old), "subject": {"kind": "evidence", "digest": digest(old)}})
    assert o.admit(x, envelope)["status"] == "refused" and d.log.entries() == []


def test_admissions_through_the_authority_are_logged_prove_the_release_and_end_when_the_source_changes(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    o, cs = Office(d.log), d.candidates()
    assert [o.admit(d.input(c))["status"] for c in cs] == ["done", "done"]
    w = d.prepare()
    assert w["counts"] == {"admitted": 2} and w["propose_withdrawal"] == []
    assert [e["decision_id"] for e in d.log.entries()] == [1, 2]
    release = {
        "channel": "synthetic", "generation": 1, "previous": None, "created_at": AT, "expires_at": "2026-02-05T00:00:00Z", "release_id": "rel_synthetic-1",
    }
    assert len(build_proven_release(**release, records=releasable(w, d.log), **o.port())["objects"]) == 2
    first = d.log.records()[0]
    forged = {**first, "provenance": {**first["provenance"], "decision_id": 2}}
    assert unproven_admissions([forged], **o.port())[0]["reason"] == "other_decision"
    import_members(d.intake, [{"path": "a.md", "data": "Bridges can halt for hours."}], id="syn-2", at="2026-01-12T00:00:00Z")
    after = d.prepare()
    assert [x["reason"] for x in after["propose_withdrawal"]] == ["passage_not_current"] and len(releasable(after, d.log)) == 1
    prices = next(c for c in cs if c["text"].startswith("Prices"))["citation"]["source_id"]
    left = d.prepare(grants=[g for g in d.grants if g["source_id"] != prices])
    assert sorted(x["reason"] for x in left["propose_withdrawal"]) == ["no_grant", "passage_not_current"]
    other = d.prepare(framings={k: framing_for(title="New title") for k in d.framings})
    assert any(x.get("reason") == "changed_since_admission" for x in other["lines"])


def test_a_crash_after_the_log_entry_does_not_lose_the_admission(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    o = Office(d.log)

    class Killed:
        probe = o.service.probe

        @staticmethod
        def admit(given: Any) -> None:
            o.service.admit(given)
            raise RuntimeError("killed")

    r = o.admit(d.input(d.candidates()[0]), service=Killed)
    assert len(d.log.entries()) == 1
    assert unproven_admissions(d.log.records(), **o.port()) == [], r["status"]
    assert code(lambda: d.log.add(record=d.log.records()[0], context=o.ctx)) == "admission_number_taken"


def test_the_command_prints_counts_keeps_the_list_private_and_blocks_everything_without_the_exclusion_list(tmp_path: Path) -> None:
    Desk(tmp_path)
    file = tmp_path / "in.json"

    def run(given: Any) -> tuple[int, dict[str, Any]]:
        file.write_text(json.dumps(given))
        out: list[str] = []
        io = SimpleNamespace(out=out.append, err=out.append, env={"DSI_HOME": str(tmp_path)})
        exit_code = asyncio.run(command.run(["prepare", str(file), "--at", AT], io))
        return exit_code, json.loads("".join(out))

    exit_code, report = run(USE)
    assert exit_code == 1 and report["blockers"] == {"evaluation_material": 2} and report["exclusion"].startswith("missing")
    assert run({**USE, "exclusion": {"version": "x"}})[1]["blockers"] == {"no_grant": 2, "no_framing": 2}
    assert run(USE)[1]["rights"]["training"] == {"unknown": 2}
    private = tmp_path / "research" / "release-worklist.json"
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    bad: list[Any] = [
        {**USE, "key": 1}, {}, [], None, {**USE, "grants": {}}, {**USE, "framings": []}, {**USE, "purpose": 1},
        {**USE, "exclusion": {"ids": ["x"]}}, {**USE, "exclusion": {"version": "1", "ids": "cnd_x"}}, {**USE, "exclusion": {"version": "1", "families": [1]}},
    ]
    for given in bad:
        assert code(lambda given=given: run(given)) == "invalid_arguments", given
    io = SimpleNamespace(out=print, err=print)
    for argv in (["prepare", str(file)], [], ["prepare", "--at", AT], ["other", str(file), "--at", AT], ["prepare", str(file), "--at", AT, "--x"]):
        assert code(lambda argv=argv: asyncio.run(command.run(argv, io))) == "invalid_arguments", argv
    file.write_text("{")
    for name in (str(file), str(tmp_path / "none.json"), str(tmp_path)):
        with pytest.raises(DsiError) as e:
            asyncio.run(command.run(["prepare", name, "--at", AT], io))
        assert e.value.code == "input_unreadable" and str(tmp_path) not in str(e.value)


def test_an_admission_ends_with_its_review_date_and_one_that_fits_the_source_again_counts_again(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    o, c = Office(d.log), d.candidates()[0]
    id, other = record_id(c), framing_for(title="New title")
    o.admit(d.input(c))
    o.admit(d.input(c, framing=other))
    assert len(d.log.entries()) == 2
    for w, title in ((d.prepare(), framing_for()["title"]), (d.prepare(framings={**d.framings, id: other}), "New title")):
        assert line_of(w, id)["status"] == "admitted" and [r["title"] for r in releasable(w, d.log)] == [title]
    w = d.prepare(framings={**d.framings, id: framing_for(review_expires_at=AT)})
    assert line_of(w, id)["blockers"] == ["review_expired"] and [x["reason"] for x in w["propose_withdrawal"]] == ["review_expired"]


def test_a_decision_that_the_caller_wrote_admits_nothing_and_the_exporter_cannot_have_checked_the_rights(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    c = d.candidates()[0]
    x, id = d.input(c), record_id(c)
    y = {**x, "grant": {**x["grant"], "reviewer": " Synthetic-Exporter"}}

    def decide(z: Any) -> Any:
        return decision_for(admission_subject(candidate=c, grant=z["grant"], framing=z["framing"]))

    assert code(lambda: admit(**x, decision=decide(x), decision_id=1)) == "authentication_required"
    for o in ({}, {"simulated": True}):
        given = {**x, **o, "decision": decide(x), "context": {}, "authors": []}
        assert code(lambda given=given: logged_admission(d.log).admit(given)) == "authentication_required"
    assert d.log.entries() == []
    assert code(lambda: admit(**y, simulated=True, decision=decide(y), decision_id=1)) == "self_review"
    assert line_of(d.prepare(grants=[y["grant"]]), id)["blockers"] == ["exporter_reviewed_rights"]
    office = Office(d.log)
    assert office.admit(x)["status"] == "done" and d.log.records()[0]["data"]["decision_checked"] is True
    office.ledger.withdraw("owner-1")
    assert [r["reason"] for r in unproven_admissions(d.log.records(), **office.port())] == ["admission_reviewer_withdrawn"]


def test_a_log_that_was_edited_or_cut_is_refused(tmp_path: Path) -> None:
    """The log is evidence for the gate, so a changed or shorter log must not be read as the truth."""
    d = Desk(tmp_path)
    office = Office(d.log)
    for c in d.candidates():
        office.admit(d.input(c))
    files = sorted(f for f in (tmp_path / "admissions").rglob("*") if f.is_file() and f.suffix != ".lockdb")
    assert files
    for f in files:
        good = f.read_bytes()
        for bad in (good.replace(b"Bridges", b"Bridgez").replace(b"Prices", b"Pricez"), good[: len(good) // 2]):
            if bad == good:
                continue
            f.write_bytes(bad)
            with pytest.raises(DsiError):
                open_admission_log(dir=tmp_path / "admissions", watermark=tmp_path / "marks" / "admissions.json").entries()
        f.write_bytes(good)
    assert len(d.log.entries()) == 2
