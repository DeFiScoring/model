"""External benchmark worker running only installed native code and synthetic controls."""

import asyncio
import hashlib
import json
import os
import platform
import sys
import time
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import dsi_intelligence
from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import digest, loads, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.kit import is_int
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.gateway import create_gateway
from dsi_intelligence.inference.ports import PORTS, aborted
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.inference.scope import current_scope
from dsi_intelligence.inference.trials.receipt import check_receipt
from dsi_intelligence.telemetry.ledger import open_ledger
from dsi_intelligence.telemetry.meter import create_meter

PROTOCOL = "dsi.benchmark-process.v1"
MODEL = "bench-control"
MODEL_DIGEST = digest({"model": MODEL, "reply": "stand-in"})
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["fixture"], "properties": {"fixture": {"const": "stand-in"}}}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def installed():
    root = Path(dsi_intelligence.__file__).parent
    code = [p for p in root.rglob("*") if p.is_file() and p.suffix in (".py", ".json")]
    return {"runtime_sha256": digest({str(p.relative_to(root)): sha(p) for p in code}), "worker_sha256": sha(Path(__file__)), "executable_sha256": sha(Path(sys.executable))}


def peak():
    if not Path("/proc/self/status").is_file():
        return None
    status = Path("/proc/self/status").read_text("ascii")
    return next((int(line.split()[1]) * 1024 for line in status.splitlines() if line.startswith("VmHWM:") and line.split()[-1] == "kB"), None)


def visible_cpus():
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()


def allow(permission):
    return {
        "schema": "dsi.decision.v1",
        "id": f"decision.benchmark.{uuid4()}",
        "kind": "permission",
        "subject": {"kind": "permission", "digest": digest(permission)},
        "outcome": "allow",
        "reason": "synthetic_benchmark",
        "decided_by": {"id": "tool.bench-policy", "role": "security-reviewer", "kind": "tool"},
        "policy_digest": digest("public scripted fixture only"),
        "evidence_ids": [],
        "decided_at": permission["requested_at"],
        "expires_at": permission["expires_at"],
    }


def gate(meter, provider, parallel, context):
    budget = {"max_tokens": 1_000_000, "max_wall_ms": 1_000_000, "max_steps": 1024}
    memory = {"memory_bytes": 64_000_000, "machine": "machine.bench"}
    meter = create_meter(ledger=meter, pools={"inference": memory}, task_budget=budget, run_budget=budget)
    return create_gateway(
        upstream=PORTS,
        providers=[provider],
        models=[{"provider": provider.id, "model_id": MODEL, "digest": MODEL_DIGEST, "synthetic": True, "shared_bytes": 1000, "own_bytes_per_token": 16}],
        registry=[
            {
                "model_id": MODEL,
                "digest": MODEL_DIGEST,
                "licence_qualified": True,
                "revoked": False,
                "risk_ceiling": "low",
                "max_context_tokens": context,
                "memory_mb": 1,
                "capabilities": {"triage": {"qualified": True, "evidence_ref": "scripted_fixture"}},
            }
        ],
        hardware={"memory_mb_available": 64},
        limits={"max_concurrent": parallel, "max_queued": 32},
        broker=SimpleNamespace(authorize=allow),
        meter=meter,
        authorize_model=lambda _, m: m == MODEL,
    )


def _integer(spec, key, default, low, high):
    value = spec.get(key, default)
    if not is_int(value, low) or value > high:
        raise ValueError(f"invalid_{key}")
    return value


STATEMENT = "The synthetic vault requires independent review."
REPLY = {"claims": [{"text": STATEMENT, "quote": STATEMENT, "evidence": ["E1"]}], "uncertainty": [], "missing": []}
NOW = "2026-01-01T00:00:00Z"


@lru_cache(maxsize=1)
def assistant_ports():
    """Keep process startup for runtime-only and receipt commands free of claim-rule compilation."""
    from dsi_intelligence.assistant.ask import ask
    from dsi_intelligence.assistant.specialists import challenge, computed_source

    return ask, challenge, computed_source


