// Keeps local model servers within one memory budget (#10): loads on demand, evicts idle ones, restarts crashed ones.
//
//   const lease = await supervisor.acquire(model_id, { signal })   -> { endpoint, provider, release({ forget }) }
//
// - A model is loaded once, however many requests use it. A model in use is never evicted.
// - The least recently used idle model goes first. When nothing idle is left, the request is refused and not queued.
// - A crashed server is started again only a few times in a window. After that the model stays refused until reset().
// - A server that uses more memory than it reserved is stopped, when memory_of is given.
// - release({ forget: true }) stops the server when nobody else uses it. A slot keeps the text of its last prompt, and a
//   cancelled prompt can keep the processor busy for about a second. Stopping the process ends both at once.
// - The binary and the weights are checked against their digests before every start, so a restart cannot serve other bytes.
import { InferenceError } from "./errors.mjs";
import { sha256File, resolveInside } from "./preflight.mjs";
import { createLoopbackProvider } from "./providers/loopback.mjs";
import { startSidecar } from "./sidecar.mjs";

const posInt = (n) => Number.isSafeInteger(n) && n > 0;

/**
 * models: [{ model_id, required_bytes, weights_sha256, max_output_tokens, target }]
 *   target: arguments of startSidecar(): dialect, binary, binary_sha256, model_root, model_file, socket | port, alias, context_tokens, parallel, extra.
 *   required_bytes covers weights, every slot's cache and runtime buffers (see footprint() in benchmarks/hardware).
 * memory_of(server): bytes that its process uses now, or null when unknown. It is read after a load and after each release.
 * on_event({ event, model_id, ... }) gets fixed codes and numbers only.
 */
