"""One real workflow, a supervised local fixture, and independently signed synthetic policy."""

from __future__ import annotations

import asyncio
import json
import os
import signal

import pytest
from inference.test_local import gone
from inference.trials.trial_support import PROGRAM as TRIAL_PROGRAM
from inference.trials.trial_support import Bench
from model_registry.registry_support import AUTHORS, context_for, file_of
from workflows.test_domain import GAVE, Client, Domain

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.model_registry.decisions import ModelDecisions
from dsi_intelligence.model_registry.registry import Model, Registry
from dsi_intelligence.specialists.profiles.catalog import profile
from dsi_intelligence.workflows import bundle, candidate, running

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
           .replace(b"json.dumps(ANSWERS[text])", b"json.dumps(workflow_answer(text))"))


def sign_liquidity_qualification(bench, **over):
    # The fixture has no real evaluation or model. Exercise the two separate capabilities required by the current mapping.
    shelf = bench.shelf
    receipts = [
        shelf.receipt(capability=capability, measured_at="2019-12-31T00:00:00Z", expires_at="2099-01-02T00:00:00Z")
        for capability in ("financial-reasoning", "deterministic-tools")
    ]
    statement = shelf.qualification(
        **{"task_kind": TASK, "issued_at": "2020-01-01T00:00:00Z", "expires_at": "2099-01-01T00:00:00Z", "max_context_tokens": 4096,
           "evidence": [digest(r) for r in receipts], **over},
    )
    decisions = ModelDecisions(bench.world.service)
    context = context_for("qualification")
    request = decisions.request_for("qualification", statement, context, AUTHORS, receipts=receipts)
    out = decisions.record("qualification", statement, bench.world.approve(request, statement={"authors": AUTHORS}), context, AUTHORS, receipts=receipts)
    assert out["status"] == "done", out
    shelf.qualifications.append({"statement": statement, "request": out["request"], "receipts": receipts})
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
    statement = sign_liquidity_qualification(bench)
    rejected, reasons = shelf.open(bench.world, verify=False).qualification(shelf.model(), TASK, "2026-12-27T12:00:00Z")
    assert rejected is None and "synthetic" in reasons

    # Exercise signed standing, task and scope against the local policy fixture. Real registry eligibility still rejects all synthetic candidates.
    qualification = Registry.qualification

    def testing_qualification(registry, model, task, at):
        # Stand-in eligibility is simulated only for this call. Do not mutate the signed
        # runtime/weights documents: the registry now verifies their immutable identities.
        synthetic = Model.synthetic
        with monkeypatch.context() as rehearsal:
            rehearsal.setattr(Model, "synthetic", property(lambda m: False if m is model else synthetic.__get__(m, Model)))
            return qualification(registry, model, task, at)

    monkeypatch.setattr(Registry, "qualification", testing_qualification)
    verified = shelf.open(bench.world)
    assert verified.qualification(verified.find(shelf.profile["id"]), TASK, "2026-12-27T12:00:00Z") == (statement, [])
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
    assert workflow.replay(result["bundle"])[1]["same"]
    assert len(bench.lines("asked")) == 1
    assert run()["report"]["reason"] == "backend_identity_mismatch"
    assert len(bench.lines("asked")) == 1

    call["reply"]["text"] += " "
    files = {k: v for k, v in result["files"].items() if k != "manifest.json"}
    files["record.json"] = bundle.as_bytes(recorded)
    changed = bundle.save(result["dir"].parent, files)
    code, replay = workflow.replay(changed)
    assert code == 4 and replay["reason"] == "model_receipt_identity_changed"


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
    _, bench, run, authority, qualification = ready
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
            # Current policy will not issue a qualification for triage under this specialist.
            statement = {**qualification, "task_kind": "triage"}
            context = context_for("qualification")
            with pytest.raises(DsiError, match="unsupported_qualification_scope"):
                ModelDecisions(bench.world.service).request_for("qualification", statement, context, AUTHORS)
            # An old catalogue entry for another task must not be borrowed by the workflow.
            bench.shelf.qualifications.append({"statement": statement, "request": request_of("model_qualify", "models", context, statement, AUTHORS)})
        else:
            sign_liquidity_qualification(bench, expires_at="2021-01-01T00:00:00Z")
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
