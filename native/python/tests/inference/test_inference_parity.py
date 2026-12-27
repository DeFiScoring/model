"""The port against the legacy reference, on generated and on nasty input."""

from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path
from typing import Any

from inference.inference_support import ask, entry, event, fake_server, in_loop, node, node_argv, node_input, outcome, rig, say, task, timeless
from legacy import legacy, needs_legacy
from samples import sample

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.inference._gate import import_gate, review_subject
from dsi_intelligence.inference.errors import ERRORS, FROM_RUNTIME, failure, from_scheduler
from dsi_intelligence.inference.gateway import estimate_context
from dsi_intelligence.inference.preflight import smoke_receipt
from dsi_intelligence.inference.providers.loopback import create_loopback_provider, parse_endpoint
from dsi_intelligence.inference.sidecar import sidecar_args, sidecar_env
from dsi_intelligence.inference.structured import schema_problems, validate_against

pytestmark = needs_legacy
R = random.Random(117)

ENDPOINTS = [
    "http://127.0.0.1:8080", "http://127.0.0.1:1", "http://127.0.0.1:65535", "http://127.0.0.1:65536", "http://[::1]:9000", "http://[::1]", "http://127.0.0.1",
    "http://127.0.0.1:80", "http://localhost:8080", "https://127.0.0.1:8080", "http://127.0.0.1:8080/", "http://127.0.0.1:8080/v1", "http://127.0.0.1:8080?q",
    "http://u@127.0.0.1:8080", "http://u:p@127.0.0.1:8080", "http://10.0.0.1:8080", "http://127.0.0.1.example.com:8080", "http://0.0.0.0:8080", "http://[::]:80",
    "http://[::ffff:127.0.0.1]:8080", "unix:/run/a.sock", "unix:/a.sock", "unix:/a/../b.sock", "unix:rel.sock", "unix:/a", "unix:", "unix:///run/a.sock", "",
    None, 5, {}, [], "http://", "file:///x.sock", "unix:/run/ż.sock", "unix:/" + "a" * 90 + ".sock", "unix:/" + "a" * 120 + ".sock",
]


def test_endpoints() -> None:
    got = legacy([("src/inference/providers/loopback.mjs", "parseEndpoint", [x]) for x in ENDPOINTS])
    assert [outcome(lambda x=x: parse_endpoint(x)) for x in ENDPOINTS] == got
    # Spellings that the legacy resolves to loopback. Here an address has one spelling only.
    for x in ("http://127.1:8080", "http://0x7f000001:8080", "http://127.0.0.1:8080#f", "http://127.0.0.1:08080", "HTTP://127.0.0.1:8080"):
        assert outcome(lambda x=x: parse_endpoint(x)) == {"error": "remote_denied"}


NAMES = ["a", "b", "n", "10", "2", "__proto__", "ż", ""]
SCALARS: list[Any] = [None, True, False, 0, 1, -1, 1.5, 2**53, 1e21, "", "a", "żó", "😀", "😀😀", "1", "true", "__proto__"]


def value(depth: int = 0) -> Any:
    k = R.random()
    if depth > 2 or k < 0.55:
        return R.choice(SCALARS)
    if k < 0.75:
        return [value(depth + 1) for _ in range(R.randrange(4))]
    return {R.choice(NAMES): value(depth + 1) for _ in range(R.randrange(4))}


def schema(depth: int = 0) -> Any:
    if R.random() < 0.05:
        return value()
    types = ["object", "array", "string", "number", "integer", "boolean", "null"]
    out: dict[str, Any] = {}
    parts = {
        "type": lambda: R.choice([*types, R.sample(types, 2), "date", None]) if R.random() < 0.9 else value(),
        "enum": lambda: [value(1) for _ in range(R.randrange(4))], "const": lambda: value(1), "minLength": lambda: R.choice([0, 1, 2, -1, 1.5]),
        "maxLength": lambda: R.choice([0, 1, 2, 5]), "minItems": lambda: R.randrange(3), "maxItems": lambda: R.randrange(3), "minimum": lambda: R.choice([0, 1.5, "0"]),
        "maximum": lambda: R.choice([0, 1.5, 10]), "required": lambda: R.choice([R.sample(NAMES, 2), 5, [1]]) if R.random() < 0.3 else R.sample(NAMES, 1),
        "additionalProperties": lambda: R.choice([True, False, False, {}]) if R.random() < 0.4 else False, "description": lambda: "x", "pattern": lambda: "a",
    }
    for k in R.sample(list(parts), R.randrange(4)):
        if k != "pattern" or R.random() < 0.1:
            out[k] = parts[k]()
    if depth < 2 and R.random() < 0.5:
        out["properties"] = {R.choice(NAMES): schema(depth + 1) for _ in range(R.randrange(4))}
    if depth < 2 and R.random() < 0.3:
        out["items"] = schema(depth + 1)
    return out


