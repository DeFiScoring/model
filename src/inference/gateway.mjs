// Model-agnostic local inference gateway (#10, #11).
//
//   caller -> gateway -> scheduler port -> bridge -> runtime port -> local provider
//
// The ports are injected: ports.mjs, or approved website modules from upstream.mjs. The gateway adds
// what lies between the two:
// - The scheduler passes one prompt string and the runtime takes role-separated messages. The
//   scheduler gets an opaque handle and the gateway keeps the messages, so no text is parsed for roles.
// - The scheduler reduces a backend failure to "runtime_error". The gateway keeps the typed cause.
// - The runtime returns at once on cancellation. The bridge waits for the backend to stop, so its
//   slot and memory stay counted until it does.
// - Every dispatch is authorized, reserved and settled exactly once. Success that could not be
//   metered is returned as a failure.
// No call moves to another model, provider or host after a failure.
import crypto from "node:crypto";
import { decisionAllows, assertContract } from "../contracts/index.mjs";
import { digest, sha256 } from "../lib/canonical.mjs";
import { InferenceError, failure, FROM_RUNTIME, fromScheduler } from "./errors.mjs";
import { deadlineIn } from "./ports.mjs";
import { newScope, runInScope, scoped } from "./scope.mjs";
import { schemaProblems, validateAgainst } from "./structured.mjs";
import { readSwitch, watchSwitch } from "../telemetry/kill-switch.mjs";

/** Describes one completed run. It is not a verification receipt (dsi.receipt.v1) and proves no quality. */
export const RUN_SCHEMA = "dsi.inference-run.v1";
export const ROLES = Object.freeze(["system", "user", "assistant"]);
const TASK_ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
/**
 * Token estimate used before a tokenizer is involved: three bytes a token plus role overhead.
 * It is not an upper bound. The backend still refuses an oversized prompt, and actual use is what gets charged.
 */
export const estimateContext = (messages) => Math.ceil((messages.reduce((n, m) => n + Buffer.byteLength(m.content), 0) + messages.length * 8) / 3) + 8;
/** A broker maps a Permission v1 request to a Decision v1. Without one, everything is denied. */
export const DENY_BROKER = Object.freeze({ authorize: () => null });

function checkRequest(r) {
  if (!r || typeof r !== "object") return failure("invalid_request", "request");
  const known = ["messages", "max_output_tokens", "schema", "seed", "stop", "temperature", "timeout_ms", "allow_truncated"];
  const extra = Object.keys(r).find((k) => !known.includes(k));
  if (extra) return failure("invalid_request", "unknown field");
  if (!Array.isArray(r.messages) || !r.messages.length) return failure("invalid_request", "messages");
  for (const [i, m] of r.messages.entries()) {
    if (!ROLES.includes(m?.role) || (m.role === "system" && i > 0)) return failure("unsupported_role");
    if (typeof m.content !== "string") return failure("invalid_request", "content");
  }
  if (!Number.isSafeInteger(r.max_output_tokens) || r.max_output_tokens < 1) return failure("invalid_request", "max_output_tokens");
  if (r.schema !== undefined) { const p = schemaProblems(r.schema); if (p.length) return failure("invalid_request", p[0]); }
  return null;
}
const unfence = (t) => { const m = /^```(?:json)?\n([\s\S]*)\n```$/.exec(t.trim()); return m ? m[1] : t; };

/* models: [{ model_id, provider, digest, synthetic?, shared_bytes, own_bytes_per_token, template_sha256?, tokenizer_sha256? }]
 * registry: website routing entries for the same model ids. */
