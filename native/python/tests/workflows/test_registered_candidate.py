"""One real workflow, a supervised local fixture, and independently signed synthetic policy."""

from __future__ import annotations

import asyncio
import json
import os
import signal

import pytest
from approvals import test_sessions as worker_fixture
from approvals.approval_support import BIN as DSI_AUTHORITY_BIN
from inference.test_local import gone
from inference.trials.trial_support import PROGRAM as TRIAL_PROGRAM
from inference.trials.trial_support import Bench
from model_registry.registry_support import AUTHORS, context_for, file_of
from workflows.test_domain import GAVE, Client, Domain

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.inference.trials.trial import pin
from dsi_intelligence.model_registry.decisions import ModelDecisions
from dsi_intelligence.model_registry.registry import Model, Registry
from dsi_intelligence.specialists.profiles.catalog import profile
from dsi_intelligence.workflows import bundle, candidate, running
from dsi_intelligence.workflows.flow import Tape

ROLE = profile("liquidity-liquidation")
TASK = "liquidity_liquidation"
ANSWER = f"""
def workflow_answer(text):
    claim = {GAVE!r}
    label = next(block.split('"', 1)[0] for block in text.split('<evidence label="')[1:] if claim["quote"] in block)
    return {{"claims": [{{**claim, "evidence": [label]}}], "uncertainty": [], "missing": []}}

"""
PROGRAM = (TRIAL_PROGRAM.replace(b"def answer(c, body):", ANSWER.encode() + b"def answer(c, body):")
           .replace(b"if text in ANSWERS:", b"if True:")
           .replace(b'if MODE == "crash" and len(asked) > 5:', b'if MODE == "crash":')
           .replace(b"json.dumps(ANSWERS[text])", b"json.dumps(workflow_answer(text))"))


def sign_qualification(bench, *, decision_time, expires_at, task=TASK):
    """Sign both capability receipts for this fixture's exact specialist and artifact."""
    shelf = bench.shelf
    receipts = [shelf.receipt(capability=capability, measured_at=iso(decision_time - 1_000), expires_at=iso(expires_at + 1_000))
                for capability in ("financial-reasoning", "deterministic-tools")]
    statement = shelf.qualification(task_kind=task, issued_at=iso(decision_time), expires_at=iso(expires_at),
                                    max_context_tokens=4096, evidence=[digest(r) for r in receipts])
    decisions = ModelDecisions(bench.world.service)
    context = context_for("qualification")
    request = decisions.request_for("qualification", statement, context, AUTHORS, receipts=receipts)
    signed = bench.world.approve(request, statement={"authors": AUTHORS})
    recorded = decisions.record("qualification", statement, signed, context, AUTHORS, receipts=receipts)
    assert recorded["status"] == "done"
    shelf.qualifications.append({"statement": statement, "request": recorded["request"], "receipts": receipts})
    return statement