def test_schemas_and_the_values_they_check() -> None:
    schemas = [json.loads(json.dumps(schema())) for _ in range(3000)]
    schemas += [{"properties": {"__proto__": {"type": "string"}}}, {"type": None}, {"type": []}, {"enum": [{"a": 1, "b": 2}]}, {"const": {"2": 0, "10": 0}}]
    deep: Any = {"type": "string"}
    for _ in range(18):
        deep = {"items": deep}
    schemas.append(deep)
    cases = [(s, value()) for s in schemas]
    cases += [({"enum": [{"b": 2, "a": 1}]}, {"a": 1, "b": 2}), ({"const": {"10": 0, "2": 0}}, {"2": 0, "10": 0}), ({"const": 1}, 1.0), ({"type": "integer"}, 1e21)]
    f = "src/inference/structured.mjs"
    bad = legacy([(f, "schemaProblems", [s]) for s, _ in cases])
    assert [{"ok": schema_problems(s)} for s, _ in cases] == bad
    good = [c for c, b in zip(cases, bad, strict=True) if b == {"ok": []}]
    assert len(good) > 1000
    want = legacy([(f, "validateAgainst", [v, s]) for s, v in good])
    assert [{"ok": validate_against(v, s)} for s, v in good] == want
    assert sum(1 for x in want if x["ok"]) > 100


def test_errors_estimates_and_sidecar_arguments() -> None:
    texts = ["", "a", "ż", "😀", "a" * 1000, "\ud83d", "\0", "é\r\n"]
    messages = [[{"role": "user", "content": R.choice(texts)} for _ in range(R.randrange(1, 5))] for _ in range(300)]
    calls = [("src/inference/gateway.mjs", "estimateContext", [m]) for m in messages]
    assert [{"ok": estimate_context(m)} for m in messages] == legacy(calls)
    names = [*ERRORS, "nothing"]
    details = [None, "x", ""]
    assert [outcome(lambda c=c, d=d: failure(c, d)) for c in ERRORS for d in details[:2]] == [
        {"ok": x["ok"]} for x in legacy([("src/inference/errors.mjs", "failure", [c] if d is None else [c, d]) for c in ERRORS for d in details[:2]])
    ]
    assert legacy([("src/inference/errors.mjs", "FROM_RUNTIME", [])])[0]["ok"] == FROM_RUNTIME
    results = [{"outcome": o, "code": c} for o in ("refused", "failed", "timeout", "cancelled", "halted", "completed", "x") for c in (*names[:6], None, "queue_full", "memory", "no_route", "duplicate")]
    results += [{"outcome": "refused", "reason": r} for r in ("queue_full", "no_qualified_route", "insufficient_memory")]
    assert [{"ok": from_scheduler(r)} for r in results] == legacy([("src/inference/errors.mjs", "fromScheduler", [r]) for r in results])
    options = []
    for _ in range(1500):
        o: dict[str, Any] = {"dialect": R.choice(["llama.cpp", "llama.cpp", "mlx-lm", "vllm"]), "model_path": R.choice(["/m/x", "/m/ż x", "m"]), "alias": "t", "context_tokens": R.choice([1, 4096, 0, 1.5, 10**7, 10**7 + 1])}
        for k, vs in {
            "port": [9000, 1023, 1024, 65535, 65536, "9000"], "socket": ["/s/a.sock", "s.sock", "/s/a", "/" + "a" * 101 + ".sock"], "parallel": [1, 2, 64, 65, 0],
            "batch_tokens": [31, 32, 8192, 8193], "prompt_cache_mb": [0, 5, -1], "extra": [["--threads=4"], ["--threads"], ["--host=x"], ["--reasoning=off", "--kv-bits=4"], ["--threads=a b"], ["--n-gpu-layers=--x"]],
        }.items():
            if R.random() < 0.5:
                o[k] = R.choice(vs)
        options.append(o)
    want = legacy([("src/inference/sidecar.mjs", "sidecarArgs", [o]) for o in options])
    assert [outcome(lambda o=o: sidecar_args(**o)) for o in options] == want
    assert sum("ok" in x for x in want) > 20
    env = {"PATH": "/bin", "HOME": "", "LANG": "C", "HF_TOKEN": "x", "NO_PROXY": "y", "TMPDIR": "/t"}
    assert {"ok": sidecar_env(env)} == legacy([("src/inference/sidecar.mjs", "sidecarEnv", [env])])[0]


