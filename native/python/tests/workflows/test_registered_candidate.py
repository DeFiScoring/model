"""One real workflow, a supervised local fixture, and independently signed synthetic policy."""

from __future__ import annotations

import asyncio
import json
import os
import signal

import pytest
from approvals.approval_support import now_ms
from domain_tools.world import World, needs_programs
from inference.test_local import gone
from inference.trials.trial_support import PROGRAM as TRIAL_PROGRAM
from inference.trials.trial_support import Bench
from model_registry.registry_support import AUTHORS, context_for, file_of
from workflows.test_domain import GAVE, Client, Domain
from workflows.workflow_support import MINUTE

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference.providers.loopback import LoopbackProvider
from dsi_intelligence.inference.trials import machine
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
           .replace(b"json.dumps(ANSWERS[text])", b"json.dumps(workflow_answer(text))")
           .replace(b'note("pids", str(os.getpid()))', b"""
note("pids", str(os.getpid()))
if MODE == "exit-once" and not os.path.exists(os.path.join(HERE, "first-exit")):
    note("first-exit", "yes")
    os._exit(7)
if MODE == "exit-always":
    os._exit(7)
""", 1)
           .replace(b'    asked.append(1)', b"""
    asked.append(1)
    if MODE == "grow-and-wait":
        kept.append(b"x" * 250_000_000)
        c.recv(1)
        return
""")
           .replace(b'    head(c, "text/event-stream")', b"""
    head(c, "text/event-stream")
    if MODE == "tool-call":
        event(c, {"model": body["model"], "choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"name": "unapproved", "arguments": "{}"}}
        ]}}]})
""")
           .replace(b'"n_ctx": int', b'"n_ctx": 64 if MODE == "wrong-context" else int')
           .replace(b'"prompt_tokens": 40', b'"prompt_tokens": 4096 if MODE == "overreported-context" else 40')
           .replace(b'    return {\n        "build_info"', b'''
    note("context", ARGS["--ctx-size"])
    note("gpu-layers", ARGS.get("--n-gpu-layers", "auto"))
    return {
        "build_info"'''))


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
def ready(repo, tmp_path, monkeypatch, request):
    options = getattr(request, "param", {}).copy()
    approved_context = options.pop("approved_context", 4096)
    if options.pop("native_calculator", False):
        workflow = Domain(repo, tmp_path, now=now_ms() // MINUTE * MINUTE)
        office = tmp_path / "domain-office"
        office.mkdir()
        world = World(office)
        workflow.pin = json.loads(world.places["tools"].read_text())["domain-tools"]["digest"]
        workflow.tools_file = str(world.file())
    else:
        workflow = Domain(repo, tmp_path)
        workflow.client = Client()
        monkeypatch.setattr(running, "connect", lambda *_args, **_kw: workflow.client)
    workflow.prepare()
    args = workflow.written(**options)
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
    statement = sign_liquidity_qualification(bench, max_context_tokens=approved_context)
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

    def run(*, cancel=False, expire_at=None, **over):
        catalogue, places = shelf.write()
        config.write_text(json.dumps({
            "schema": candidate.SCHEMA, "catalogue": str(catalogue), "places": str(places), "min-version": "1",
            "model_id": shelf.profile["id"], "profile_digest": shelf.id, "registry_digest": shelf.open(bench.world, verify=False).digest,
            "system": None, "budget_bytes": 10**9, **over,
        }))
        async def watch():
            async with asyncio.timeout(30):
                while not bench.lines(expire_at or "asked"):
                    await asyncio.sleep(0.01)
            if expire_at is None:
                os.kill(os.getpid(), signal.SIGINT)
            else:
                loop = asyncio.get_running_loop()
                original_time = loop.time
                # Expire the original answer deadline only after the backend reached the selected stage.
                monkeypatch.setattr(loop, "time", lambda: original_time() + request["limits"]["answer_ms"] / 1000)

        async def invoke():
            call = workflow.command(*args, "--backend", str(config), "--authority", str(authority))
            if not cancel and expire_at is None:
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
    assert receipt["admission"] == digest(bench.shelf.admissions[0]["statement"])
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


@pytest.mark.parametrize(("fault", "reason"), [
    ("operator-budget", "candidate_over_budget"),
    ("host-room", "candidate_memory_not_free"),
    ("unmeasurable-room", "candidate_host_memory_unknown"),
    ("missing-execute", "candidate_runtime_not_executable"),
])
def test_local_runtime_preflight_refuses_before_launch(ready, monkeypatch, fault, reason):
    _, bench, run, _, _ = ready
    override = {}
    if fault == "operator-budget":
        override["budget_bytes"] = 1
    elif fault == "missing-execute":
        (bench.shelf.server / "llama-server").chmod(0o644)
    else:
        monkeypatch.setattr(machine, "free_memory", lambda: 1 if fault == "host-room" else None)
    result = run(**override)
    assert (result["report"]["status"], result["report"]["reason"]) == ("refused", reason)
    assert bench.lines("pids") == bench.lines("asked") == []


@pytest.mark.parametrize(("mode", "status", "reason", "starts", "calls"), [
    ("exit-once", "answered", "claims_need_a_reader", 2, 1),
    ("exit-always", "failed", "backend_unavailable", 2, 0),
    ("wrong-context", "refused", "backend_identity_mismatch", 1, 0),
    ("prose", "failed", "inference_malformed_output", 1, 1),
    ("tool-call", "refused", "candidate_unexpected_tool_call", 1, 1),
    ("overreported-context", "refused", "candidate_context_exceeded", 1, 1),
    ("grow-and-wait", "refused", "candidate_memory_reservation_exceeded", 1, 1),
])
def test_startup_retry_is_bounded_and_never_resends_a_prompt(ready, mode, status, reason, starts, calls):
    _, bench, run, _, _ = ready
    bench.mode(mode)
    result = run()
    assert (result["report"]["status"], result["report"]["reason"]) == (status, reason)
    assert len(bench.lines("pids")) == starts and len(bench.lines("asked")) == calls
    if mode == "exit-once":
        assert result["report"]["registered_candidate"]["used"]["startup_attempts"] == 2
    else:
        assert not (result["report"]["answer"] or {}).get("claims")
        assert "unapproved" not in str(result["files"])


def test_startup_timeout_is_terminal(ready):
    _, bench, run, _, _ = ready
    bench.mode("never-ready")
    result = run(expire_at="pids")
    assert (result["report"]["status"], result["report"]["reason"]) == ("failed", "deadline_exceeded")
    assert len(bench.lines("pids")) == 1 and not bench.lines("asked")


def test_live_withdrawal_after_startup_denies_dispatch_and_later_run(ready, monkeypatch):
    _, bench, run, _, _ = ready
    capabilities = LoopbackProvider.capabilities

    async def withdrawn(self, **kw):
        reply = await capabilities(self, **kw)
        bench.world.revoke("approval", f"decision.n{bench.world.count}")
        return reply

    monkeypatch.setattr(LoopbackProvider, "capabilities", withdrawn)
    first, second = run(), run()
    assert first["report"]["status"] == second["report"]["status"] == "refused"
    assert first["report"]["reason"] == second["report"]["reason"] == "candidate_not_qualified"
    assert first["report"]["answer"] is None
    assert len(bench.lines("pids")) == 1 and not bench.lines("asked")


@pytest.mark.parametrize("ready", [{"approved_context": 2048}], indirect=True)
def test_serving_slot_cannot_exceed_approved_context_and_cpu_budget(ready):
    _, bench, run, _, _ = ready
    result = run()
    used = result["report"]["registered_candidate"]["used"]
    assert used is not None, result["report"]
    assert 0 < used["context_tokens"] <= 2048
    assert bench.lines("context") == [str(used["context_tokens"])]
    assert bench.lines("gpu-layers") == ["0"]


def test_generation_cannot_restart_the_workflow_deadline(ready):
    _, bench, run, _, _ = ready
    bench.mode("hang")
    result = run(expire_at="asked")
    assert (result["report"]["status"], result["report"]["reason"]) == ("failed", "deadline_exceeded")
    assert len(bench.lines("pids")) == len(bench.lines("asked")) == 1


@needs_programs
@pytest.mark.parametrize("ready", [{"native_calculator": True}], indirect=True)
def test_registered_transport_binds_native_calculation_to_workflow_receipt(ready):
    workflow, bench, run, _, _ = ready
    result = run()
    report = result["report"]
    assert report["status"] == "answered", (report, result["err"])
    calculation = json.loads(result["files"]["calculation.ndjson"])
    assert calculation["output"]["amount_out"] == "90"
    assert calculation["origin"]["schema"] == "dsi.domain-receipt/1"
    assert report["registered_candidate"]["used"]["startup_attempts"] == 1
    assert report["answer"]["claims"][0]["text"] == GAVE["text"]
    assert workflow.replay(result["bundle"])[1]["same"]
    assert len(bench.lines("asked")) == 1