export function createSupervisor({ models, budget_bytes, max_restarts = 3, restart_window_ms = 600_000, start = startSidecar, hash = sha256File, now = () => performance.now(), memory_of = null, on_event = () => {} }) {
  if (!posInt(budget_bytes)) throw new InferenceError("insufficient_memory", "budget");
  const known = new Map(models.map((m) => [m.model_id, m])), slots = new Map();
  if (known.size !== models.length || models.some((m) => !posInt(m.required_bytes) || !/^[0-9a-f]{64}$/.test(m.weights_sha256 ?? ""))) throw new InferenceError("invalid_request", "models");
  let closed = false, turn = Promise.resolve();
  const counts = { loads: 0, hits: 0, evictions: 0, crashes: 0, refused: 0, over_reservation: 0, forgotten: 0 };
  const slotOf = (id) => slots.get(id) ?? slots.set(id, { id, state: "stopped", users: 0, last_used: 0, forget: false, over: false, server: null, crashes: [], starting: null }).get(id);
  /** A server that is stopping still holds its memory. */
  const held = () => [...slots.values()].filter((s) => s.state !== "stopped").reduce((n, s) => n + known.get(s.id).required_bytes, 0);
  const recent = (s) => { s.crashes = s.crashes.filter((t) => now() - t < restart_window_ms); return s.crashes.length; };

  /** True when the process uses more than its reservation. An unknown value is no proof of either. */
  function exceeds(s) {
    const used = s.server && memory_of ? memory_of(s.server) : null;
    if (!Number.isFinite(used) || used <= known.get(s.id).required_bytes) return false;
    counts.over_reservation++; s.over = true;
    on_event({ event: "over_reservation", model_id: s.id, used_bytes: used, reserved_bytes: known.get(s.id).required_bytes });
    return true;
  }
  /** Stops an unused server in its turn, so that no load counts its memory as free too early. */
  function retire(s, reason) {
    const work = turn.then(() => (s.users === 0 && s.state === "ready" ? stop(s, reason, { grace_ms: 0 }) : null));
    turn = work.catch(() => {});
    return work;
  }

  async function stop(s, reason, how) {
    const server = s.server;
    s.state = "stopping"; s.server = null;
    try { await server?.stop(how); } finally { s.state = "stopped"; s.forget = false; on_event({ event: "stopped", model_id: s.id, reason }); }
  }
  async function load(s, m) {
    const need = m.required_bytes;
    if (need > budget_bytes) throw new InferenceError("insufficient_memory", "model_over_budget");
    // Nothing is evicted unless that makes enough room.
    const idle = [...slots.values()].filter((x) => x !== s && x.state === "ready" && x.users === 0).sort((a, b) => a.last_used - b.last_used);
    const out = [];
    let free = budget_bytes - held();
    for (const x of idle) { if (free >= need) break; out.push(x); free += known.get(x.id).required_bytes; }
    if (free < need) throw new InferenceError("insufficient_memory", "models_in_use");
    for (const x of out) { counts.evictions++; await stop(x, "evicted"); }

    s.state = "starting";
    try {
      const file = resolveInside(m.target.model_root, m.target.model_file);
      if (!file || (await hash(file)) !== m.weights_sha256) throw new InferenceError("backend_identity_mismatch", "weights");
      const server = await start(m.target);
      if (closed) { await server.stop(); throw new InferenceError("halted"); }
      s.server = server; s.state = "ready"; counts.loads++;
      if (exceeds(s)) { await stop(s, "over_reservation"); throw new InferenceError("insufficient_memory", "reservation_exceeded"); }
      on_event({ event: "ready", model_id: s.id, load_ms: server.cold_load_ms });
      server.exit.then(() => {
        if (s.server !== server) return;                 // stopped on purpose
        s.server = null; s.state = "stopped"; s.crashes.push(now()); counts.crashes++;
        on_event({ event: "crashed", model_id: s.id });
      });
    } catch (e) {
      s.state = "stopped";
      if (e?.code === "backend_unavailable" || e?.code === "timeout") { s.crashes.push(now()); counts.crashes++; }
      throw e;
    }
  }

  /** Loads and evictions happen one at a time, so two requests cannot both count the same free memory. */
  function ready(s, m) {
    const work = turn.then(async () => {
      if (closed) throw new InferenceError("halted");
      // Its reservation is wrong, so it could push another model out of memory. Somebody has to correct the number.
      if (s.over) throw new InferenceError("insufficient_memory", "reservation_exceeded");
      if (s.state === "ready") { counts.hits++; return; }
      if (recent(s) > max_restarts) throw new InferenceError("backend_unavailable", "restart_limit");
      await load(s, m);
    });
    turn = work.catch(() => {});
    return work;
  }

  async function acquire(model_id, { signal } = {}) {
    const m = known.get(model_id);
    if (!m) throw new InferenceError("model_not_approved");
    if (closed) throw new InferenceError("halted");
    if (signal?.aborted) throw new InferenceError("cancelled");
    const s = slotOf(model_id);
    // Counted before waiting, so that nobody evicts the model between the load and its first use.
    s.users++;
    let done = false;
    const release = ({ forget = false } = {}) => {
      if (done) return Promise.resolve();
      done = true; s.users--; s.last_used = now(); s.forget ||= forget;
      const over = s.state === "ready" && !s.over && exceeds(s);
      if (s.users > 0 || s.state !== "ready" || !(over || s.over || s.forget)) return Promise.resolve();
      if (s.forget) counts.forgotten++;
      // Nobody waits for an answer of this server, so it does not get time to finish one.
      return retire(s, s.over ? "over_reservation" : "forgotten").catch(() => {});
    };
    try {
      await ready(s, m);
      if (signal?.aborted) throw new InferenceError("cancelled");
      const { endpoint } = s.server ?? (() => { throw new InferenceError("backend_unavailable", "crashed"); })();
      const t = m.target;
      return { model_id, endpoint, provider: createLoopbackProvider({ id: `local-${model_id}`, dialect: t.dialect, endpoint, model: { id: model_id, wire_id: t.alias, context_tokens: t.context_tokens, max_output_tokens: m.max_output_tokens, ...(m.embeddings ? { embeddings: true } : {}) } }), release };
    } catch (e) { counts.refused++; release(); throw e; }
  }

  /** Runs jobs so that each model is loaded once: jobs for a loaded model first, then the rest grouped by model. */
  async function runGrouped(jobs, work, { signal } = {}) {
    const order = [...new Set(jobs.map((j) => j.model_id))].sort((a, b) => Number(slotOf(b).state === "ready") - Number(slotOf(a).state === "ready"));
    const out = new Array(jobs.length);
    for (const id of order) for (const [i, j] of jobs.entries()) {
      if (j.model_id !== id) continue;
      try { const l = await acquire(id, { signal }); try { out[i] = { ok: true, value: await work(j, l) }; } finally { l.release(); } } catch (e) { out[i] = { ok: false, code: typeof e?.code === "string" ? e.code : "backend_error" }; }
    }
    return out;
  }

  return Object.freeze({
    acquire, runGrouped,
    reset(model_id) { const s = slots.get(model_id); if (s) { s.crashes = []; s.over = false; } },
    snapshot: () => ({ budget_bytes, held_bytes: held(), closed, counts: { ...counts }, models: [...known.keys()].map((id) => { const s = slots.get(id); return { model_id: id, state: s?.state ?? "stopped", users: s?.users ?? 0, recent_crashes: s ? recent(s) : 0 }; }) }),
    async close() { closed = true; await turn; await Promise.all([...slots.values()].filter((s) => s.server).map((s) => stop(s, "closed"))); },
  });
}
