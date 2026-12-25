// Measures the local runtime path itself (#10, #32):  node benchmarks/hardware/runtime.mjs SPEC.json
//
// SPEC: { synthetic: true, models: [{ model_id, required_bytes, weights_sha256, target }], contexts?, concurrency?, repeats? }
// It accepts synthetic weights only. A named model goes through `cli.mjs trial`, which checks its terms first.
// The output is noise, so task success stays null. Times hold for this machine, this build and this model shape.
import { readFileSync } from "node:fs";
import os from "node:os";
import { createSupervisor } from "../../src/inference/supervisor.mjs";
import { newScope, runInScope } from "../../src/inference/scope.mjs";
import { validateAgainst } from "../../src/inference/structured.mjs";
import { pretty } from "../../src/lib/canonical.mjs";
import { DsiError, fail } from "../../src/lib/errors.mjs";
import { percentile } from "../../src/telemetry/economics.mjs";
import { procMemory, seal } from "./trials.mjs";

const round = (x, d = 1) => (Number.isFinite(x) ? Math.round(x * 10 ** d) / 10 ** d : null);
const mid = (xs) => round(percentile(xs, 50));
const words = (seed, chars) => { let s = `${seed} `; for (let i = 0; s.length < chars; i++) s += `item ${i} is a synthetic line. `; return s.slice(0, chars); };
const SCHEMAS = [
  { type: "object", required: ["ok"], additionalProperties: false, properties: { ok: { type: "boolean" } } },
  { type: "object", required: ["kind", "n"], additionalProperties: false, properties: { kind: { enum: ["a", "b", "c"] }, n: { type: "integer" } } },
  { type: "object", required: ["items"], additionalProperties: false, properties: { items: { type: "array", maxItems: 3, items: { type: "string", maxLength: 12 } } } },
];
/** Processor time of a process, in clock ticks of 10 ms. */
const ticks = (pid) => { const f = readFileSync(`/proc/${pid}/stat`, "utf8"); const x = f.slice(f.lastIndexOf(")") + 2).split(" "); return Number(x[11]) + Number(x[12]); };

/** One request. seed undefined lets the server reuse a prefix that it still holds. */
export async function call(provider, content, { out = 32, seed, schema, signal, on_text } = {}) {
  const scope = newScope({ schema, on_text }), t0 = performance.now();
  const r = await runInScope(scope, () => provider.generate({ messages: [{ role: "user", content }], max_output_tokens: out, temperature: seed === undefined ? 0 : 1, seed, ...(schema ? { response_format: "json" } : {}) }, { signal }));
  const e = scope.evidence;
  return { text: r.text, finish: r.finish_reason, tokens_in: e.tokens_in, tokens_out: e.tokens_out, ttft_ms: e.ttft_ms, wall_ms: performance.now() - t0, prompt_ms: e.prompt_ms ?? null, decode_ms: e.decode_ms ?? null };
}