def test_the_private_gate() -> None:
    at, sha = "2026-01-02T00:00:00Z", "4" * 64
    subject = {"kind": "contract", "digest": digest(review_subject("a.mjs", sha, "cleared"))}
    ok = {"path": "a.mjs", "sha256": sha, "licence": "cleared", "decision": sample("decision", subject=subject)}
    lock = {"artifacts": {"a.mjs": {"presence": "present", "sha256": sha}, "b.mjs": {"presence": "absent"}}}
    rows = [
        [], [ok], [{**ok, "sha256": "5" * 64}], [{**ok, "licence": "unreviewed"}], [{**ok, "decision": None}], [{**ok, "licence": "unreviewed"}, ok],
        [{**ok, "decision": sample("decision")}], [{**ok, "decision": sample("decision", subject=subject, outcome="deny")}], [{**ok, "decision": sample("decision", subject=subject, expires_at=at)}],
    ]
    cases = [(lock, {"reviews": r}, p, {"at": at, **d}) for r in rows for p in ("a.mjs", "b.mjs", "c.mjs") for d in ({}, {"drifted_paths": []}, {"drifted_paths": ["a.mjs"]})]
    want = legacy([("src/compat/gate.mjs", "importGate", [*c[:3], {"driftedPaths" if k == "drifted_paths" else k: v for k, v in c[3].items()}]) for c in cases])
    assert [{"ok": import_gate(*c[:3], **c[3])} for c in cases] == want
    assert sum(x["ok"]["allowed"] for x in want) == 2


def test_the_receipt_of_a_preflight() -> None:
    receipt = sample("receipt")
    ctx = {"id": "receipt.smoke", "task_id": "task.smoke", "repo": "example/synthetic", "base_sha": "a" * 40, **{k: receipt[k] for k in ("author", "verifier", "environment")}, "started_at": "2026-01-01T00:00:00Z", "finished_at": "2026-01-01T00:00:01Z"}
    results = [
        {"model_id": "tiny", "dialect": "vllm", "checks": [{"name": R.choice(["weights_path", "a_b", "c"]), "state": R.choice(["pass", "fail", "unknown", "pass"])} for _ in range(R.randrange(1, 5))]}
        for _ in range(60)
    ]
    assert [{"ok": smoke_receipt(r, **ctx)} for r in results] == legacy([("src/inference/preflight.mjs", "smokeReceipt", [r, ctx]) for r in results])


STREAMS = """
const { createLoopbackProvider } = await load("inference/providers/loopback"); const { newScope, runInScope } = await load("inference/scope");
const out = [];
for (let i = 0; i < data.n; i++) {
  const p = createLoopbackProvider({ id: "l", dialect: data.dialects[i], endpoint: data.endpoint, model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 } });
  const scope = newScope();
  const r = await runInScope(scope, () => p.generate({ model: "tiny", messages: [{ role: "user", content: String(i) }], max_output_tokens: 20, temperature: 0 })).then((ok) => ({ ok }), (e) => ({ error: e.code }));
  const { ttft_ms, decode_ms, total_ms, ...evidence } = scope.evidence;
  out.push({ ...r, evidence });
}
say(out);
"""
JUNK: list[Any] = [None, 0, -1, 1.5, "", "x", [], {}, True, [None], {"a": 1}]


