// Checks the supervisor and the loopback client against a real server process (#10):
//   node benchmarks/hardware/reliability.mjs SPEC.json
//
// SPEC is the one of runtime.mjs: two models, synthetic weights only. Each row is passed or failed, with what was measured.
// It shows how the software behaves. It says nothing about the quality of a model.
import { closeSync, openSync, readFileSync, readSync, readdirSync } from "node:fs";
import os from "node:os";
import { createSupervisor } from "../../src/inference/supervisor.mjs";
import { validateAgainst } from "../../src/inference/structured.mjs";
import { pretty } from "../../src/lib/canonical.mjs";
import { DsiError, fail } from "../../src/lib/errors.mjs";
import { call } from "./runtime.mjs";
import { seal } from "./trials.mjs";

/** Memory that a process holds now: pages in use, with the weights that are mapped from the file. */
export const residentBytes = (pid) => { try { return Number(/^VmRSS:\s+(\d+) kB/m.exec(readFileSync(`/proc/${pid}/status`, "utf8"))[1]) * 1024; } catch { return null; } };
/** Looks for a text in the memory that a process can write. Only for a process that this program started. */
export function memoryHolds(pid, needle) {
  const fd = readFileSync(`/proc/${pid}/maps`, "utf8").split("\n").filter((l) => /^\S+ rw/.test(l) && !/\[v/.test(l)).map((l) => l.split(" ")[0].split("-").map((x) => parseInt(x, 16)));
  const mem = openSync(`/proc/${pid}/mem`), want = Buffer.from(needle), size = 1 << 22, buffer = Buffer.alloc(size + want.length);
  try { for (const [from, to] of fd) for (let at = from; at < to; at += size) { let n = 0; try { n = readSync(mem, buffer, 0, Math.min(buffer.length, to - at), at); } catch { continue; } if (buffer.subarray(0, n).includes(want)) return true; } } finally { closeSync(mem); }
  return false;
}
const alive = (pid) => { try { process.kill(pid, 0); return !/^State:\s+Z/m.test(readFileSync(`/proc/${pid}/status`, "utf8")); } catch { return false; } };
const wait = (ms) => new Promise((r) => { setTimeout(r, ms); });
const text = (seed, chars) => { let s = `${seed} `; for (let i = 0; s.length < chars; i++) s += `line ${i} of a made-up text. `; return s.slice(0, chars); };
const codeOf = (p) => p.then(() => "ok", (e) => e.code ?? e.message);

export async function reliability(spec) {
  if (spec.synthetic !== true) fail("refused", "synthetic_weights_only");
  const [main, second] = spec.models, pids = new Map(), rows = [], { startSidecar } = await import("../../src/inference/sidecar.mjs");
  const start = async (t) => { const s = await startSidecar(t); pids.set(t.alias, s.pid); return s; };
  const make = (o = {}, models = spec.models) => createSupervisor({ models: models.map((m) => ({ max_output_tokens: 512, ...m })), budget_bytes: Math.max(...models.map((m) => m.required_bytes)), start, memory_of: (s) => residentBytes(s.pid), ...o });
  const check = async (id, work) => { try { const { ok, ...measured } = await work(); rows.push({ id, outcome: ok ? "passed" : "failed", measured }); } catch (e) { rows.push({ id, outcome: "failed", measured: { error: e.code ?? e.message } }); } };
  let sup = make(), lease = await sup.acquire(main.model_id);
  const pid = () => pids.get(main.target.alias), p = () => lease.provider, limit = main.target.context_tokens;
  // How many characters fill most of the context. Tokenizers differ, so it is measured.
  const per = 400 / ((await call(p(), text("m", 800), { out: 1 })).tokens_in - (await call(p(), text("m", 400), { out: 1 })).tokens_in), most = Math.floor(limit * 0.9 * per);

  await check("memory_within_reservation", async () => {
    await Promise.all(Array.from({ length: main.target.parallel ?? 1 }, (_, i) => call(p(), text(`full${i}`, most), { out: 64, seed: 1 })));
    const used = residentBytes(pid());
    return { ok: used <= main.required_bytes, used_bytes: used, reserved_bytes: main.required_bytes };
  });
  await check("wrong_reservation_is_refused", async () => {
    // Its own socket, because the first server still uses the other one.
    const m = { ...second, required_bytes: 4_000_000, target: { ...second.target, socket: `${second.target.socket.slice(0, -5)}-low.sock` } }, s = make({}, [m]);
    try { const first = await codeOf(s.acquire(m.model_id)), again = await codeOf(s.acquire(m.model_id)); return { ok: first === "insufficient_memory" && again === first && !alive(pids.get(m.target.alias)), first, again }; } finally { await s.close(); }
  });
  await check("prompt_over_the_context_is_refused", async () => {
    const code = await codeOf(call(p(), text("long", most * 2), { out: 8 })), after = await codeOf(call(p(), "short", { out: 4 }));
    return { ok: code === "context_exceeded" && after === "ok", code, next_request: after };
  });
  await check("answer_stops_at_the_limit_and_says_so", async () => {
    const r = await call(p(), "Count.", { out: 24, seed: 3 });
    return { ok: r.tokens_out <= 24 && (r.finish === "length") === (r.tokens_out === 24), tokens_out: r.tokens_out, finish: r.finish };
  });
  await check("token_counts_match_for_the_same_prompt", async () => {
    const body = text("count", 900), alone = await call(p(), body, { out: 16, seed: 5 }), many = await Promise.all([0, 1, 2, 3].map((i) => call(p(), i === 2 ? body : text(`other${i}`, 300 * (i + 1)), { out: 16, seed: 5 })));
    const again = await call(p(), body, { out: 16 }), counts = [alone, many[2], again].map((r) => r.tokens_in);
    return { ok: new Set(counts).size === 1 && counts[0] > 0, prompt_tokens: counts, others: many.filter((_, i) => i !== 2).map((r) => r.tokens_in) };
  });
  await check("streamed_pieces_equal_the_answer", async () => {
    let seen = "", n = 0; const r = await call(p(), "Say something.", { out: 96, seed: 7, on_text: (s) => { seen += s; n++; } });
    return { ok: seen === r.text && n > 1, pieces: n, characters: r.text.length };
  });
  await check("nothing_is_streamed_after_a_stop", async () => {
    const c = new AbortController(); let n = 0, late = 0;
    const code = await codeOf(call(p(), "Say more.", { out: 400, seed: 9, signal: c.signal, on_text: () => { if (c.signal.aborted) late++; else if (++n === 3) c.abort(); } }));
    await wait(200);
    return { ok: code === "cancelled" && late === 0, code, pieces_before: n, pieces_after: late };
  });
  await check("structured_output_is_valid_or_refused", async () => {
    const schema = { type: "object", required: ["kind", "n"], additionalProperties: false, properties: { kind: { enum: ["a", "b"] }, n: { type: "integer" } } }, r = { valid: 0, cut_off: 0, refused: 0, wrong: 0 };
    for (let seed = 1; seed <= 8; seed++) {
      const x = await call(p(), "Return the object.", { out: seed % 2 ? 64 : 4, seed, schema }).catch(() => null);
      let bad = true; try { bad = validateAgainst(JSON.parse(x.text), schema).length > 0; } catch { /* not JSON */ }
      r[!x ? "refused" : !bad ? "valid" : x.finish === "length" ? "cut_off" : "wrong"]++;
    }
    return { ok: r.wrong === 0 && r.valid > 0, ...r };
  });
  const secret = `needle-${"q7x".repeat(6)}-end`;
  await check("the_server_keeps_the_last_prompt_in_memory", async () => {
    await call(p(), `${secret} ${text("s", 300)}`, { out: 4 });
    // This row records a property of the runtime. forget is the answer to it.
    return { ok: true, holds_prompt_text: memoryHolds(pid(), secret), open_files: readdirSync(`/proc/${pid()}/fd`).length };
  });
  await check("forget_ends_the_process_and_its_memory", async () => {
    const old = pid(), t0 = performance.now(); await lease.release({ forget: true }); const stopped = performance.now() - t0, gone = !alive(old);
    lease = await sup.acquire(main.model_id);
    return { ok: gone && pid() !== old && !memoryHolds(pid(), secret), stopped_ms: Math.round(stopped), ready_again_ms: Math.round(performance.now() - t0) };
  });
  await check("cancel_with_forget_frees_the_processor", async () => {
    const all = { plain_idle_ms: [], forget_idle_ms: [] }, ticks = (id) => { const f = readFileSync(`/proc/${id}/stat`, "utf8"), x = f.slice(f.lastIndexOf(")") + 2).split(" "); return Number(x[11]) + Number(x[12]); };
    for (let i = 0; i < 4; i++) for (const forget of [false, true]) {
      const c = new AbortController(), run = codeOf(call(p(), text(`stop${i}${forget}`, most), { out: 64, seed: 1, signal: c.signal }));
      await wait(60); const t0 = performance.now(), id = pid(); c.abort(); if ((await run) !== "cancelled") return { ok: false, code: await run };
      if (forget) { await lease.release({ forget: true }); if (alive(id)) return { ok: false }; all.forget_idle_ms.push(Math.round(performance.now() - t0)); lease = await sup.acquire(main.model_id); continue; }
      let last = ticks(id), quiet = performance.now();
      while (performance.now() - quiet < 60) { await wait(5); const n = ticks(id); if (n !== last) { last = n; quiet = performance.now(); } }
      all.plain_idle_ms.push(Math.round(quiet - t0));
    }
    return { ok: Math.max(...all.forget_idle_ms) < 200, ...all };
  });
  await check("a_crash_ends_the_request_and_the_next_one_works", async () => {
    const run = codeOf(call(p(), text("crash", most), { out: 200, seed: 1 })); await wait(80); process.kill(pid(), "SIGKILL");
    const code = await run; await lease.release(); await wait(20); lease = await sup.acquire(main.model_id);
    return { ok: ["backend_unavailable", "backend_error"].includes(code) && (await codeOf(call(p(), "again", { out: 4 }))) === "ok", code, crashes: sup.snapshot().counts.crashes };
  });
  await check("a_model_in_use_is_not_evicted_and_an_idle_one_is", async () => {
    const busy = await codeOf(sup.acquire(second.model_id)); await lease.release();
    const old = pid(), other = await sup.acquire(second.model_id), gone = !alive(old); await other.release(); lease = await sup.acquire(main.model_id);
    return { ok: busy === "insufficient_memory" && gone && !alive(pids.get(second.target.alias)), while_busy: busy, evictions: sup.snapshot().counts.evictions };
  });
  await check("repeated_crashes_stop_the_restarts", async () => {
    await lease.release(); await sup.close(); sup = make({ max_restarts: 1 });
    const codes = [];
    for (let i = 0; i < 3; i++) { try { lease = await sup.acquire(main.model_id); codes.push("ok"); process.kill(pid(), "SIGKILL"); await lease.release(); await wait(30); } catch (e) { codes.push(e.code); } }
    return { ok: codes.join() === "ok,ok,backend_unavailable", codes };
  });
  await check("closing_leaves_no_process", async () => { await sup.close(); await wait(20); const left = [...pids.values()].filter(alive); return { ok: left.length === 0, left: left.length }; });
  const passed = rows.filter((r) => r.outcome === "passed").length;
  return { schema: "dsi.runtime-reliability.v1", synthetic: true, weights: "random", quality: null, machine: { cpu: os.cpus()[0]?.model ?? null, cpus: os.availableParallelism() }, runtime_sha256: main.target.binary_sha256, weights_sha256: spec.models.map((m) => m.weights_sha256), passed, failed: rows.length - passed, rows };
}

if (process.argv[1]?.endsWith("benchmarks/hardware/reliability.mjs")) {
  try { const r = seal(await reliability(JSON.parse(readFileSync(process.argv[2], "utf8")))); process.stdout.write(pretty(r)); process.exitCode = r.failed ? 1 : 0; } catch (e) { process.stderr.write(`${e instanceof DsiError ? e.code : e.message}\n`); process.exitCode = 1; }
}
