// DSI's own scheduler and runtime behind the two ports the gateway calls (#10).
//
// The call shapes follow website contracts INT-053 (scheduler) and INT-049 (runtime), so the
// website modules can take these places once a person approves their import. This code is written
// for DSI and contains no website code. It has not been tested against the website's own suite.
export const RUNTIME_CONTRACT = "dsi.runtime-port.v1";
const RISKS = ["low", "medium", "high"];
const posInt = (n) => Number.isSafeInteger(n) && n > 0;
/** Unlike AbortSignal.timeout(), this keeps the process alive, so a hung call ends as a timeout and not as a silent exit. */
export function deadlineIn(ms) {
  const c = new AbortController(), t = setTimeout(() => c.abort(), ms);
  return { signal: c.signal, clear: () => clearTimeout(t) };
}
export const aborted = (signal) => new Promise((resolve) => {
  if (signal.aborted) resolve(); else signal.addEventListener("abort", resolve, { once: true });
});

/** providers: [{ id, locality, capabilities(), generate(call, { signal }) }]. Only local providers are accepted. */
export function createRuntime({ providers, authorizeModel = () => false }) {
  const byId = new Map(providers.map((p) => [p.id, p]));
  if (byId.size !== providers.length) throw new TypeError("duplicate provider");
  const no = (code) => ({ ok: false, error: { code } });

  async function capabilities(id, { signal } = {}) {
    const p = byId.get(id);
    if (!p) return no("provider-unknown");
    let c;
    try { c = await p.capabilities({ signal }); } catch { return no("provider-unavailable"); }
    if (c?.contract !== RUNTIME_CONTRACT || !Array.isArray(c.models) || c.models.some((m) => typeof m.id !== "string" || !posInt(m.context_tokens) || !posInt(m.max_output_tokens) || !Array.isArray(m.features))) return no("capabilities-invalid");
    return { ok: true, models: c.models };
  }

  async function generate(input, { signal } = {}) {
    const p = byId.get(input.provider);
    if (!p) return no("provider-unknown");
    if (!["loopback", "in-process"].includes(p.locality)) return no("remote-not-approved");
    let allowed = false;
    try { allowed = await authorizeModel(input.provider, input.model) === true; } catch { /* stays denied */ }
    if (!allowed) return no("model-not-approved");
    const caps = await capabilities(input.provider, { signal });
    if (!caps.ok) return signal?.aborted ? no("cancelled") : caps;
    const m = caps.models.find((x) => x.id === input.model);
    if (!m) return no("model-unsupported");
    if (input.response_format === "json" && !m.features.includes("json-output")) return no("capability-unsupported");
    if (input.max_output_tokens > m.max_output_tokens || input.context_tokens + input.max_output_tokens > m.context_tokens) return no("context-exceeded");

    if (signal?.aborted) return no("cancelled");
    const deadline = deadlineIn(input.deadline_ms);
    const both = signal ? AbortSignal.any([signal, deadline.signal]) : deadline.signal;
    const { provider: _p, deadline_ms: _d, context_tokens: _c, ...call } = input;
    const work = Promise.resolve().then(() => p.generate(call, { signal: both }));
    work.catch(() => {});                            // may settle after the caller has left
    let r;
    try { r = await Promise.race([work, aborted(both).then(() => null)]); } catch { r = undefined; } finally { deadline.clear(); }
    if (signal?.aborted) return no("cancelled");
    if (deadline.signal.aborted) return no("timeout");
    if (r === undefined) return no("provider-error");
    const u = r?.usage;
    if (typeof r?.text !== "string" || !["stop", "length"].includes(r.finish_reason) || !Number.isSafeInteger(u?.prompt_tokens) || u.prompt_tokens < 0
      || !Number.isSafeInteger(u.output_tokens) || u.output_tokens < 0 || u.output_tokens > input.max_output_tokens
      || (r.finish_reason === "length" && u.output_tokens !== input.max_output_tokens)) return no("malformed-output");
    if (input.response_format === "json") { try { JSON.parse(r.text); } catch { return no("malformed-output"); } }
    return { ok: true, result: { text: r.text, finish_reason: r.finish_reason, usage: { prompt_tokens: u.prompt_tokens, output_tokens: u.output_tokens } } };
  }
  return Object.freeze({ capabilities, generate });
}

/**
 * Picks the smallest model that is qualified, unrevoked and large enough for the task.
 * A task that names a model gets that model or a refusal.
 * registry: [{ model_id, digest, licence_qualified, revoked, capabilities: { kind: { qualified, evidence_ref } }, risk_ceiling, max_context_tokens, memory_mb }]
 */