async def assistant_check(infer, source=None, question="What review does the synthetic vault require?", *, review=None):
    ask, challenge, computed_source = assistant_ports()
    repo, revision = "example/synthetic", "a" * 40
    citation = {
        "schema": "dsi.citation.v1",
        "kind": "git",
        "repo": repo,
        "commit": revision,
        "path": "fixture.txt",
        "blob": "b" * 40,
        "start_line": 1,
        "end_line": 1,
        "start_byte": 0,
        "end_byte": len(STATEMENT),
        "span_sha256": sha256(STATEMENT),
    }
    evidence = {
        "schema": "dsi.evidence.v1",
        "id": "evidence.bench",
        "kind": "source-code",
        "trust": "deterministic",
        "admission": "admitted",
        "classification": "public",
        "summary": "Public synthetic fixture",
        "content_digest": sha256(STATEMENT),
        "citations": [citation],
        "produced_by": {"id": "tool.bench-fixture", "role": "test-simulation-engineer", "kind": "tool"},
        "produced_at": NOW,
        "parents": [],
    }
    source = source or computed_source([{"evidence": evidence, "text": STATEMENT, "proposal": None}])
    query = {"repo": repo, "revision": revision, "release": "none", "question": question}
    ctx = {"started_at": NOW, "clock": lambda: NOW, "environment": {"platform": sys.platform, "runtime": sys.version.split()[0], "isolation": "process", "network": "denied"}}
    answer = await ask(query, source=source, infer=infer, ctx=ctx, literal_needs_reader=True)
    if review is None or answer["status"] != "answered":
        return answer
    challenged = await challenge(answer, {"evidence.bench": STATEMENT}, infer=review, at=NOW, expires_at="2026-01-02T00:00:00Z", query=query, ctx=ctx, classification="public")
    return {**challenged["answer"], "review_status": challenged["status"]}


async def run_controls(action, spec):
    if spec.get("synthetic") is not True:
        raise ValueError("scripted_spec_required")
    parallel = _integer(spec, "parallel", 1, 1, 8)
    count = _integer(spec, "requests", 8, 1, 64)
    context = _integer(spec, "context_tokens", 2048, 128, 4096)
    delay = _integer(spec, "delay_ms", 3, 0, 100)
    ready = asyncio.Event()
    persist = TemporaryDirectory(prefix="dsi-benchmark-")
    ledger = open_ledger(file=Path(persist.name) / "meter.jsonl")
    assistant = action in ("rates", "specialists")
    if assistant:
        assistant_ports()
    payload = json.dumps(REPLY) if assistant else '{"fixture":"stand-in"}'
    provider = create_scripted_provider(model={"id": MODEL, "context_tokens": context, "max_output_tokens": 128}, respond=lambda _: payload, latency_ms=delay)
    g = gate(ledger, provider, parallel, context)
    outcomes = Counter()
    samples = []

    async def once(i, *, kind="normal", signal=None):
        task = {
            "task_id": f"task.bench.{i}",
            "attempt": 0,
            "kind": "triage",
            "risk": "low",
            "classification": "public",
            "actor": {"id": "model.bench", "role": "repository-analyst", "kind": "model"},
        }
        length = context * 4 if kind == "overflow" else _integer(spec, "input_bytes", 128, 0, 16_384)
        question = {"messages": [{"role": "user", "content": "synthetic evidence " + "x" * length}], "max_output_tokens": 32, "timeout_ms": 2000, "schema": SCHEMA}
        t0 = time.monotonic_ns()
        answer = None
        if assistant:

            async def infer(*, messages, schema, classification, role):
                nonlocal given
                request = {**question, "messages": messages, "schema": schema, "max_output_tokens": 128}
                given = await g.submit({**task, "classification": classification, "actor": {**task["actor"], "role": role}}, request)
                return given

            given = {"ok": False, "error": {"code": "no_inference"}}
            answer = await assistant_check(infer)
        else:
            given = await g.submit(task, question, signal=signal)
        ms = (time.monotonic_ns() - t0) / 1_000_000
        status = "completed" if given["ok"] else given["error"]["code"]
        outcomes[status if status in ("completed", "cancelled") else "rejected" if status in ("context_exceeded", "queue_full") else "failed"] += 1
        samples.append(
            {
                "index": i,
                "code": status,
                "wall_ms": ms,
                "prompt_tokens": given.get("tokens_in"),
                "output_tokens": given.get("tokens_out"),
                "checked": given.get("json") == {"fixture": "stand-in"} if answer is None else answer["status"] == "answered",
                "assistant_receipt_digest": digest(answer["receipt"]) if answer is not None else None,
            }
        )
        return status

    async def cancel_case():
        generate = provider.generate

        async def hold(call, *, signal=None):
            ready.set()
            await aborted(signal)
            raise InferenceError("cancelled")

        provider.generate = hold
        token = CancelToken()
        pending = asyncio.create_task(once(count + 1, signal=token))
        try:
            await asyncio.wait_for(ready.wait(), 2)
            stop = time.monotonic_ns()
            token.cancel()
            await pending
            caller_ms = (time.monotonic_ns() - stop) / 1_000_000
            await g.idle()
            return {"caller_free_ms": caller_ms, "quiescent_ms": (time.monotonic_ns() - stop) / 1_000_000}
        finally:
            token.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            provider.generate = generate

    started = time.monotonic_ns()
    try:
        for i in range(0, count, parallel):
            await asyncio.gather(*(once(j) for j in range(i, min(i + parallel, count))))
        checks = {}
        if action == "reliability":
            checks["overflow_refused"] = await once(count, kind="overflow") == "context_exceeded"
            checks["cancellation"] = await cancel_case()
        await g.idle()
        events = ledger.events()
        settlements = [e for e in events if e["kind"] == "settle"]
        return {
            "submitted": len(samples),
            "outcomes": dict(outcomes),
            "parallel": parallel,
            "context_tokens": context,
            "model_digest": MODEL_DIGEST,
            "ledger_reservations": sum(e["kind"] == "reserve" for e in events),
            "ledger_settlements": len(settlements),
            "tokens_charged": sum(e["tokens_charged"] for e in settlements),
            "open_reservations": g.snapshot()["meter"]["open"],
            "measurements": samples,
            "checks": checks,
            "work_ms": (time.monotonic_ns() - started) / 1_000_000,
        }
    finally:
        g.close()
        ledger.close()
        persist.cleanup()