@pytest.fixture
def ready(repo, tmp_path, monkeypatch):
    workflow = Domain(repo, tmp_path)
    workflow.prepare()
    workflow.client = Client()
    monkeypatch.setattr(running, "connect", lambda *_args, **_kw: workflow.client)
    args = workflow.written()
    request = json.loads(workflow.base.joinpath("request.json").read_text())
    bench = Bench(tmp_path / "bench", context_tokens=4096, parallel=1)
    shelf = bench.shelf
    shelf.runtime["files"] = [file_of(shelf.server, "llama-server", PROGRAM)]
    (shelf.server / "llama-server").chmod(0o755)
    shelf.profile.update({
        "role": ROLE["role"].replace("-", "_"), "specialist": {"id": ROLE["id"], "version": 1, "digest": ROLE["digest"]},
        "tasks": [TASK, "triage"], "runtime": digest(shelf.runtime),
    })
    bench.admit()
    statement = sign_qualification(bench, decision_time=workflow.ch.time - 60_000, expires_at=workflow.ch.time + 60_000)

    rejected, reasons = shelf.open(bench.world, verify=False).qualification(shelf.model(), TASK, iso(workflow.ch.time))
    assert rejected is None and "synthetic" in reasons

    # Exercise signed standing, task and scope against the local policy fixture. Real registry eligibility still rejects all synthetic candidates.
    qualification = Registry.qualification

    class QualificationFixture(Model):
        @property
        def synthetic(self):
            return False

    def testing_qualification(registry, model, task, at):
        proxy = QualificationFixture(model.digest, model.profile, model.weights, model.adapter, model.runtime, model.prompt)
        return qualification(registry, proxy, task, at)

    monkeypatch.setattr(Registry, "qualification", testing_qualification)
    monkeypatch.setattr(candidate, "registry_from", lambda _: shelf.open(bench.world, verify=False))
    who = {"actor": "analyst", "role": ROLE["role"], "purpose": "answer", "task_id": f"task.workflow.{digest(request)}"}
    (bench.office.places["state"] / "sessions.json").write_text(json.dumps({bench.office.token: list(who.values())}))
    authority = bench.office.file(sessions=[{**who, "session": bench.office.token}])
    config = workflow.base / "registered.json"

    def run(*, cancel=False, **over):
        catalogue, places = shelf.write()
        config.write_text(json.dumps({
            "schema": candidate.SCHEMA, "catalogue": str(catalogue), "places": str(places), "min-version": "1",
            "model_id": shelf.profile["id"], "profile_digest": shelf.id, "registry_digest": shelf.open(bench.world, verify=False).digest,
            "system": None, "budget_bytes": 10**9, **over,
        }))
        async def watch():
            async with asyncio.timeout(30):
                while not bench.lines("asked"):
                    await asyncio.sleep(0.01)
            os.kill(os.getpid(), signal.SIGINT)

        async def invoke():
            call = workflow.command(*args, "--backend", str(config), "--authority", str(authority))
            if not cancel:
                return await call
            async with asyncio.TaskGroup() as group:
                group.create_task(watch())
                return await call

        result = workflow.read(*asyncio.run(invoke()))
        assert all(gone(int(pid)) for pid in bench.lines("pids"))
        assert bench.office.token not in str(result["files"])
        receipts = json.loads(result["files"]["receipts.json"])
        assert [r["id"].startswith("receipt.workflow.") for r in receipts].count(True) == 1
        result["replay_options"] = ("--backend", str(config), "--authority", str(authority))
        return result

    return workflow, bench, run, authority, statement


def test_registered_workflow_binds_the_answer_to_the_served_candidate_and_replays_offline(ready):
    workflow, bench, run, _, qualified = ready
    result = run()
    report = result["report"]
    assert report["status"] == "answered", (report, result["err"])
    assert report["answer"]["claims"][0]["text"] == GAVE["text"]
    recorded = json.loads(result["files"]["record.json"])
    [call] = recorded["replies"]
    receipt = call["reply"]["run"]["workflow_candidate"]
    assert receipt["parts"]["runtime"] == digest(bench.shelf.runtime)
    assert receipt["parts"]["weights"] == digest(bench.shelf.weights)
    assert receipt["tokenizer"] == bench.shelf.weights["tokenizer_sha256"]
    assert receipt["qualification"] == digest(qualified)
    assert report["registered_candidate"]["used"] == receipt
    assert len(bench.lines("asked")) == len(workflow.client.asked) == 1
    bench.mode("other-build")
    with pytest.raises(DsiError, match="candidate_replay_authority_required"):
        workflow.replay(result["bundle"])
    assert workflow.replay(result["bundle"], *result["replay_options"])[1]["same"]
    assert len(bench.lines("asked")) == 1
    assert run()["report"]["reason"] == "backend_identity_mismatch"
    assert len(bench.lines("asked")) == 1

    call["reply"]["text"] += " "
    files = {k: v for k, v in result["files"].items() if k != "manifest.json"}
    files["record.json"] = bundle.as_bytes(recorded)
    changed = bundle.save(result["dir"].parent, files)
    code, replay = workflow.replay(changed, *result["replay_options"])
    assert code == 4 and replay["reason"] == "model_receipt_identity_changed"


@pytest.mark.parametrize("when", ["before_replay", "before_output"])
def test_registered_replay_requires_current_worker_permission(ready, monkeypatch, when):
    workflow, bench, run, _, _ = ready
    result = run()
    assert result["report"]["status"] == "answered"
    if when == "before_replay":
        bench.office.halt()
    else:
        calculate = workflow.client.calculate

        def halt_after_calculation(*args, **kwargs):
            output = calculate(*args, **kwargs)
            bench.office.halt()
            return output

        monkeypatch.setattr(workflow.client, "calculate", halt_after_calculation)

    with pytest.raises(DsiError, match="candidate_replay_authority_denied"):
        workflow.replay(result["bundle"], *result["replay_options"])
    assert len(bench.lines("asked")) == 1
    assert len(workflow.client.asked) == (1 if when == "before_replay" else 2)