export function route(task, { registry, hardware }) {
  if (!Number.isFinite(hardware?.memory_mb_available)) return { ok: false, code: "hardware_unknown" };
  const total = task.context_tokens + task.max_output_tokens;
  const qualified = registry.filter((m) => (task.model_id === undefined || m.model_id === task.model_id) && m.licence_qualified === true && m.revoked === false && typeof m.digest === "string"
    && Object.hasOwn(m.capabilities, task.kind) && m.capabilities[task.kind].qualified === true && m.capabilities[task.kind].evidence_ref
    && RISKS.includes(m.risk_ceiling) && RISKS.indexOf(task.risk) <= RISKS.indexOf(m.risk_ceiling));
  if (!qualified.length) return { ok: false, code: "no_qualified_model" };
  const roomy = qualified.filter((m) => total <= m.max_context_tokens);
  if (!roomy.length) return { ok: false, code: "context_too_large" };
  const fits = roomy.filter((m) => m.memory_mb <= hardware.memory_mb_available);
  if (!fits.length) return { ok: false, code: "insufficient_memory" };
  fits.sort((a, b) => a.memory_mb - b.memory_mb || (a.model_id < b.model_id ? -1 : 1));
  return { ok: true, model_id: fits[0].model_id };
}

/** limits: { max_concurrent, max_queued }. A slot stays taken until its backend has really stopped. */
export function createScheduler({ registry, hardware, runtime, limits }) {
  if (!posInt(limits?.max_concurrent) || !Number.isSafeInteger(limits.max_queued) || limits.max_queued < 0) throw new TypeError("limits");
  const queue = [], running = new Map(), seen = new Set(), waiters = new Set();
  let halted = false;
  const pump = () => {
    while (queue.length && running.size < limits.max_concurrent) queue.shift().start();
    if (!running.size && !queue.length) { for (const w of waiters) w(); waiters.clear(); }
  };

  async function submit(task, { prompt, signal } = {}) {
    const t0 = performance.now();
    const base = { task_id: task?.task_id ?? null, model_id: null, queued_ms: 0, run_ms: 0 };
    const stop = (outcome, code = null, more = {}) => ({ ...base, outcome, code, ...more });
    if (typeof task?.task_id !== "string" || !RISKS.includes(task.risk) || !posInt(task.context_tokens) || !posInt(task.max_output_tokens) || !posInt(task.timeout_ms)) return stop("refused", "invalid_task");
    if (halted) return stop("halted");
    if (seen.has(task.task_id)) return stop("refused", "duplicate_task_id");
    const r = route(task, { registry, hardware });
    if (!r.ok) return stop("refused", r.code);
    if (running.size >= limits.max_concurrent && queue.length >= limits.max_queued) return stop("overloaded");
    seen.add(task.task_id);
    base.model_id = r.model_id;

    const halt = new AbortController();
    const deadline = deadlineIn(task.timeout_ms);
    const all = AbortSignal.any([halt.signal, deadline.signal, ...(signal ? [signal] : [])]);
    const why = () => (halt.signal.aborted ? "halted" : signal?.aborted ? "cancelled" : "timeout");
    const entry = { halt };
    if (running.size >= limits.max_concurrent) {
      const started = new Promise((resolve) => { entry.start = () => { running.set(task.task_id, entry); resolve(true); }; });
      queue.push(entry);
      const go = await Promise.race([started, aborted(all).then(() => false)]);
      base.queued_ms = performance.now() - t0;
      if (!go && queue.includes(entry)) { queue.splice(queue.indexOf(entry), 1); deadline.clear(); pump(); return stop(why()); }
    } else running.set(task.task_id, entry);

    const t1 = performance.now();
    const work = Promise.resolve().then(() => runtime.generate({ model_id: r.model_id, prompt, max_tokens: task.max_output_tokens, signal: all }));
    work.catch(() => {}).finally(() => { running.delete(task.task_id); pump(); });
    let out, code = null;
    try { out = await Promise.race([work, aborted(all).then(() => null)]); } catch (e) { code = e?.message ?? "error"; } finally { deadline.clear(); }
    base.run_ms = performance.now() - t1;
    if (all.aborted) return stop(why());
    if (code !== null) return stop("runtime_error", "adapter_failed");
    if (typeof out?.text !== "string" || !Number.isSafeInteger(out.tokens_in) || !Number.isSafeInteger(out.tokens_out)) return stop("runtime_error", "malformed_runtime_output");
    if (out.tokens_out > task.max_output_tokens) return stop("output_limit_exceeded");
    return stop("completed", null, { text: out.text, tokens_in: out.tokens_in, tokens_out: out.tokens_out });
  }
  return Object.freeze({
    submit,
    halt() { halted = true; for (const e of [...queue, ...running.values()]) e.halt.abort(); },
    snapshot: () => ({ halted, running: running.size, queued: queue.length }),
    idle: () => (running.size || queue.length ? new Promise((r) => waiters.add(r)) : Promise.resolve()),
  });
}

/** What the gateway needs. loadUpstream() returns the same shape for approved website modules. */
export const PORTS = Object.freeze({ commit: null, runtime: { createRuntime }, routing: { createScheduler } });