def mixed_identity():
    limits = {}
    for name in ("cpu.max", "memory.max"):
        try:
            limits[name] = (Path("/sys/fs/cgroup") / name).read_text("ascii").strip()
        except OSError:
            limits[name] = None
    allowance = (limits["cpu.max"] or "max 1").split()
    quota = int(allowance[0]) * 1000 // int(allowance[1]) if len(allowance) == 2 and allowance[0].isdigit() and allowance[1].isdigit() else None
    memory = limits["memory.max"]
    cpus = visible_cpus()
    host = digest(
        {
            "system": platform.system(),
            "kernel": platform.release(),
            "machine": platform.machine(),
            "host": platform.node(),
            "affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else cpus,
            "limits": limits,
        }
    )
    return {
        "host_fingerprint": host,
        "visible_cpus": cpus,
        "cpu_quota_millicores": quota,
        "memory_ceiling_bytes": int(memory) if memory and memory.isdigit() else None,
        "model_digest": MODEL_DIGEST,
        "quantization": None,
        "fixture_policy_sha256": digest(
            {
                "version": "mixed-public-fixtures/2",
                "evidence": sha256(STATEMENT),
                "scripted_answer": REPLY,
                "required_review": "agreed",
                "arithmetic_expected": "6/5",
                "lookup_expected": "fixture-vault",
                "scripted_delay_ms": 7,
            }
        ),
    }


def observe_scripted_content(provider):
    """Measure the first content emitted by this scripted provider."""
    generate = provider.generate

    async def timed(call, *, signal=None):
        scope, began = current_scope(), time.monotonic_ns()
        if scope is None:
            return await generate(call, signal=signal)
        original = scope.on_text

        def first_content(text):
            scope.evidence.setdefault("ttft_ms", (time.monotonic_ns() - began) / 1_000_000)
            if original is not None:
                original(text)

        scope.on_text = first_content
        try:
            return await generate(call, signal=signal)
        finally:
            scope.on_text = original

    provider.generate = timed


def _mixed_spec(work):
    jobs = work.get("jobs")
    if work.get("synthetic") is not True or not isinstance(jobs, list) or not 1 <= len(jobs) <= 128:
        raise ValueError("invalid_mixed_workload")
    prior = 0
    for i, job in enumerate(jobs):
        if (
            job["id"] != i
            or job["kind"] not in ("lookup", "quantitative", "generation", "review")
            or job["phase"] not in ("plateau", "burst", "recovery")
            or job["submitter"] not in ("ordinary", "noisy")
        ):
            raise ValueError("invalid_mixed_case")
        arrival = _integer(job, "arrival_ms", -1, prior, 40_000)
        _integer(job, "deadline_ms", 0, 20, 5000)
        _integer(job, "context_bytes", -1, 0, 6000)
        if job.get("cancel_after_ms") is not None:
            _integer(job, "cancel_after_ms", 0, 1, job["deadline_ms"])
        if type(job.get("fault", False)) is not bool:
            raise ValueError("invalid_mixed_case")
        prior = arrival
    return jobs