@pytest.mark.skipif(not DSI_AUTHORITY_BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority")
def test_installed_worker_authorizes_study_and_denies_its_replay_after_halt(ready, tmp_path, monkeypatch):
    workflow, bench, run, authority, _ = ready
    request = json.loads(workflow.base.joinpath("request.json").read_text())
    task = {"actor": "analyst", "role": ROLE["role"], "purpose": "study", "task_id": f"task.workflow.{digest(request)}"}
    monkeypatch.setattr(worker_fixture, "WHO", task)
    home = tmp_path / "installed-worker"
    home.mkdir()
    worker = worker_fixture.Rust(home)
    worker.pin(pin(bench.shelf.model()))
    authority.write_bytes(worker.file().read_bytes())

    original = run()
    assert original["report"]["status"] == "answered", original["report"]["reason"]
    assert worker.token not in str(original["files"])
    assert workflow.replay(original["bundle"], *original["replay_options"])[1]["same"]
    worker.halt()
    with pytest.raises(DsiError, match="candidate_replay_authority_denied"):
        workflow.replay(original["bundle"], *original["replay_options"])
    assert len(bench.lines("asked")) == 1


@pytest.mark.parametrize(("fault", "reason"), [
    ("profile", "candidate_identity_mismatch"),
    ("artifact", "candidate_artifacts_changed"),
    ("role", "candidate_session_missing"),
    ("session_task", "candidate_session_mismatch"),
    ("unrelated", "candidate_not_qualified"),
    ("revoked", "candidate_not_qualified"),
    ("expired", "candidate_not_qualified"),
])
def test_registered_workflow_refuses_substitution_before_inference(ready, fault, reason):
    workflow, bench, run, authority, qualification = ready
    override = {}
    if fault == "profile":
        override["profile_digest"] = "0" * 64
    elif fault == "artifact":
        bench.shelf.models.joinpath("tiny/tiny.gguf").write_bytes(b"substituted")
    elif fault in ("role", "session_task"):
        changed = json.loads(authority.read_text())
        if fault == "role":
            changed["sessions"][0]["role"] = "repository-analyst"
        else:
            changed["sessions"][0]["task_id"] = "task.workflow.another"
        authority.write_text(json.dumps(changed))
    elif fault == "revoked":
        bench.shelf.withdrawn.append(digest(qualification))
    else:
        bench.shelf.qualifications.clear()
        if fault == "unrelated":
            statement = {**qualification, "task_kind": "triage"}
            context = context_for("qualification")
            with pytest.raises(DsiError, match="unsupported_qualification_scope"):
                ModelDecisions(bench.world.service).request_for("qualification", statement, context, AUTHORS)
            # A stale catalogue entry for another task must not be borrowed by the workflow.
            request = request_of("model_qualify", "models", context, statement, AUTHORS)
            bench.shelf.qualifications.append({"statement": statement, "request": request})
        else:
            sign_qualification(bench, decision_time=workflow.ch.time - 120_000, expires_at=workflow.ch.time - 60_000)
    result = run(**override)
    assert result["report"]["reason"] == reason, (result["report"], result["err"])
    assert bench.lines("asked") == [] and bench.lines("pids") == []


def test_registered_cancellation_yields_one_terminal_receipt_and_ends_the_server(ready):
    _, bench, run, _, _ = ready
    bench.mode("hang")
    result = run(cancel=True)
    assert result["report"]["status"] == "cancelled", (result["report"], result["err"])
    assert result["report"]["answer"] is None
    assert len(bench.lines("asked")) == len(bench.lines("pids")) == 1


def test_worker_revocation_prevents_model_start(ready):
    _, bench, run, _, _ = ready
    bench.office.halt()
    result = run()
    assert (result["report"]["status"], result["report"]["reason"]) == ("refused", "candidate_authority_denied")
    assert bench.lines("asked") == bench.lines("pids") == []


def test_worker_revocation_after_model_response_redacts_the_answer(ready, monkeypatch):
    _, bench, run, _, _ = ready
    verify = Tape._candidate_reply

    def halt_after_recording(tape, response):
        verify(tape, response)
        bench.office.halt()

    monkeypatch.setattr(Tape, "_candidate_reply", halt_after_recording)
    result = run()
    assert (result["report"]["status"], result["report"]["reason"]) == ("refused", "candidate_authority_denied")
    assert result["report"]["answer"] is None
    assert json.loads(result["files"]["record.json"])["replies"] == []
    assert len(bench.lines("asked")) == len(bench.lines("pids")) == 1


def test_cancellation_during_final_authority_check_redacts_the_answer(ready, monkeypatch):
    _, bench, run, _, _ = ready

    async def cancel_before_confirmation(_candidate, _replies):
        os.kill(os.getpid(), signal.SIGINT)
        await asyncio.Future()

    monkeypatch.setattr(candidate.Candidate, "confirm", cancel_before_confirmation)
    result = run()
    assert (result["report"]["status"], result["report"]["reason"]) == ("cancelled", "cancelled")
    assert result["report"]["answer"] is None
    assert json.loads(result["files"]["record.json"])["replies"] == []
    assert len(bench.lines("asked")) == len(bench.lines("pids")) == 1


def test_interrupted_model_leaves_one_terminal_receipt(ready):
    _, bench, run, _, _ = ready
    bench.mode("crash")
    result = run()
    assert (result["report"]["status"], result["report"]["reason"]) == ("failed", "candidate_server_ended")
    assert result["report"]["answer"] is None
    assert json.loads(result["files"]["record.json"])["replies"] == []
    assert len(bench.lines("asked")) == len(bench.lines("pids")) == 1


@pytest.mark.parametrize(("field", "reason"), [
    ("parsed", "model_receipt_output_changed"),
    ("artifact_profile", "model_receipt_identity_changed"),
    ("runtime", "model_receipt_identity_changed"),
])
def test_registered_replay_refuses_changed_receipt_fields(ready, field, reason):
    workflow, bench, run, _, _ = ready
    original = run()
    assert original["report"]["status"] == "answered"
    files = {k: v for k, v in original["files"].items() if k != bundle.MANIFEST}
    recorded = json.loads(files["record.json"])
    [call] = recorded["replies"]
    if field == "parsed":
        call["reply"]["json"]["uncertainty"] = ["substituted parsed content"]
    elif field == "artifact_profile":
        call["reply"]["run"]["workflow_candidate"]["parts"]["profile"] = "0" * 64
    else:
        call["reply"]["run"]["workflow_candidate"]["runtime"]["version"] = "substituted-runtime"
    files["record.json"] = bundle.as_bytes(recorded)
    altered = bundle.save(original["dir"].parent, files)
    code, result = workflow.replay(altered, *original["replay_options"])
    assert (code, result["same"], result["reason"]) == (4, False, reason)
    assert len(bench.lines("asked")) == 1


def test_registered_receipt_cannot_be_replayed_as_an_unregistered_record(ready):
    workflow, bench, run, _, _ = ready
    original = run()
    assert original["report"]["status"] == "answered"
    files = {k: v for k, v in original["files"].items() if k != bundle.MANIFEST}
    record = json.loads(files["record.json"])
    del record["candidate"]
    record["schema"] = "dsi.workflow-record.v1"
    files["record.json"] = bundle.as_bytes(record)
    altered = bundle.save(original["dir"].parent, files)
    with pytest.raises(DsiError, match="record_malformed"):
        workflow.replay(altered)
    assert len(bench.lines("asked")) == len(workflow.client.asked) == 1


def test_replay_preserves_the_order_of_repeated_requests():
    from dsi_intelligence.workflows.flow import Replay, Tape

    async def rehearse():
        response = iter([{"ok": False, "error": {"code": "unavailable"}}, {"ok": False, "error": {"code": "cancelled"}}])
        captured = Tape(lambda: "2026-02-01T00:00:00.000Z", lambda **_: next(response))
        captured.now()
        request = {"messages": []}
        first, second = await captured.infer(**request), await captured.infer(**request)
        replay = Replay(captured.record())
        assert (await replay.infer(**request), await replay.infer(**request)) == (first, second)
        with pytest.raises(DsiError, match="model_request_changed"):
            await replay.infer(**request)

    asyncio.run(rehearse())