def broken_stream() -> str:
    chunks = json.loads(json.dumps(say(R.choice(["hello", "", "ż 😀", "a\nb"]), finish=R.choice(["stop", "stop", "length", "tool_calls", "odd"]))))
    for _ in range(R.randrange(3)):
        i = R.randrange(len(chunks))
        kind = R.random()
        if kind < 0.2:
            del chunks[i]
        elif kind < 0.3:
            chunks.insert(i, R.choice(["[DONE]", "null", "5", "{", {"error": R.choice([*JUNK, {"code": 503}, {"code": 400, "type": "exceed_context_size_error"}])}]))
        elif isinstance(chunks[i], dict):
            spot = R.choice(["model", "choices", "usage", "timings", "choice", "delta", "finish_reason", "content", "tokens", "tool"])
            choices = chunks[i].get("choices")
            first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
            delta = first.get("delta") if isinstance(first.get("delta"), dict) else {}
            if spot in ("model", "choices", "usage", "timings"):
                chunks[i][spot] = R.choice([*JUNK, {"prompt_tokens": 1, "completion_tokens": 2}, {"prompt_ms": 1, "predicted_ms": 2}])
            elif spot == "choice":
                chunks[i]["choices"] = [R.choice(JUNK)]
            elif spot in ("delta", "finish_reason"):
                first[spot] = R.choice(JUNK if spot == "delta" else [None, "", "x"])
            elif spot == "content":
                delta["content"] = R.choice(JUNK)
            elif spot == "tokens" and isinstance(chunks[i].get("usage"), dict):
                chunks[i]["usage"][R.choice(["prompt_tokens", "completion_tokens"])] = R.choice([*JUNK, 7, 2**60])
            elif spot == "tool":
                delta["tool_calls"] = R.choice([[{"index": 0, "function": {"name": "f", "arguments": "{}"}}], [{"index": R.choice(JUNK), "function": R.choice([*JUNK, {"name": "f", "arguments": "x"}])}], *JUNK])
    text = "".join(event(c) for c in chunks)
    if R.random() < 0.1:
        text = text.replace("data: ", R.choice(["data:", "data:  ", "event: x\ndata: ", ": note\ndata: "]))
    if R.random() < 0.1:
        text = text.replace("\n", "\r\n")
    return text[: R.randrange(len(text) + 1)] if R.random() < 0.05 else text


@in_loop
async def test_the_same_bytes_from_a_server_give_the_same_answer(tmp_path: Path) -> None:
    streams = [broken_stream() for _ in range(1500)]
    dialects = [R.choice(["llama.cpp", "mlx-lm", "vllm"]) for _ in streams]

    def answer(r: Any, res: Any) -> None:
        res.headers["Content-Type"] = "text/event-stream"
        res.write(streams[int(r.body["messages"][0]["content"])] or ":\n")
        res.end()

    async with fake_server(tmp_path, answer) as s:
        argv = node_argv(f"const say = (x) => process.stdout.write(JSON.stringify(x));\n{STREAMS}")
        child = await asyncio.create_subprocess_exec(*argv, stdin=-1, stdout=-1, stderr=-1)
        out, err = await child.communicate(node_input({"endpoint": s.endpoint, "n": len(streams), "dialects": dialects}))
        assert child.returncode == 0, err.decode()
        want = json.loads(out)
        differ = []
        from dsi_intelligence.inference.scope import new_scope, run_in_scope

        for i, w in enumerate(want):
            p, scope = create_loopback_provider(id="l", dialect=dialects[i], endpoint=s.endpoint, model={"id": "tiny", "context_tokens": 4096, "max_output_tokens": 1024}), new_scope()
            call = {"model": "tiny", "messages": [{"role": "user", "content": str(i)}], "max_output_tokens": 20, "temperature": 0}
            try:
                got: dict[str, Any] = {"ok": await run_in_scope(scope, lambda p=p, c=call: p.generate(c))}
            except Exception as e:
                got = {"error": getattr(e, "code", repr(e))}
            got["evidence"] = {k: v for k, v in scope.evidence.items() if k not in ("ttft_ms", "decode_ms", "total_ms")}
            if got != w:
                differ.append((streams[i], dialects[i], got, w))
    assert differ == [], f"{len(differ)} differ, first: {differ[:3]}"
    assert sum("ok" in w for w in want) > 300