async def run_mixed(work):
    from dsi_intelligence.retrieval.rank import build_index

    assistant_ports()
    jobs = _mixed_spec(work)
    parallel = _integer(work, "parallel", 0, 1, 8)
    context = _integer(work, "context_tokens", 0, 2048, 4096)
    memory_limit = _integer(work, "memory_budget_bytes", 0, 64 * 1024**2, 64 * 1024**3)
    if type(work.get("warm")) is not bool or not is_int(work.get("repeat"), 0) or work.get("lookup_mode") not in ("cached", "uncached"):
        raise ValueError("invalid_mixed_workload")
    registered = mixed_identity()
    indexed = build_index(
        [
            {"id": "fixture-vault", "citation": {"path": "vault.txt"}, "text": STATEMENT},
            {"id": "fixture-other", "citation": {"path": "cache.txt"}, "text": "The synthetic cache clears nightly."},
        ]
    )

    def respond(call):
        if "You check claims against cited text" in call["messages"][0]["content"]:
            return json.dumps({"verdicts": [{"item": 1, "outcome": "allow", "why": "scripted check"}]})
        return json.dumps(REPLY)

    provider = create_scripted_provider(model={"id": MODEL, "context_tokens": context, "max_output_tokens": 128}, respond=respond, latency_ms=7)
    observe_scripted_content(provider)
    queue = asyncio.Queue(maxsize=parallel * 2)
    rows, content = {}, {}
    lookup_requests = lookup_queries = 0

    def lookup():
        nonlocal lookup_queries
        lookup_queries += 1
        matches = indexed.lexical("vault independent review")
        return bool(matches and indexed.docs[matches[0]["i"]]["id"] == "fixture-vault")

    search = lru_cache(maxsize=1)(lookup) if work["lookup_mode"] == "cached" else lookup
    with TemporaryDirectory(prefix="dsi-mixed-") as directory:
        ledger = open_ledger(file=Path(directory) / "meter.jsonl")
        gateway = gate(ledger, provider, parallel, context)

        async def submit(job, token, *, stage, messages, schema, classification, role):
            if stage == "author" and job["context_bytes"]:
                messages = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + "\n" + " " * job["context_bytes"]}]
            ms = max(1, int(job["deadline_at"] - time.monotonic() * 1000))
            task = {
                "task_id": f"task.mixed.{job['id']}.{stage}",
                "attempt": 0,
                "kind": "triage",
                "risk": "low",
                "classification": classification,
                "actor": {"id": f"model.bench-{stage}", "role": role, "kind": "model"},
            }
            answer = await gateway.submit(task, {"messages": messages, "schema": schema, "timeout_ms": ms, "max_output_tokens": 128}, signal=token)
            if stage == "author" and answer["ok"]:
                content[job["id"]] = answer["timing"]["ttft_ms"]
            return answer

        async def functional_check(job, token):
            nonlocal lookup_requests
            lookup_requests += 1
            retrieved = search()
            if job.get("fault"):
                return False
            if job["kind"] == "lookup":
                return retrieved
            if job["kind"] == "quantitative":
                return retrieved and Fraction(9000 * 8000, 6000 * 10_000) == Fraction(6, 5)

            async def author(**request):
                return await submit(job, token, stage="author", **request)

            async def reviewer(**request):
                return await submit(job, token, stage="reviewer", **request)

            reviewed = job["kind"] == "review"
            answer = await assistant_check(author, review=reviewer if reviewed else None)
            return (
                retrieved
                and answer["status"] == "answered"
                and len(answer["claims"]) == 1
                and answer["claims"][0]["text"] == STATEMENT
                and (not reviewed or answer.get("review_status") == "agreed")
            )

        def terminal(job, status, *, began=None, checked=False, cancelled_at=None):
            end = time.monotonic() * 1000
            if status == "completed" and end >= job["deadline_at"]:
                status, checked, cancelled_at = "cancelled", False, end
            rows[job["id"]] = {
                **{k: job[k] for k in ("id", "kind", "phase", "arrival_ms", "submitter")},
                "status": status,
                "checked": checked,
                "wall_ms": end - job["scheduled_at"],
                "admission_delay_ms": job["admitted_at"] - job["scheduled_at"],
                "queue_ms": None if began is None else began - job["admitted_at"],
                "service_ms": None if began is None else end - began,
                "first_token_ms": content.pop(job["id"], None),
                "cancel_to_return_ms": None if cancelled_at is None else max(0, end - cancelled_at),
                "attempts": 0,
                "tokens_charged": 0,
            }

        async def serve():
            while True:
                job = await queue.get()
                try:
                    if job is None:
                        return
                    await work_one(job)
                finally:
                    queue.task_done()

        async def work_one(job):
            began = time.monotonic() * 1000
            if began >= job["deadline_at"]:
                terminal(job, "rejected")
                return
            voluntary = job["cancel_after_ms"]
            if voluntary is not None and began >= job["scheduled_at"] + voluntary:
                terminal(job, "cancelled")
                return
            token = CancelToken()
            requested = []

            def cancel(reason):
                if not token.cancelled:
                    requested.append(time.monotonic() * 1000)
                    token.cancel(reason)

            loop = asyncio.get_running_loop()
            deadline = loop.call_later((job["deadline_at"] - began) / 1000, cancel, "timeout")
            stop = None if voluntary is None else loop.call_later(max(0, job["scheduled_at"] + voluntary - began) / 1000, cancel, "cancelled")
            try:
                checked = await functional_check(job, token)
                if not token.cancelled and time.monotonic() * 1000 >= job["deadline_at"]:
                    cancel("timeout")
                status = "cancelled" if token.cancelled else "completed" if checked else "failed"
            except (DsiError, TypeError, ValueError, RuntimeError):
                checked, status = False, "cancelled" if token.cancelled else "failed"
            finally:
                deadline.cancel()
                if stop is not None:
                    stop.cancel()
            terminal(job, status, began=began, checked=checked and status == "completed", cancelled_at=requested[0] if requested else None)

        try:
            warmup_ms = None
            if work["warm"]:
                began = time.monotonic() * 1000
                await work_one(
                    {
                        **jobs[0],
                        "id": 999,
                        "kind": "generation",
                        "scheduled_at": began,
                        "admitted_at": began,
                        "deadline_at": began + 3000,
                        "cancel_after_ms": None,
                    }
                )
                await gateway.idle()
                row = rows.pop(999)
                if not row["checked"]:
                    raise ValueError("mixed_warmup_failed")
                warmup_ms = time.monotonic() * 1000 - began
            baseline = len(ledger.events())
            request_baseline, query_baseline = lookup_requests, lookup_queries
            started = time.monotonic() * 1000
            cpu_started = time.process_time_ns()
            workers = [asyncio.create_task(serve()) for _ in range(parallel)]
            try:
                for job in jobs:
                    scheduled = started + job["arrival_ms"]
                    while time.monotonic() * 1000 < scheduled:
                        await asyncio.sleep(max(0, scheduled - time.monotonic() * 1000) / 1000)
                    arrived = time.monotonic() * 1000
                    job = {**job, "scheduled_at": scheduled, "admitted_at": arrived, "deadline_at": scheduled + job["deadline_ms"]}
                    memory = peak()
                    if queue.full() or (memory is not None and memory > memory_limit):
                        terminal(job, "rejected")
                    else:
                        queue.put_nowait(job)
                await queue.join()
                await gateway.idle()
            finally:
                for worker in workers:
                    worker.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
            events = ledger.events()[baseline:]
            settlements = [e for e in events if e["kind"] == "settle"]
            for event in settlements:
                row = rows[int(event["task_id"].split(".")[2])]
                row["attempts"] += 1
                row["tokens_charged"] += event["tokens_charged"]
            samples = [rows[i] for i in range(len(jobs))]
            if mixed_identity() != registered:
                raise ValueError("mixed_host_changed")
            return {
                "mixed_identity": registered,
                "parallel": parallel,
                "context_tokens": work["context_tokens"],
                "lookup_mode": work["lookup_mode"],
                "lookup_requests": lookup_requests - request_baseline,
                "lookup_queries": lookup_queries - query_baseline,
                "warm": work["warm"],
                "repeat": work["repeat"],
                "schedule_digest": digest(jobs),
                "work_ms": time.monotonic() * 1000 - started,
                "work_cpu_ms": (time.process_time_ns() - cpu_started) / 1_000_000,
                "warmup_ms": warmup_ms,
                "measurements": samples,
                "quantitative_source": "exact_synthetic_control",
                "outcomes": dict(Counter(r["status"] for r in samples)),
                "ledger_reservations": sum(e["kind"] == "reserve" for e in events),
                "ledger_settlements": len(settlements),
                "tokens_charged": sum(e["tokens_charged"] for e in settlements),
                "open_reservations": gateway.snapshot()["meter"]["open"],
            }
        finally:
            gateway.close()
            ledger.close()


