"""The command for engineering memory and research gaps, on one private home with a signed synthetic release."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import CONTEXT, World, decision_in, now_ms
from approvals.test_approvals_command import Desk, refused
from knowledge.knowledge_support import HOUR, NONE, USE, Channel
from memory.memory_support import hexa, receipts_for, repair
from research.research_support import AT, gaps_of, src, v2
from samples import sample

from dsi_intelligence.approvals import command
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import EXIT
from dsi_intelligence.core.times import iso
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.access import open_access
from dsi_intelligence.memory.replay import replay_tasks
from dsi_intelligence.memory.store import open_memory
from dsi_intelligence.research.queue import open_queue


class Office(Desk):
    """The desk after its passage was admitted and released."""

    def __init__(self, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(world, tmp_path, monkeypatch)
        for kind, given in (("rights", self.rights), ("knowledge", self.knowledge)):
            assert self.apply(kind, given, world.approve(self.ask(kind, given)))[1]["status"] == "done"
        [self.record] = [e["record"] for e in self.log()]
        self.ch = Channel(tmp_path / "channel")
        self.ch.time = now_ms() - HOUR
        self.ch.keyring["test-key"]["not_after"] = "2099-01-01T00:00:00Z"
        self.store = self.ch.start([self.record])
        release = {
            "dir": str(self.ch.base / "release"), "watermark": str(self.ch.base / "mark" / "release.json"), "keyring": self.ch.keyring,
            "channel": "synthetic", **USE}
        common = {"release": release, "exclusion": {"version": "none"}, "context": CONTEXT}
        x = repair(proposed_by={"id": "actor.model"}, review_expires_at="2098-01-01T00:00:00Z", parents=[self.record["record_id"]])
        receipts = receipts_for(x)
        people = {"actor.model": "model-writer", **{r[k]["id"]: "host-1" for r in receipts for k in ("author", "verifier")}}
        self.memory = {"experience": x, "receipts": receipts, "people": people, **common}
        [gap] = gaps_of([src("a")], [v2("a")])
        self.queue().submit([gap], at=AT)
        self.gap = {"gap_id": gap["id"], "record_ids": [self.record["record_id"]], **common}

    def queue(self) -> Any:
        return open_queue(
            dir=self.home / "research" / "queue", watermark=self.home / "watermarks" / "research-queue.json", withdrawn=list,
            standing=self.world.service.reference_standing,
        )

    def read_memory(self) -> Any:
        return open_memory(
            attempts=self.home / "attempts", verified=self.home / "verified", watermarks=self.home / "watermarks", impact=create_impact_map(),
            revocations=lambda: {"sequence": 9, "withdrawn": []}, exclusion=NONE, standing=self.world.service.reference_standing,
        )

    def hits(self) -> list[Any]:
        return self.read_memory().lookup(as_of=iso(now_ms() + 1000))["hits"]

    def withdraw(self) -> None:
        self.ch.revoke(self.store, {"records": [{"record_id": self.record["record_id"], "reason_code": "incorrect"}]})

    def closed(self) -> list[str]:
        return [i["gap"]["id"] for i in self.queue().list(at=iso(now_ms()), status="closed")]


@pytest.fixture
def office(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Office:
    return Office(world, tmp_path, monkeypatch)


def test_an_experience_is_approved_and_is_in_the_memory_once(office: Office) -> None:
    asked = office.ask("memory", office.memory)
    assert (asked["operation"], asked["authors"]) == ("experience_admit", ["model-writer", "host-1"])
    assert not (office.home / "verified").exists(), "asking writes nothing"
    signed = office.world.approve(asked)
    code, out = office.apply("memory", office.memory, signed)
    assert (code, out["status"], out["code"], out["assurance"]) == (0, "done", None, "human-approval")
    [hit] = office.hits()
    assert (hit["id"], hit["authenticated"], hit["trust"]) == ("exp.clock", True, "reviewed")
    assert office.memory["experience"]["body"]["cause"]["text"] not in office.said
    code, out = office.apply("memory", office.memory, signed)
    assert (code, out["status"]) == (0, "already_done") and len(office.hits()) == 1


def test_an_experience_without_a_fitting_signature_is_not_in_the_memory(office: Office) -> None:
    signed = office.world.approve(office.ask("memory", office.memory))
    x = office.memory["experience"]
    assert office.apply("memory", {**office.memory, "experience": {**x, "scope": ["src/other.mjs"]}}, signed)[1]["code"] == "input_changed"
    assert office.apply("memory", office.memory, None)[1]["code"] == "decision_required"
    # The person who ran the checks is an author, under the registered name.
    own = {**office.memory, "people": dict.fromkeys(office.memory["people"], "owner-1")}
    code, out = office.apply("memory", own, office.world.approve(office.ask("memory", own)))
    assert (code, out["code"]) == (EXIT["refused"], "reviewer_is_author")
    assert office.hits() == []


def test_a_bad_experience_is_refused_before_anybody_signs_it(office: Office) -> None:
    m, at = office.memory, ("--at", iso(now_ms()))
    for code, change in (
        ("not_reproduced", {"receipts": m["receipts"][:2]}), ("memory_malformed", {"experience": {}}), ("person_not_registered", {"people": {}}),
        ("invalid_arguments", {"receipts": {}}), ("invalid_arguments", {"release": {}}), ("invalid_arguments", {"release": {**m["release"], "dir": "release"}}),
        ("source_not_found", {"release": {**m["release"], "dir": str(office.folder / "typo")}}),
    ):
        refused(office, code, "request", "memory", office.file("i.json", {**m, **change}), *at)
    assert not (office.folder / "typo").exists()


def test_a_withdrawn_source_stops_the_experience(office: Office) -> None:
    signed = office.world.approve(office.ask("memory", office.memory))
    office.withdraw()
    code, out = office.apply("memory", office.memory, signed)
    assert (code, out["status"], out["code"]) == (EXIT["refused"], "not_done", "input_withdrawn") and office.hits() == []


def test_a_gap_is_closed_once_by_a_person_who_did_not_make_the_answer(office: Office) -> None:
    asked = office.ask("gap", office.gap)
    assert (asked["operation"], sorted(asked["authors"])) == ("gap_close", ["host-1", "owner-2"])
    code, out = office.apply("gap", office.gap, office.world.approve(asked, by="owner-2"))
    assert (code, out["code"]) == (EXIT["refused"], "reviewer_is_author") and office.closed() == []
    signed = office.world.approve(asked)
    code, out = office.apply("gap", office.gap, signed)
    assert (code, out["status"], out["code"]) == (0, "done", None) and office.closed() == [office.gap["gap_id"]]
    assert office.apply("gap", office.gap, signed)[1]["status"] == "already_done"


def test_withdrawing_only_a_decision_hides_memory_and_reopens_a_gap_after_restart(office: Office) -> None:
    memory = office.world.approve(office.ask("memory", office.memory))
    gap = office.world.approve(office.ask("gap", office.gap))
    assert office.apply("memory", office.memory, memory)[1]["status"] == "done"
    assert office.apply("gap", office.gap, gap)[1]["status"] == "done"
    at = iso(now_ms() + 1_000)
    info = {"repo": office.memory["experience"]["repo"], "as_of": at}
    plan = {"plan_id": "plan.test", "memory_ids": ["exp.clock"], "as_of": at}
    repair_body = office.memory["experience"]["body"]
    task = {
        **info, "id": "replay.next", "task_id": "task.next", "base_sha": hexa("next-base", 40),
        "fingerprint": repair_body["fingerprint"], "true_cause": repair_body["cause"]["id"],
        "answer": {"patch_digest": hexa("next-patch"), "post_fix_sha": hexa("next-fix", 40)},
    }
    assert open_access(office.read_memory()).advice(**info)["status"] == "ok"
    assert open_access(office.read_memory()).check_plan(**plan)["status"] == "current"
    before = asyncio.run(replay_tasks(memory=office.read_memory(), tasks=[task]))
    assert before["valid"] and before["better"] == 1 and before["with_memory"]["right"] == 1
    office.world.revoke("approval", decision_in(memory)["id"])
    restarted = open_access(office.read_memory())
    assert restarted.advice(**info)["advice"] == []
    assert restarted.check_plan(**plan)["reasons"] == [{"id": "exp.clock", "status": "decision_withdrawn"}]
    after = asyncio.run(replay_tasks(memory=office.read_memory(), tasks=[task]))
    assert after["valid"] and after["task_digest"] == before["task_digest"] and after["with_memory"] == after["without_memory"]
    assert after["rows"][0]["hits"] == 0
    assert office.closed() == [office.gap["gap_id"]]
    office.world.revoke("approval", decision_in(gap)["id"])
    assert office.closed() == []
    [item] = office.queue().list(at=at)
    assert item["closure_status"] == "decision_withdrawn" and "record_ids" not in item
    assert office.store.revoked() == []
    assert office.apply("gap", office.gap, gap)[1]["status"] == "refused"
    renewed = {**office.gap, "context": {**office.gap["context"], "task_id": "task.new-gap-review"}}
    new_review = office.world.approve(office.ask("gap", renewed))
    assert office.apply("gap", renewed, new_review)[1]["status"] == "done"
    assert office.closed() == [office.gap["gap_id"]]


def test_architecture_packet_needs_its_own_independent_review_and_recovers_after_authority_outage(office: Office) -> None:
    x = {
        **office.memory["experience"], "id": "exp.architecture", "kind": "decision",
        "body": {"statement": "Use an immutable release pointer.", "rationale": "Readers need one generation.", "rejected_options": [],
                 "citations": [sample("citation")]},
    }
    review = {
        **office.memory["receipts"][1], "subject": {"kind": "packet", "digest": digest(x)}, "base_sha": x["body"]["citations"][0]["commit"],
    }
    proposed = {**office.memory, "experience": x, "receipts": [review]}
    refused(office, "independent_review_required", "request", "memory", office.file("missing-review.json", {**proposed, "receipts": []}), "--at", iso(now_ms()))
    signed = office.world.approve(office.ask("memory", proposed))
    assert office.apply("memory", proposed, signed)[1]["status"] == "done"
    at = iso(now_ms() + 1_000)
    query = {"repo": x["repo"], "as_of": at}
    available = True

    def standing(reference):
        return office.world.service.reference_standing(reference) if available else "authority_unavailable"

    m = open_memory(
        attempts=office.home / "attempts", verified=office.home / "verified", watermarks=office.home / "watermarks", impact=create_impact_map(),
        revocations=lambda: {"sequence": 9, "withdrawn": []}, exclusion=NONE, standing=standing,
    )
    access = open_access(m)
    assert access.advice(**query)["status"] == "ok"
    available = False
    assert access.advice(**query)["advice"] == []
    plan = {"plan_id": "plan.test", "memory_ids": [x["id"]], "as_of": at}
    assert access.check_plan(**plan)["reasons"] == [{"id": x["id"], "status": "decision_unknown"}]
    available = True
    assert access.check_plan(**plan)["status"] == "current"


def test_a_gap_needs_records_that_are_released_admitted_and_not_withdrawn(office: Office) -> None:
    at = ("--at", iso(now_ms()))
    for code, change in (
        ("closure_without_released_evidence", {"record_ids": ["doc.none"]}), ("closure_without_released_evidence", {"exclusion": None}),
        ("gap_not_open", {"gap_id": "gap.none"}), ("invalid_arguments", {"record_ids": []}), ("invalid_arguments", {"record_ids": "doc"}),
        ("invalid_arguments", {"gap_id": None}),
    ):
        refused(office, code, "request", "gap", office.file("i.json", {**office.gap, **change}), *at)
    signed = office.world.approve(office.ask("gap", office.gap))
    log = office.home / "research" / "admissions"
    shutil.move(log, office.folder / "log")
    refused(office, "admission_not_recorded", "request", "gap", office.file("i.json", office.gap), *at)
    shutil.move(office.folder / "log", log)
    office.withdraw()
    given, envelope = office.file("i.json", office.gap), office.file("e.json", signed)
    refused(office, "closure_without_released_evidence", "apply", "gap", given, "--envelope", envelope, *at, *office.places)
    assert office.closed() == []


def test_nothing_is_approved_after_the_end_of_the_notice(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    office = Office(world, tmp_path, monkeypatch)
    real = command.open_release_store
    monkeypatch.setattr(command, "open_release_store", lambda **o: real(**o, now=lambda: now_ms() + 48 * HOUR))
    for kind, given in (("memory", office.memory), ("gap", office.gap)):
        refused(office, "notice_expired", "request", kind, office.file("i.json", given), "--at", iso(now_ms()))
