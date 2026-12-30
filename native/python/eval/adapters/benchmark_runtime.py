"""External benchmark worker running only installed native code and synthetic controls."""

import asyncio
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import dsi_intelligence
from dsi_intelligence.assistant.ask import ask
from dsi_intelligence.assistant.specialists import computed_source
from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import digest, loads, sha256
from dsi_intelligence.core.kit import is_int
from dsi_intelligence.inference.errors import InferenceError
from dsi_intelligence.inference.gateway import create_gateway
from dsi_intelligence.inference.ports import PORTS, aborted
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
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


async def assistant_check(infer, source=None, question="What review does the synthetic vault require?"):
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
    return await ask(query, source=source, infer=infer, ctx=ctx, literal_needs_reader=True)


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


def inspect_trial(receipt):
    r = check_receipt(receipt)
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
                if spread["n"] > n or (lo is None or hi is None) != (spread["n"] == 0) or (lo is not None and hi is not None and lo > hi):
                    raise ValueError("trial_distribution")
    return {
        "receipt_digest": digest(r),
        "receipt_result": r["result"],
        "identity": r["identity"],
        "profile": r["profile"],
        "synthetic": r["synthetic"],
        "cold_load_ms": r["cold_load_ms"],
        "memory": r["memory"],
        "loads": [] if arm is None else arm["loads"],
        "cancellation": None if arm is None else arm["cancellation"],
        "resource_admission": "unavailable_missing_registered_scope_and_context",
    }


def main():
    binding = installed()
    if sys.argv[1:] == ["--identify"]:
        print(json.dumps({"schema": PROTOCOL, "executable": sys.executable, "timeout_ms": 60_000, **binding}))
        return
    request = loads(sys.stdin.buffer.read(1_048_577))
    if request["schema"] != PROTOCOL or request["runtime_sha256"] != binding["runtime_sha256"]:
        raise ValueError("wrong_runtime")
    action = request["action"]
    started = time.monotonic_ns()
    if action == "trial":
        source, result = "trial_receipt", inspect_trial(request["work"]["receipt"])
    elif action in ("runtime", "reliability", "rates", "specialists", "mixed"):
        source, result = "scripted", asyncio.run(run_controls(action, request["work"]))
    else:
        raise ValueError("unsupported_action")
    body = {
        "schema": PROTOCOL,
        "request_id": request["request_id"],
        "request_digest": digest(request),
        "runtime_sha256": binding["runtime_sha256"],
        "worker_sha256": binding["worker_sha256"],
        "source": source,
        "action": action,
        "wall_ms": (time.monotonic_ns() - started) / 1_000_000,
        "process_peak_bytes": peak(),
        "gpu_peak_bytes": None,
        "result": result,
    }
    print(json.dumps({**body, "digest": digest(body)}, allow_nan=False))


if __name__ == "__main__":
    main()