def inspect_trial(receipt):
    r = check_receipt(receipt)
    if (memory := r["memory"]) is not None:
        peak_bytes, after_load = memory["peak_bytes"], memory["after_load_bytes"]
        if peak_bytes is not None and after_load is not None and after_load > peak_bytes:
            raise ValueError("trial_memory_order")
        if r["result"] == "completed" and peak_bytes is not None and peak_bytes > min(memory["reserved_bytes"], r["plan"]["budget_bytes"]):
            raise ValueError("trial_memory_budget")
    arm = r["arms"]["candidate"]
    for measured in r["arms"].values():
        if measured is None:
            continue
        if [row["at_once"] for row in measured["loads"]] != r["plan"]["at_once"]:
            raise ValueError("trial_load_binding")
        for row in measured["loads"]:
            n, sizes = row["requests"], row["structured"]
            if (
                n > row["wanted"]
                or sum(row["results"].values()) != n
                or sizes["asked"] != n
                or not sizes["right"] <= sizes["valid"] <= n
                or row["cases_with_one_answer"] > row["cases"]
            ):
                raise ValueError("trial_counts")
            for key in ("total_ms", "queue_ms", "ttft_ms", "decode_ms"):
                spread = row[key]
                lo, hi = spread["p50"], spread["p95"]
                if spread["n"] > n or (lo is None) != (spread["n"] == 0) or (hi is None) != (spread["n"] == 0) or (lo is not None and hi is not None and lo > hi):
                    raise ValueError("trial_distribution")
    return {
        "receipt_digest": digest(r),
        "receipt_result": r["result"],
        "identity": r["identity"],
        "profile": r["profile"],
        "parts": r["parts"],
        "runtime": r["runtime"],
        "registry_digest": r["registry_digest"],
        "prompts_digest": r["prompts_digest"],
        "plan": r["plan"],
        "synthetic": r["synthetic"],
        "cold_load_ms": r["cold_load_ms"],
        "memory": r["memory"],
        "loads": [] if arm is None else arm["loads"],
        "cancellation": None if arm is None else arm["cancellation"],
        "resource_admission": "unavailable_missing_registered_scope_and_context",
    }


