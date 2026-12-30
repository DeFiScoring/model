"""The real services of this package behind the authority: knowledge, rights, memory and research gaps."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import CONTEXT, World, now_ms
from knowledge.knowledge_support import NONE, framing_for, grant_for, import_members, ports
from memory.memory_support import receipts_for, repair
from research.research_support import AT, gaps_of, src, v2

from dsi_intelligence.approvals.adapters import GapClosure, KnowledgeAdmission, MemoryAdmission, Rights
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.journal import Journal
from dsi_intelligence.core.times import iso
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.admissions import open_admission_log
from dsi_intelligence.knowledge.release.gate import build_proven_release, unproven_admissions
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.store import Memory, open_memory
from dsi_intelligence.research.queue import open_queue

PEOPLE = {"rights-owner": "owner-2", "rights-reviewer": "owner-1", "synthetic-exporter": "host-1", "owner-1": "owner-1", "owner-2": "owner-2"}
FAR = {"expires_at": "2099-01-01T00:00:00Z"}


def refused(code: str, fn: Any, *a: Any, **k: Any) -> None:
    with pytest.raises(DsiError) as e:
        fn(*a, **k)
    assert e.value.code == code


# Knowledge


def knowledge(w: World, tmp_path: Path, **o: Any) -> tuple[KnowledgeAdmission, Any, dict[str, Any]]:
    intake = open_store(tmp_path / "research")
    import_members(intake, [{"path": "a.md", "data": "Bridges can halt."}])
    [c] = list_candidates(intake)
    log = open_admission_log(dir=tmp_path / "log", watermark=tmp_path / "marks" / "log.json")
    # The reviewer of the rights is somebody else than the reviewer of the admission.
    grant = grant_for(c["citation"]["source_id"], reviewer="owner-1", granted_by="owner-2", **FAR)
    given = {
        "candidate": c, "grant": grant, "framing": framing_for(review_expires_at="2098-01-01T00:00:00Z"), "exclusion": NONE, "at": iso(now_ms()),
        **ports(intake), "context": CONTEXT, "authors": ["host-1", "owner-2"], "principal": PEOPLE.get,
    }
    return KnowledgeAdmission(w.service, log, **o), log, given


def test_a_signed_admission_is_written_once_and_its_record_can_be_released(world: World, tmp_path: Path) -> None:
    gate, log, given = knowledge(world, tmp_path)
    e = world.approve(gate.request_for(given))
    out = gate.admit(given, e)
    assert (out["status"], out["code"], out["result"]["class"]) == ("done", None, "admitted-knowledge")
    # The door is shut again after the call, also for the same envelope.
    refused("authenticator_context_missing", gate._door.authenticate, e, {"purpose": "knowledge_admit", "subject": {}, "at": given["at"]})
    assert gate.admit(given, e)["status"] == "already_done" and len(log.entries()) == 1
    [record] = log.records()
    assert record["data"]["decision_checked"] is True
    port = {"standing": world.service.standing, "admission_of": log.port()}
    release = {
        "channel": "synthetic", "generation": 1, "previous": None, "created_at": given["at"], "expires_at": iso(now_ms() + 86_400_000),
        "release_id": "rel_synthetic-1", "records": [record],
    }
    assert len(build_proven_release(**release, **port)["objects"]) == 1
    world.revoke("actor", "owner-1")
    assert unproven_admissions([record], **port) == [{"record_id": record["record_id"], "reason": "admission_reviewer_withdrawn"}]
    refused("admission_not_proven", build_proven_release, **release, **port)


def test_an_admission_without_a_fitting_signature_writes_nothing(world: World, tmp_path: Path) -> None:
    gate, log, given = knowledge(world, tmp_path)
    r = gate.request_for(given)
    e = world.approve(r)
    assert gate.admit(given, None)["code"] == "decision_required"
    assert gate.admit(given, world.approve(r, by="owner-2"))["code"] == "reviewer_is_author"
    changed = {**given, "framing": framing_for(title="Changed", review_expires_at="2098-01-01T00:00:00Z")}
    assert gate.admit(changed, e)["code"] == "input_changed"
    # A decision that the caller wrote, and the real envelope, both outside an operation.
    refused("authenticator_context_missing", gate._door.authenticate, e, {"purpose": "knowledge_admit", "subject": {}, "at": given["at"]})
    assert log.entries() == []


def test_the_rules_of_the_service_still_apply_to_a_signed_admission(world: World, tmp_path: Path) -> None:
    gate, log, given = knowledge(world, tmp_path)
    late = {**given, "grant": {**given["grant"], "expires_at": "2026-02-01T00:00:00Z"}}
    out = gate.admit(late, world.approve(gate.request_for(late)))
    assert (out["status"], out["code"], log.entries()) == ("not_done", "grant_not_in_force", [])


def test_an_admission_waits_for_a_signed_grant(world: World, tmp_path: Path) -> None:
    rights = Rights(world.service, PEOPLE.get)
    signed: dict[str, Any] = {}
    gate, log, given = knowledge(world, tmp_path, ready=lambda g: rights.problem(g["grant"], signed.get("request")))
    e = world.approve(gate.request_for(given))
    assert gate.admit(given, e) == {"status": "refused", "code": "grant_not_signed"}
    asked = rights.request_for(given["grant"], CONTEXT)
    signed.update(rights.grant(given["grant"], world.approve(asked), CONTEXT))
    assert signed["status"] == "done"
    # The first try did not use the decision.
    assert gate.admit(given, e)["status"] == "done" and len(log.entries()) == 1


def test_a_reason_that_appears_after_the_start_stops_the_admission(world: World, tmp_path: Path) -> None:
    answers = iter([None, "grant_withdrawn"])
    gate, log, given = knowledge(world, tmp_path, ready=lambda _: next(answers))
    out = gate.admit(given, world.approve(gate.request_for(given)))
    assert (out["status"], out["code"], log.entries()) == ("not_done", "grant_withdrawn", [])


def test_a_decision_is_not_given_for_another_purpose(world: World, tmp_path: Path) -> None:
    gate, _, given = knowledge(world, tmp_path)
    service = gate._log
    e = world.approve(gate.request_for(given))

    class Curious:
        subject_of, authors_of, probe = service.subject_of, service.authors_of, service.probe

        @staticmethod
        def admit(x: Any) -> None:
            x["authenticate"](e, {"purpose": "experience_admit", "subject": service.subject_of(given), "at": given["at"]})

    gate._log = Curious  # type: ignore[assignment]
    out = gate.admit(given, e)
    assert (out["status"], out["code"]) == ("not_done", "envelope_not_authorized")


# Rights


def test_only_the_named_reviewer_signs_a_grant_and_a_withdrawal_ends_it(world: World) -> None:
    rights, grant = Rights(world.service, PEOPLE.get), grant_for("src_" + "1" * 32, **FAR)
    other = {**grant, "granted_by": "synthetic-exporter"}
    out = rights.grant(other, world.approve(rights.request_for(other, CONTEXT), by="owner-2"), CONTEXT)
    assert (out["status"], out["code"]) == ("not_done", "signer_is_not_the_named_reviewer")
    assert rights.problem(other, out["request"]) == "grant_not_signed"
    done = rights.grant(grant, world.approve(rights.request_for(grant, CONTEXT)), CONTEXT)
    assert done["status"] == "done" and rights.problem(grant, done["request"]) is None
    wider = {**grant, "rights": {**grant["rights"], "training": True}}
    for wrong in (None, {}, {**done["request"], "operation": "knowledge_admit"}):
        assert rights.problem(grant, wrong) == "grant_not_signed"
    assert rights.problem(wider, done["request"]) == "grant_not_signed"
    refused("person_not_registered", rights.request_for, {**grant, "granted_by": "nobody"}, CONTEXT)
    world.revoke("actor", "owner-1")
    assert rights.problem(grant, done["request"]) == "reviewer_withdrawn"


# Memory


def memory(w: World, tmp_path: Path) -> MemoryAdmission:
    def open_(authenticate: Any, standing: Any) -> Memory:
        return open_memory(
            authenticate=authenticate, attempts=tmp_path / "attempts", verified=tmp_path / "verified", watermarks=tmp_path / "marks",
            impact=create_impact_map(), revocations=lambda: {"sequence": 1, "withdrawn": []}, exclusion=NONE, now=now_ms, standing=standing,
        )

    return MemoryAdmission(w.service, open_)


def test_an_experience_is_admitted_once_by_a_registered_person(world: World, tmp_path: Path) -> None:
    gate, x = memory(world, tmp_path), repair(proposed_by={"id": "model-writer"}, review_expires_at="2098-01-01T00:00:00Z")
    given = {"experience": x, "receipts": receipts_for(x), "context": CONTEXT, "authors": ["model-writer"], "at": iso(now_ms())}
    e = world.approve(gate.request_for(**{k: v for k, v in given.items() if k != "at"}))
    other = {**given, "experience": {**x, "scope": ["src/other.mjs"]}}
    assert gate.admit(e, **other)["code"] == "input_changed"
    refused("authenticator_context_missing", gate.memory.admit, experience=x, receipts=given["receipts"], decision=e, at=given["at"])
    out = gate.admit(e, **given)
    assert (out["status"], out["code"], out["result"]) == ("done", None, {"status": "admitted"})
    [hit] = gate.memory.lookup(as_of=iso(now_ms() + 1000))["hits"]
    assert (hit["id"], hit["trust"]) == (x["id"], "reviewed")
    assert gate.admit(e, **given)["status"] == "already_done"


def test_an_experience_that_was_written_before_a_failure_is_found(world: World, tmp_path: Path) -> None:
    gate, x = memory(world, tmp_path), repair(proposed_by={"id": "model-writer"}, review_expires_at="2098-01-01T00:00:00Z")
    given = {"experience": x, "receipts": receipts_for(x), "context": CONTEXT, "authors": ["model-writer"], "at": iso(now_ms())}
    real = gate.memory.admit

    def breaks(**k: Any) -> None:
        real(**k)
        raise OSError("synthetic")

    gate.memory.admit = breaks  # type: ignore[method-assign,assignment]
    out = gate.admit(world.approve(gate.request_for(**{k: v for k, v in given.items() if k != "at"})), **given)
    assert (out["status"], out["code"]) == ("done", "effect_failed")


# Research


def test_a_gap_is_closed_once_by_a_signed_review(world: World, tmp_path: Path) -> None:
    made = GapClosure(
        world.service,
        lambda check, standing: open_queue(
            dir=tmp_path / "queue", watermark=tmp_path / "marks" / "q.json", withdrawn=list, released=lambda _: True, authenticate=check, standing=standing,
        ),
        lambda gap, ids: ["model-writer"],
    )
    [gap] = gaps_of([src("a")], [v2("a")])
    made.queue.submit([gap], at=AT)
    given = {"gap_id": gap["id"], "record_ids": ["doc.new"], "context": CONTEXT, "at": iso(now_ms())}
    e = world.approve(made.request_for(**given))
    assert made.close(e, **{**given, "record_ids": ["doc.other"]})["code"] == "input_changed"
    refused("authenticator_context_missing", made.queue.close, gap_id=gap["id"], record_ids=["doc.new"], decision=e, at=given["at"])
    out = made.close(e, **given)
    assert (out["status"], out["code"], out["result"]) == ("done", None, {"closed": gap["id"]})
    assert made.close(e, **given)["status"] == "already_done"
    refused("gap_not_open", made.request_for, **{**given, "gap_id": "gap.unknown"})
    again = {**given, "record_ids": ["doc.other"]}
    late = made.close(world.approve(made.request_for(**again)), **again)
    assert (late["status"], late["code"]) == ("not_done", "gap_not_open")


def test_a_temporary_standing_outage_does_not_replace_a_closure(world: World, tmp_path: Path) -> None:
    available = True

    def standing(reference):
        return world.service.reference_standing(reference) if available else "authority_unavailable"

    made = GapClosure(
        world.service,
        lambda check, _: open_queue(
            dir=tmp_path / "queue", watermark=tmp_path / "marks" / "q.json", withdrawn=list, released=lambda _: True,
            authenticate=check, standing=standing,
        ),
        lambda gap, ids: ["model-writer"],
    )
    [gap] = gaps_of([src("a")], [v2("a")])
    made.queue.submit([gap], at=AT)
    given = {"gap_id": gap["id"], "record_ids": ["doc.first"], "context": CONTEXT, "at": iso(now_ms())}
    assert made.close(world.approve(made.request_for(**given)), **given)["status"] == "done"
    available = False
    revised = {**given, "record_ids": ["doc.second"]}
    out = made.close(world.approve(made.request_for(**revised)), **revised)
    assert (out["status"], out["code"]) == ("not_done", "closure_standing_unknown")
    available = True
    [current] = made.queue.list(at=given["at"], status="closed")
    assert current["record_ids"] == ["doc.first"]


def test_an_unbound_historical_closure_can_receive_a_fresh_review(world: World, tmp_path: Path) -> None:
    paths = {"dir": tmp_path / "queue", "watermark": tmp_path / "marks" / "q.json"}
    made = GapClosure(
        world.service,
        lambda check, standing: open_queue(**paths, withdrawn=list, released=lambda _: True, authenticate=check, standing=standing),
        lambda gap, ids: ["model-writer"],
    )
    [gap] = gaps_of([src("a")], [v2("a")])
    made.queue.submit([gap], at=AT)
    Journal(**paths).append({
        "type": "close", "gap_id": gap["id"], "record_ids": ["doc.old"], "decision_digest": "1" * 64, "authenticated": True, "at": AT,
    })
    given = {"gap_id": gap["id"], "record_ids": ["doc.new"], "context": CONTEXT, "at": iso(now_ms())}
    [unbound] = made.queue.list(at=given["at"], status="open")
    assert unbound["closure_status"] == "decision_unbound"
    assert made.close(world.approve(made.request_for(**given)), **given)["status"] == "done"
    [closed] = made.queue.list(at=given["at"], status="closed")
    assert closed["record_ids"] == ["doc.new"]