export function createGateway({ upstream, providers, models, registry, hardware, limits, policy, broker = DENY_BROKER, meter, authorizeModel = () => false, switch_file, now = () => performance.now(), clock = Date.now }) {
  if (!meter) throw new Error("a meter is required");
  if (providers.some((p) => !["loopback", "in-process"].includes(p.locality))) throw new InferenceError("remote_denied");
  const bindings = new Map(models.map((m) => [m.model_id, Object.freeze({ ...m })]));
  const byProvider = new Map(providers.map((p) => [p.id, p]));
  const runtime = upstream.runtime.createRuntime({ providers: providers.map(scoped), authorizeModel });
  const jobs = new Map();

  /* The adapter the website scheduler calls. */
  async function generate({ model_id, prompt, max_tokens, signal }) {
    const job = jobs.get(prompt);
    if (!job) throw new Error("invalid_request");
    const b = bindings.get(model_id);
    job.model_id = model_id; job.binding = b;
    const stop = (code, detail) => { job.failure ??= failure(code, detail); throw new Error(code); };
    if (!b) stop("model_not_approved", "no binding");
    if (job.task.model_id !== undefined && job.task.model_id !== model_id) stop("no_qualified_route", "another model was chosen");
    if (switch_file && readSwitch(switch_file) !== "enabled") stop("halted", "kill_switch");
    /* A grant can lapse while the job waits in the queue. */
    const again = await authorize(job.task, job.need, model_id);
    if (again) { job.failure = again; throw new Error(again.code); }
    const r = job.reserve(b);
    if (!r.ok) stop(r.code, r.reason);
    job.reservation = r.reservation_id;
    if (signal.aborted) { job.finished = true; meter.releaseMemory(job.reservation); throw new Error("cancelled"); }

    const native = job.request.schema && providerHas(b.provider, "json-output");
    job.structured_mode = !job.request.schema ? null : native ? "backend-constrained" : "checked-after";
    const scope = job.scope = newScope({ schema: native ? job.request.schema : undefined });
    try {
      const out = await runInScope(scope, () => runtime.generate({
        provider: b.provider, model: model_id, messages: job.request.messages, max_output_tokens: max_tokens, context_tokens: job.context_tokens,
        temperature: job.request.temperature ?? 0, response_format: native ? "json" : "text", deadline_ms: job.timeout_ms,
        ...(job.request.seed !== undefined ? { seed: job.request.seed } : {}), ...(job.request.stop ? { stop: job.request.stop } : {}),
      }, { signal }));
      await scope.work;
      if (!out.ok) {
        if (scope.error && !["cancelled", "timeout"].includes(out.error.code)) stop(scope.error.code, scope.error.detail);
        /* JSON cut off by the token cap reads as malformed; name the real cause. */
        if (out.error.code === "malformed-output" && scope.evidence.finish_reason === "length") stop("truncated");
        stop(FROM_RUNTIME[out.error.code] ?? "backend_error");
      }
      job.result = out.result;
      return { text: out.result.text, tokens_in: out.result.usage.prompt_tokens, tokens_out: out.result.usage.output_tokens };
    } finally {
      job.finished = true;
      if (job.settled) meter.releaseMemory(job.reservation);
    }
  }
  const features = new Map();
  const providerHas = (id, f) => (features.get(id) ?? []).includes(f);

  const scheduler = upstream.routing.createScheduler({ registry, hardware, runtime: { generate }, limits, policy });
  let stopped = null;
  const halt = (reason) => { if (!stopped) { stopped = reason; scheduler.halt(); } };
  const offHalt = meter.onHalt(halt);
  const offSwitch = switch_file ? watchSwitch(switch_file, (r) => meter.halt(r)) : () => {};

  /* The request names the exact model binding and input digest, so a decision cannot cover another. */
  async function authorize(task, { bytes, input_digest, max_tokens, timeout_ms }, model_id) {
    const at = clock();
    let permission;
    try {
      permission = assertContract("permission", {
        schema: "dsi.permission.v1", id: `permission.inference.${crypto.randomUUID()}`, actor: task.actor, task_id: task.task_id,
        purpose: task.kind, operation: "local_inference",
        tool: { name: "tool.inference", version: "1", digest: digest(model_id ? bindings.get(model_id) : [...bindings.values()]) },
        inputs: [{ digest: input_digest, classification: task.classification, bytes }], paths: [], host: null, max_bytes: bytes,
        budget: { max_steps: 1, max_wall_ms: timeout_ms, max_tokens, max_files: 0, max_changed_lines: 0 },
        approval_digest: task.approval_digest ?? null, requested_at: new Date(at).toISOString(), expires_at: new Date(at + timeout_ms + 1000).toISOString(),
      });
    } catch { return failure("invalid_request", "task"); }
    let decision;
    try { decision = await broker.authorize(permission); } catch { return failure("policy_denied", "broker_error"); }
    const v = decisionAllows(decision, { kind: "permission", subjectKind: "permission", subject: permission, at: new Date(clock()).toISOString() });
    return v.ok ? null : failure("policy_denied", v.reason);
  }

  /* task: { task_id, attempt, kind, risk, actor (contract actor), classification, approval_digest?, model_id? } */
  async function submit(task, request, { signal } = {}) {
    const t0 = now();
    const bad = checkRequest(request) ?? (TASK_ID.test(task?.task_id ?? "") && task.task_id.length <= 100 && Number.isSafeInteger(task.attempt) && task.attempt >= 0 ? null : failure("invalid_request", "task"));
    const done = (error, job) => ({ ok: false, error, task_id: task?.task_id ?? null, attempt: task?.attempt ?? null, model_id: job?.model_id ?? null, tool_proposals: [] });
    if (bad) return done(bad);
    if (stopped || (switch_file && readSwitch(switch_file) !== "enabled")) return done(failure("halted", stopped ?? "kill_switch"));
    if (signal?.aborted) return done(failure("cancelled"));
    const messages = Object.freeze(request.messages.map((m) => Object.freeze({ role: m.role, content: m.content })));
    const req = Object.freeze({ ...request, messages });
    const bytes = messages.reduce((n, m) => n + Buffer.byteLength(m.content), 0);
    const context_tokens = estimateContext(messages), timeout_ms = request.timeout_ms ?? 120_000;
    if (!Number.isSafeInteger(timeout_ms) || timeout_ms < 1) return done(failure("invalid_request", "timeout_ms"));
    const need = { bytes, input_digest: digest(req.messages), max_tokens: context_tokens + request.max_output_tokens, timeout_ms };
    const denied = await authorize(task, need);
    if (denied) return done(denied);
    for (const p of byProvider.values()) if (!features.has(p.id)) {   // an unreachable backend is asked again next time
      const c = await runtime.capabilities(p.id);
      if (c.ok) features.set(p.id, [...new Set(c.models.flatMap((m) => m.features))]);
    }

    const handle = `dsi-job:${crypto.randomUUID()}`;
    const job = {
      task, request: req, need, context_tokens, timeout_ms, failure: null, finished: false, settled: false, result: null, scope: null, reservation: null,
      reserve: (b) => meter.reserve({
        task_id: task.task_id, attempt: task.attempt, pool: "inference", model_id: b.model_id, backend: b.provider, context_tokens,
        tokens: context_tokens + request.max_output_tokens, wall_ms: timeout_ms,
        shared_bytes: b.shared_bytes, own_bytes: (b.own_bytes_per_token ?? 0) * (context_tokens + request.max_output_tokens),
      }),
    };
    jobs.set(handle, job);
    let s;
    try {
      s = await scheduler.submit({ task_id: `${task.task_id}:${task.attempt}`, kind: task.kind, risk: task.risk, ...(task.model_id !== undefined ? { model_id: task.model_id } : {}), context_tokens, max_output_tokens: request.max_output_tokens, timeout_ms }, { prompt: handle, signal });
    } finally { jobs.delete(handle); }

    let error = null, json;
    if (s.outcome !== "completed") {
      const stoppedNow = ["cancelled", "timeout", "halted"].includes(s.outcome);
      error = stoppedNow ? failure(s.outcome) : job.failure ?? failure(fromScheduler(s), s.code ?? undefined);
    } else {
      const truncated = job.result.finish_reason === "length";
      if (truncated && (req.schema || req.allow_truncated !== true)) error = failure("truncated");
      else if (!s.text.trim()) error = failure("empty_output");
      else if (req.schema) {
        try { json = JSON.parse(job.structured_mode === "checked-after" ? unfence(s.text) : s.text); } catch { error = failure("malformed_output", "not JSON"); }
        if (!error) { const p = validateAgainst(json, req.schema); if (p.length) error = failure("schema_mismatch", p[0]); }
      }
    }
    const ev = job.scope?.evidence ?? {};
    const metered = settle(job, { s, error, ev });
    if (!metered) error = failure("meter_unavailable");
    if (error) return { ...done(error, job), tool_proposals: ev.tool_proposals ?? [] };
    const b = job.binding;
    return {
      ok: true, task_id: task.task_id, attempt: task.attempt, text: s.text, ...(json !== undefined ? { json } : {}),
      truncated: job.result.finish_reason === "length", structured_mode: job.structured_mode, model_id: s.model_id,
      tokens_in: s.tokens_in, tokens_out: s.tokens_out, tool_proposals: ev.tool_proposals ?? [],
      timing: { queue_ms: s.queued_ms, run_ms: s.run_ms, ttft_ms: ev.ttft_ms ?? null, decode_ms: ev.decode_ms ?? null, total_ms: now() - t0 },
      run: Object.freeze({
        schema: RUN_SCHEMA, request_digest: digest({ ...req }), output_digest: sha256(s.text), model_id: s.model_id, model_digest: b.digest ?? null,
        template_sha256: b.template_sha256 ?? null, tokenizer_sha256: b.tokenizer_sha256 ?? null, backend: b.provider,
        served_model: ev.served_model ?? null, upstream_commit: upstream.commit ?? null,
        synthetic: b.synthetic === true, qualification: "unqualified",
      }),
    };
  }

  function settle(job, { s, error, ev }) {
    if (!job.reservation) return true;             // refused before anything was reserved
    const dispatched = job.scope?.dispatched === true;
    const known = s.outcome === "completed" ? { tokens_in: s.tokens_in, tokens_out: s.tokens_out } : { tokens_in: ev.tokens_in ?? null, tokens_out: ev.tokens_out ?? null };
    try {
      meter.settle(job.reservation, {
        outcome: !error ? "completed" : ["cancelled", "timeout", "halted"].includes(error.code) ? error.code : "failed",
        error_code: error?.code ?? null, ...known, dispatched, wall_ms: s.run_ms, queue_ms: s.queued_ms,
        ttft_ms: ev.ttft_ms ?? null, decode_ms: ev.decode_ms ?? null, memory_held: !job.finished, synthetic: job.binding?.synthetic === true,
      });
      job.settled = true;
      if (job.finished) meter.releaseMemory(job.reservation);
      return true;
    } catch { return false; }
  }

  /* Embeddings run on the loopback provider only, under the same checks. */
  async function embed(task, { model_id, texts, timeout_ms = 60_000 }, { signal } = {}) {
    const b = bindings.get(model_id), p = b && byProvider.get(b.provider);
    if (!p?.embed) return { ok: false, error: failure("capability_unsupported", "embeddings") };
    if (!Array.isArray(texts) || !texts.length || texts.some((t) => typeof t !== "string" || !t)) return { ok: false, error: failure("invalid_request", "texts") };
    if (stopped || (switch_file && readSwitch(switch_file) !== "enabled")) return { ok: false, error: failure("halted") };
    const bytes = texts.reduce((n, t) => n + Buffer.byteLength(t), 0);
    const tokens = Math.ceil(bytes / 3) + 8 * texts.length;
    const denied = await authorize({ ...task, kind: "embedding" }, { bytes, input_digest: digest(texts), max_tokens: tokens, timeout_ms }, model_id);
    if (denied) return { ok: false, error: denied };
    let ok = false;
    try { ok = await authorizeModel(b.provider, model_id) === true; } catch { /* denied */ }
    if (!ok) return { ok: false, error: failure("model_not_approved") };
    const r = meter.reserve({ task_id: task.task_id, attempt: task.attempt, model_id, backend: b.provider, context_tokens: tokens, tokens, wall_ms: timeout_ms, shared_bytes: b.shared_bytes, own_bytes: 0 });
    if (!r.ok) return { ok: false, error: failure(r.code, r.reason) };
    const t0 = now(), { signal: timer, clear } = deadlineIn(timeout_ms);
    let out = null, error = null;
    try { out = await p.embed({ texts, signal: signal ? AbortSignal.any([signal, timer]) : timer }); }
    catch (e) { error = failure(timer.aborted ? "timeout" : e?.code ?? "backend_error"); } finally { clear(); }
    try { meter.settle(r.reservation_id, { outcome: error ? (["timeout", "cancelled"].includes(error.code) ? error.code : "failed") : "completed", error_code: error?.code ?? null, tokens_in: out?.tokens_in ?? null, tokens_out: out ? 0 : null, wall_ms: now() - t0 }); }
    catch { error = failure("meter_unavailable"); }
    return error ? { ok: false, error } : { ok: true, model_id, ...out };
  }

  return Object.freeze({
    submit, embed, snapshot: () => ({ stopped, scheduler: scheduler.snapshot(), meter: meter.snapshot() }),
    halt: (reason = "operator") => meter.halt(reason), idle: () => scheduler.idle(),
    close: () => { offHalt(); offSwitch(); scheduler.halt(); },
  });
}