RUNS = """
const { createGateway } = await load("inference/gateway"); const { PORTS } = await load("inference/ports"); const { createScriptedProvider } = await load("inference/providers/scripted");
const { digest } = await load("lib/canonical"); const { openLedger } = await load("telemetry/ledger"); const { createMeter } = await load("telemetry/meter");
const pool = { memory_bytes: 1e9, machine: "machine.a" }, out = [];
const broker = { authorize: (p) => ({ schema: "dsi.decision.v1", id: `decision.${p.id}`, kind: "permission", subject: { kind: "permission", digest: digest(p) }, outcome: "allow", reason: "synthetic_policy",
  decided_by: { id: "actor.policy", role: "security-reviewer", kind: "tool" }, policy_digest: "0".repeat(64), evidence_ids: [], decided_at: p.requested_at, expires_at: p.expires_at }) };
let tool;
for (const c of data.cases) {
  const ledger = openLedger(), meter = createMeter({ ledger, pools: { inference: pool, simulation: pool }, ...data.budgets, owner: "run-1" });
  const provider = createScriptedProvider({ model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 }, respond: () => c.text });
  const g = createGateway({ upstream: PORTS, providers: [provider], models: [{ model_id: "tiny", provider: provider.id, digest: "1".repeat(64), synthetic: true, shared_bytes: 1000, own_bytes_per_token: 10 }],
    registry: [data.entry], hardware: { memory_mb_available: 100 }, limits: { max_concurrent: 1, max_queued: 4 }, broker, meter, authorizeModel: () => true });
  tool = g.tool;
  out.push({ r: await g.submit(c.task, c.request), events: ledger.events() });
}
say({ tool, out });
"""




@in_loop
async def test_whole_requests_give_the_same_result_run_record_and_ledger() -> None:
    from inference.inference_support import BUDGETS, meter_with

    s = {"type": "object", "required": ["n"], "additionalProperties": False, "properties": {"n": {"type": "integer"}}}
    texts = ["a synthetic answer", '{"n":3}', '{"n":3.0}', '```json\n{"n":1}\n```', "```\n{}\n```", '{"n":"3"}', "", " \u00a0\n", "ż 😀 text", "{", "1" * 300, '{"n":1,"n":2}', "\ud83d"]
    changes: list[dict[str, Any]] = [
        {}, {"schema": s}, {"max_output_tokens": 3}, {"max_output_tokens": 3, "allow_truncated": True}, {"seed": 5, "stop": ["x"]}, {"temperature": 0.5}, {"stop": []},
        {"messages": []}, {"messages": "x"}, {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "ż😀"}]}, {"schema": {}}, {"schema": None}, {"timeout_ms": None},
        {"timeout_ms": 1.5}, {"max_output_tokens": 5000}, {"tools": []}, {"allow_truncated": 1}, {"seed": "x"}, {"temperature": 5}, {"stop": "x"}, {"messages": [{"role": "user", "content": "a", "name": "x"}]},
    ]
    tasks: list[dict[str, Any]] = [
        {}, {"purpose": "answer"}, {"task_id": "Bad"}, {"attempt": -1}, {"attempt": 2}, {"kind": "poetry"}, {"risk": "high"}, {"risk": "x"}, {"classification": "restricted"}, {"classification": "x"},
        {"model_id": "tiny"}, {"model_id": "other"}, {"model_id": "tiny", "model_digest": "2" * 64}, {"purpose": "Not a code"}, {"purpose": None}, {"approval_digest": "x"}, {"actor": None},
    ]
    cases = [{"text": t, "request": ask("hi", **c), "task": task()} for t in texts for c in changes]
    cases += [{"text": "x", "request": ask("hi"), "task": task(**t)} for t in tasks]
    want = node(RUNS, {"cases": cases, "budgets": BUDGETS, "entry": entry("tiny")})
    differ = []
    for c, w in zip(cases, want["out"], strict=True):
        f = rig(respond=lambda _, c=c: c["text"], meter=None)
        f = rig(respond=lambda _, c=c: c["text"], meter=meter_with(ledger=f.ledger, owner="run-1"), ledger=f.ledger)
        got = {"r": await f.gateway.submit(c["task"], c["request"]), "events": f.ledger.events()}
        if timeless(got) != timeless(w):
            differ.append((c, timeless(got), timeless(w)))
    assert f.gateway.tool == want["tool"]
    assert differ == [], f"{len(differ)} differ, first: {differ[:2]}"
    assert sum(w["r"]["ok"] for w in want["out"]) > 60