def main():
    process_started = time.monotonic_ns()
    binding = installed()
    if sys.argv[1:] == ["--identify"]:
        print(json.dumps({"schema": PROTOCOL, "executable": sys.executable, "timeout_ms": 60_000, "mixed_identity": mixed_identity(), **binding}))
        return
    request = loads(sys.stdin.buffer.read(1_048_577))
    if request["schema"] != PROTOCOL or request["runtime_sha256"] != binding["runtime_sha256"]:
        raise ValueError("wrong_runtime")
    action = request["action"]
    started = time.monotonic_ns()
    cpu_started = time.process_time_ns()
    if action == "trial":
        source, result = "trial_receipt", inspect_trial(request["work"]["receipt"])
    elif action == "mixed":
        source, result = "scripted", asyncio.run(run_mixed(request["work"]))
    elif action in ("runtime", "reliability", "rates", "specialists"):
        source, result = "scripted", asyncio.run(run_controls(action, request["work"]))
    else:
        raise ValueError("unsupported_action")
    wall_ms = (time.monotonic_ns() - started) / 1_000_000
    cpu_ms = (time.process_time_ns() - cpu_started) / 1_000_000
    if installed() != binding:
        raise ValueError("benchmark_runtime_changed")
    body = {
        "schema": PROTOCOL,
        "request_id": request["request_id"],
        "request_digest": digest(request),
        "runtime_sha256": binding["runtime_sha256"],
        "worker_sha256": binding["worker_sha256"],
        "source": source,
        "action": action,
        "wall_ms": wall_ms,
        "cpu_ms": cpu_ms,
        "identify_ms": (started - process_started) / 1_000_000,
        "visible_cpus": visible_cpus(),
        "process_peak_bytes": peak(),
        "gpu_peak_bytes": None,
        "result": result,
    }
    print(json.dumps({**body, "digest": digest(body)}, allow_nan=False))


if __name__ == "__main__":
    main()