export async function measure(spec, { memory = procMemory, start, on_step = () => {} } = {}) {
  if (spec.synthetic !== true) fail("refused", "synthetic_weights_only", "use cli.mjs trial for a named model");
  const contexts = spec.contexts ?? [500, 1500, 3500], levels = spec.concurrency ?? [1, 2, 4], repeats = spec.repeats ?? 3;
  const [main, second] = spec.models, events = [], pids = new Map();
  const spawn = start ?? (await import("../../src/inference/sidecar.mjs")).startSidecar;
  const sup = createSupervisor({
    models: spec.models.map((m) => ({ max_output_tokens: 512, ...m })), budget_bytes: spec.budget_bytes ?? main.required_bytes, on_event: (e) => events.push(e),
    start: async (t) => { const s = await spawn(t); pids.set(t.alias, s.pid); return s; },
  });
  const out = {
    schema: "dsi.runtime-bench.v1", synthetic: true, weights: "random", task_success: null, cost_per_correct_task: null, energy_wh: null,
    machine: { cpu: os.cpus()[0]?.model ?? null, cpus: os.availableParallelism(), memory_bytes: os.totalmem(), kernel: os.release() },
    models: spec.models.map((m) => ({ model_id: m.model_id, weights_sha256: m.weights_sha256, runtime_sha256: m.target.binary_sha256, context_tokens: m.target.context_tokens, parallel: m.target.parallel ?? 1, batch_tokens: m.target.batch_tokens ?? 512, prompt_cache_mb: m.target.prompt_cache_mb ?? 0, extra: m.target.extra ?? [] })),
  };
  try {
    // Loading: a new process each time. The weights file is in the page cache, so this is not a cold disk.
    let lease = null;
    const loads = [];
    if (second) {
      for (let i = 0; i < repeats; i++) for (const m of [second, main]) {
        const t0 = performance.now(); lease = await sup.acquire(m.model_id);
        loads.push({ model_id: m.model_id, switch_ms: round(performance.now() - t0) });
        if (m !== main || i < repeats - 1) lease.release();
      }
    } else lease = await sup.acquire(main.model_id);
    out.load = { page_cache: "warm", server_ready_ms_p50: mid(events.filter((e) => e.event === "ready" && e.model_id === main.model_id).map((e) => e.load_ms)), switch_ms_p50: second ? mid(loads.filter((l) => l.model_id === main.model_id).map((l) => l.switch_ms)) : null, evictions: sup.snapshot().counts.evictions };
    const p = lease.provider, pid = pids.get(main.target.alias);

    // Characters for a wanted prompt length.
    const a = await call(p, words("size", 400), { out: 1 }), b = await call(p, words("size", 800), { out: 1 });
    const per = (b.tokens_in - a.tokens_in) / 400, chars = (tokens) => Math.max(20, Math.floor(400 + (tokens - a.tokens_in) / per));

    on_step("context");
    // Prompt length, and what a kept prefix saves. The second prompt shares all but its last 40 characters.
    out.context = [];
    for (const n of contexts) {
      const fresh = [], reused = [];
      for (let i = 0; i < repeats; i++) {
        const body = words(`c${n}r${i}`, chars(n) - 40);
        fresh.push(await call(p, `${body}${"first question ".repeat(3).slice(0, 40)}`));
        reused.push(await call(p, `${body}${"other question ".repeat(3).slice(0, 40)}`));
      }
      const speed = (r) => (r.tokens_out > 1 ? ((r.tokens_out - 1) * 1000) / (r.wall_ms - r.ttft_ms) : null);
      out.context.push({ prompt_tokens: fresh[0].tokens_in, first_token_ms_p50: mid(fresh.map((r) => r.ttft_ms)), first_token_same_prefix_ms_p50: mid(reused.map((r) => r.ttft_ms)), prompt_tokens_per_s_p50: mid(fresh.map((r) => (r.prompt_ms ? (r.tokens_in * 1000) / r.prompt_ms : null))), output_tokens_per_s_p50: mid(fresh.map(speed)), wall_ms_p50: mid(fresh.map((r) => r.wall_ms)), output_tokens: fresh.map((r) => r.tokens_out) });
    }

    on_step("concurrency");
    // Requests at once, each with its own prompt.
    out.concurrency = [];
    const jobs = Array.from({ length: Math.max(...levels) * 2 }, (_, i) => words(`job ${i}`, chars(512)));
    for (const k of levels.filter((x) => x <= (main.target.parallel ?? 1))) {
      const t0 = performance.now(), rs = []; let next = 0;
      await Promise.all(Array.from({ length: k }, async () => { while (next < jobs.length) rs.push(await call(p, jobs[next++], { out: 64, seed: 1 })); }));
      const wall = performance.now() - t0;
      out.concurrency.push({ at_once: k, requests: rs.length, wall_ms: round(wall), output_tokens_per_s: round((rs.reduce((s, r) => s + r.tokens_out, 0) * 1000) / wall), latency_ms_p50: mid(rs.map((r) => r.wall_ms)), latency_ms_max: round(Math.max(...rs.map((r) => r.wall_ms))), first_token_ms_p50: mid(rs.map((r) => r.ttft_ms)) });
    }

    on_step("same_token_budget");
    // One long call against several short ones that read the same number of prompt tokens in total.
    const total = contexts.at(-1), solo = [], split = [];
    for (let i = 0; i < repeats; i++) {
      solo.push(await call(p, words(`solo${i}`, chars(total)), { out: 32, seed: 1 }));
      const t0 = performance.now();
      const rs = await Promise.all([0, 1, 2, 3].map((j) => call(p, words(`split${i}${j}`, chars(total / 4)), { out: 8, seed: 1 })));
      split.push({ wall_ms: performance.now() - t0, tokens: rs.reduce((s, r) => s + r.tokens_in + r.tokens_out, 0) });
    }
    out.same_token_budget = { one_call: { tokens: solo[0].tokens_in + solo[0].tokens_out, wall_ms_p50: mid(solo.map((r) => r.wall_ms)) }, four_calls: { tokens: split[0].tokens, wall_ms_p50: mid(split.map((r) => r.wall_ms)) }, quality: null };

    on_step("cancel");
    // Cancellation: until the caller is free, and until the server stops using the processor.
    const cancels = [];
    for (const phase of ["prompt", "answer"]) for (let i = 0; i < repeats; i++) {
      const c = new AbortController(); let t0 = 0;
      const stop = () => { if (!t0) { t0 = performance.now(); c.abort(); } };
      const run = call(p, words(`cancel${phase}${i}`, chars(phase === "prompt" ? total : 256)), { out: 512, seed: 1, signal: c.signal, on_text: phase === "answer" ? stop : undefined }).then(() => "finished", (e) => e.code);
      if (phase === "prompt") setTimeout(stop, 60);
      const code = await run, returned = performance.now() - t0;
      if (code !== "cancelled") { cancels.push({ phase, code }); continue; }
      let last = ticks(pid), quiet = performance.now();
      while (performance.now() - quiet < 60 && performance.now() - t0 < 20_000) { await new Promise((r) => setTimeout(r, 5)); const n = ticks(pid); if (n !== last) { last = n; quiet = performance.now(); } }
      cancels.push({ phase, code, returned_ms: returned, idle_ms: quiet - t0 });
    }
    const of = (ph, k) => cancels.filter((x) => x.phase === ph && x.code === "cancelled").map((x) => x[k]);
    out.cancel = Object.fromEntries(["prompt", "answer"].map((ph) => [ph, { cancelled: of(ph, "idle_ms").length, attempts: repeats, caller_free_ms_max: round(Math.max(...of(ph, "returned_ms"))), server_idle_ms_max: round(Math.max(...of(ph, "idle_ms"))) }]));

    on_step("structured");
    // Structured output with a schema, with enough room and with too little.
    const check = async (cap) => {
      const r = { attempts: 0, valid: 0, cut_off: 0, invalid: 0, backend_error: 0 };
      for (const schema of SCHEMAS) for (let seed = 1; seed <= repeats * 2; seed++) {
        r.attempts++;
        const x = await call(p, "Return the object.", { out: cap, seed, schema }).catch((e) => { if (e.code !== "backend_error") throw e; return null; });
        if (!x) { r.backend_error++; continue; }
        let bad = true; try { bad = validateAgainst(JSON.parse(x.text), schema).length > 0; } catch { /* not JSON */ }
        if (!bad) r.valid++; else if (x.finish === "length") r.cut_off++; else r.invalid++;
      }
      return r;
    };
    out.structured = { room_for_256_tokens: await check(256), room_for_8_tokens: await check(8) };
    // Many different prompts, one after another. The memory of the server must stay where it is.
    const rss = [memory(pid).peak_bytes];
    for (let i = 0; i < 24; i++) await call(p, words(`other ${i}`, chars(1000)), { out: 1 });
    rss.push(memory(pid).peak_bytes);
    out.memory = { growth_over_24_prompts_bytes: rss[0] === null ? null : rss[1] - rss[0], ...memory(pid), reserved_bytes: main.required_bytes };

    on_step("restart");
    // A killed server is replaced on the next request.
    const running = call(p, words("crash", chars(total)), { out: 256, seed: 1 }).then(() => "finished", (e) => e.code);
    setTimeout(() => process.kill(pid, "SIGKILL"), 50);
    const lost = await running, t0 = performance.now();
    lease.release();
    while (sup.snapshot().counts.crashes === 0) await new Promise((r) => setTimeout(r, 1));
    const again = await sup.acquire(main.model_id), back = await call(again.provider, "hello", { out: 4 });
    out.restart = { running_request: lost, new_pid: pids.get(main.target.alias) !== pid, answering_again_ms: round(performance.now() - t0), tokens_out: back.tokens_out };
    again.release();
    out.supervisor = sup.snapshot().counts;
  } finally { await sup.close(); }
  return seal(out);
}

if (import.meta.main ?? process.argv[1]?.endsWith("benchmarks/hardware/runtime.mjs")) {
  try { process.stdout.write(pretty(await measure(JSON.parse(readFileSync(process.argv[2], "utf8")), { on_step: (x) => process.stderr.write(`${Math.round(process.uptime())} s: ${x}\n`) }))); }
  catch (e) { process.stderr.write(`${e instanceof DsiError ? `${e.code}: ${e.detail ?? ""}` : (e.code ?? e.stack)}\n`); process.exitCode = 1; }
}
