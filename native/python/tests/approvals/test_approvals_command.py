"""The command, from a file in the research store to an entry in the admission log."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from approvals.approval_support import CONTEXT, Rust, StandIn, World, now_ms
from knowledge.knowledge_support import framing_for, grant_for, import_members

from dsi_intelligence.approvals import command
from dsi_intelligence.core.errors import EXIT, DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.admissions import open_admission_log
from dsi_intelligence.knowledge.release.record import record_id

PEOPLE = {"rights-owner": "owner-2", "rights-reviewer": "owner-1", "synthetic-exporter": "host-1"}
TEXT = "Bridges can halt."


class Desk:
    """An operator with a private home, one imported passage and an authority."""

    def __init__(self, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.world, self.home, self.folder = world, tmp_path / "home", tmp_path
        store = open_store(self.home / "research")
        import_members(store, [{"path": "a.md", "data": TEXT}])
        [c] = list_candidates(store)
        self.grant = grant_for(c["citation"]["source_id"], expires_at="2099-01-01T00:00:00Z")
        self.rights = {"grant": self.grant, "context": CONTEXT, "people": PEOPLE}
        self.knowledge = {
            "record_id": record_id(c), "grant": self.grant, "grant_context": CONTEXT, "framing": framing_for(review_expires_at="2098-01-01T00:00:00Z"),
            "exclusion": {"version": "none"}, "context": CONTEXT, "people": {**PEOPLE, "owner-1": "owner-1", "owner-2": "owner-2"},
        }
        self.places = ["--program", "/nowhere/dsi-authority", "--state", "/s", "--anchor", "/a", "--policy", "/p", "--tools", "/t"]
        if isinstance(world, Rust):
            from approvals.approval_support import BIN

            files = [str(x) for pair in world.files.items() for x in pair]
            self.places = ["--program", str(BIN), *files, "--tools", str(world.root / "tools.json")]
        elif isinstance(world, StandIn):
            monkeypatch.setattr(command, "connect", lambda **_: world.service)

    def file(self, name: str, value: Any) -> str:
        (self.folder / name).write_text(json.dumps(value))
        return str(self.folder / name)

    def run(self, *argv: str) -> tuple[int, Any]:
        said: list[str] = []
        code = asyncio.run(command.run(argv, SimpleNamespace(out=said.append, env={"DSI_HOME": str(self.home)})))
        self.said = "".join(said)
        return code, json.loads(self.said)

    def ask(self, kind: str, given: Any) -> Any:
        return self.run("request", kind, self.file("input.json", given), "--at", iso(now_ms()))[1]

    def apply(self, kind: str, given: Any, envelope: Any) -> tuple[int, Any]:
        names = self.file("input.json", given), "--envelope", self.file("envelope.json", envelope)
        return self.run("apply", kind, *names, "--at", iso(now_ms()), *self.places)

    def log(self) -> list[Any]:
        return open_admission_log(dir=self.home / "research" / "admissions", watermark=self.home / "watermarks" / "admissions.json").entries()


@pytest.fixture
def desk(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return Desk(world, tmp_path, monkeypatch)


def test_a_grant_and_then_a_passage_are_approved_and_the_passage_is_in_the_log_once(desk: Desk) -> None:
    signed = desk.world.approve(desk.ask("knowledge", desk.knowledge))
    # The rights come first.
    code, out = desk.apply("knowledge", desk.knowledge, signed)
    assert (code, out["status"], out["code"]) == (EXIT["refused"], "refused", "grant_not_signed") and desk.log() == []
    code, out = desk.apply("rights", desk.rights, desk.world.approve(desk.ask("rights", desk.rights)))
    assert (code, out["status"], out["assurance"]) == (0, "done", "human-approval")
    code, out = desk.apply("knowledge", desk.knowledge, signed)
    assert (code, out["status"], out["code"]) == (0, "done", None)
    assert TEXT not in desk.said and [e["record"]["data"]["text"] for e in desk.log()] == [TEXT]
    code, out = desk.apply("knowledge", desk.knowledge, signed)
    assert (code, out["status"]) == (0, "already_done") and len(desk.log()) == 1


def test_a_withdrawn_grant_another_input_and_a_missing_signature_admit_nothing(desk: Desk) -> None:
    desk.apply("rights", desk.rights, desk.world.approve(desk.ask("rights", desk.rights)))
    signed = desk.world.approve(desk.ask("knowledge", desk.knowledge))
    other = {**desk.knowledge, "framing": {**desk.knowledge["framing"], "title": "Changed"}}
    assert desk.apply("knowledge", other, signed)[1]["code"] == "input_changed"
    assert desk.apply("knowledge", desk.knowledge, None)[1]["code"] == "decision_required"
    desk.world.revoke("actor", "owner-1")
    assert desk.apply("knowledge", desk.knowledge, signed)[1]["code"] == "reviewer_withdrawn"
    assert desk.log() == []


def refused(desk: Desk, code: str, *argv: str) -> DsiError:
    with pytest.raises(DsiError) as e:
        desk.run(*argv)
    assert e.value.code == code
    return e.value


def test_every_place_is_named_and_nothing_has_a_default(desk: Desk) -> None:
    file, envelope = desk.file("i.json", desk.rights), desk.file("e.json", {})
    full = ["apply", "rights", file, "--at", iso(now_ms()), "--envelope", envelope, *desk.places]
    for name in ("envelope", "program", "state", "anchor", "policy", "tools"):
        i = full.index(f"--{name}")
        assert refused(desk, "option_required", *full[:i], *full[i + 2 :]).detail == f"--{name}"
    i = full.index("--at")
    refused(desk, "invalid_arguments", *full[:i], *full[i + 2 :])
    refused(desk, "invalid_arguments", "request", "memory", file, "--at", iso(now_ms()))
    refused(desk, "invalid_arguments", "request", *full[1:])


def test_a_malformed_input_and_an_unknown_person_or_passage_are_refused(desk: Desk) -> None:
    at = ("--at", iso(now_ms()))
    bad = (
        {}, [], {**desk.rights, "more": 1}, {**desk.rights, "context": {}}, {**desk.rights, "people": {"a": 1}}, {**desk.rights, "grant": None},
        {**desk.rights, "context": {**CONTEXT, "authors": ["x"]}},
    )
    for given in bad:
        refused(desk, "invalid_arguments", "request", "rights", desk.file("i.json", given), *at)
    refused(desk, "input_unreadable", "request", "rights", str(desk.folder / "none.json"), *at)
    k = desk.knowledge
    for code, change in (
        ("candidate_not_current", {"record_id": "doc.none"}), ("person_not_registered", {"people": {"rights-owner": "owner-2"}}),
        ("grant_malformed", {"grant": {}}), ("invalid_arguments", {"exclusion": {"version": "x", "ids": "abc"}}),
    ):
        refused(desk, code, "request", "knowledge", desk.file("i.json", {**k, **change}), *at)
    # Without a list from the evaluation owner, everything counts as evaluation material.
    desk.apply("rights", desk.rights, desk.world.approve(desk.ask("rights", desk.rights)))
    blind = {**k, "exclusion": None}
    code, out = desk.apply("knowledge", blind, desk.world.approve(desk.ask("knowledge", blind)))
    assert (code, out["status"]) == (EXIT["refused"], "not_done") and desk.log() == []


def test_whoever_granted_the_rights_cannot_admit_the_passage(desk: Desk) -> None:
    desk.apply("rights", desk.rights, desk.world.approve(desk.ask("rights", desk.rights)))
    asked = desk.ask("knowledge", desk.knowledge)
    assert sorted(asked["authors"]) == ["host-1", "owner-2"]
    code, out = desk.apply("knowledge", desk.knowledge, desk.world.approve(asked, by="owner-2"))
    assert (code, out["code"]) == (EXIT["refused"], "reviewer_is_author") and desk.log() == []
