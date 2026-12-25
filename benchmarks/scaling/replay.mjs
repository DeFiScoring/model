// Replays a fixed task mix on one machine model at rising load (#32).
//
// Inference, simulation and node I/O have separate queues and workers. Inference also has memory:
// a model that is not resident has to be loaded, and idle models are evicted to make room.
import { fail } from "../../src/lib/errors.mjs";
import { compare } from "../../src/lib/canonical.mjs";
import { percentile } from "../../src/telemetry/economics.mjs";
import { generator } from "./stress.mjs";

export const QUEUES = Object.freeze(["inference", "simulation", "node_io"]);

/**
 * machine: { memory_bytes, storage_bytes_per_s, workers: { inference, simulation, node_io }, max_queue,
 *            models: { id: { weights_bytes, own_bytes } } }
 * tasks: [{ id, queue, at_ms, service_ms, model? }]
 */
export function replay(tasks, machine) {
  if (Array.isArray(machine)) fail("refused", "independent_machines_cannot_pool");
  if (QUEUES.some((q) => !(machine.workers[q] >= 0)) || !(machine.storage_bytes_per_s > 0)) fail("usage", "bad_machine");
  const todo = [...tasks].sort((a, b) => a.at_ms - b.at_ms || compare(a.id, b.id));
  const waiting = Object.fromEntries(QUEUES.map((q) => [q, []])), running = [], resident = new Map(), done = [], refused = [];
  const busy = Object.fromEntries(QUEUES.map((q) => [q, 0]));
  let now = 0, swaps = 0, load_ms = 0, own = 0, peak = 0;
  const used = () => own + [...resident.keys()].reduce((n, m) => n + machine.models[m].weights_bytes, 0);
  const active = (m) => running.some((r) => r.task.model === m);

  function admit(t) {
    if (t.queue !== "inference") return 0;
    const m = machine.models[t.model];
    if (resident.has(t.model)) { if (used() + m.own_bytes > machine.memory_bytes) return null; resident.delete(t.model); resident.set(t.model, true); own += m.own_bytes; return 0; }
    const need = m.weights_bytes + m.own_bytes, idle = [...resident.keys()].filter((x) => !active(x));
    let free = machine.memory_bytes - used();
    const evict = [];
    for (const x of idle) { if (free >= need) break; evict.push(x); free += machine.models[x].weights_bytes; }
    if (free < need) return null;                        // running work holds the memory: wait
    for (const x of evict) resident.delete(x);
    resident.set(t.model, true); own += m.own_bytes; swaps++;
    const ms = (m.weights_bytes / machine.storage_bytes_per_s) * 1000;
    load_ms += ms;
    return ms;
  }
  const start = () => {
    for (const q of QUEUES) while (waiting[q].length && running.filter((r) => r.task.queue === q).length < machine.workers[q]) {
      const extra = admit(waiting[q][0]);
      if (extra === null) break;
      const t = waiting[q].shift(), ms = extra + t.service_ms;
      running.push({ task: t, end: now + ms, start: now }); busy[q] += ms;
      peak = Math.max(peak, used());
    }
  };
  while (todo.length || running.length) {
    now = Math.min(todo[0]?.at_ms ?? Infinity, ...running.map((r) => r.end));
    for (let i = running.length - 1; i >= 0; i--) if (running[i].end <= now) {
      const [r] = running.splice(i, 1);
      if (r.task.queue === "inference") own -= machine.models[r.task.model].own_bytes;
      done.push({ id: r.task.id, queue: r.task.queue, wait_ms: r.start - r.task.at_ms, total_ms: r.end - r.task.at_ms });
    }
    while (todo.length && todo[0].at_ms <= now) {
      const t = todo.shift(), m = t.queue === "inference" ? machine.models[t.model] : null;
      const why = !QUEUES.includes(t.queue) ? "unknown_queue" : t.queue === "inference" && !m ? "unknown_model" : m && m.weights_bytes + m.own_bytes > machine.memory_bytes ? "memory_overflow"
        : machine.workers[t.queue] === 0 ? "no_worker" : waiting[t.queue].length >= machine.max_queue ? "queue_full" : null;
      if (why) refused.push({ id: t.id, queue: t.queue, reason: why }); else waiting[t.queue].push(t);
    }
    start();
  }
  const span = Math.max(now, 1);
  const queues = Object.fromEntries(QUEUES.map((q) => {
    const d = done.filter((x) => x.queue === q);
    return [q, { done: d.length, refused: refused.filter((x) => x.queue === q).length, wait_ms_p50: percentile(d.map((x) => x.wait_ms), 50), wait_ms_p95: percentile(d.map((x) => x.wait_ms), 95), utilization: machine.workers[q] ? busy[q] / (machine.workers[q] * span) : 0 }];
  }));
  return { queues, refused, swaps, load_ms, peak_bytes: peak, span_ms: span };
}

/** The same tasks at every load level. Only the gaps between arrivals shrink. */
export function makeMix({ seed, hours, per_hour, shapes }) {
  const g = generator(seed, "mix", 0), tasks = [];
  for (const s of shapes) for (let i = 0; i < Math.round(per_hour * hours * s.share); i++) {
    tasks.push({ id: `${s.name}.${i}`, queue: s.queue, at_ms: g.uniform() * hours * 3_600_000, service_ms: s.service_ms * (0.5 + g.uniform()), ...(s.model ? { model: s.model } : {}) });
  }
  return tasks;
}
export function sweep({ tasks, machine, levels, max_wait_p95_ms }) {
  const rows = levels.map((load) => {
    const r = replay(tasks.map((t) => ({ ...t, at_ms: t.at_ms / load })), machine);
    const over = QUEUES.filter((q) => r.queues[q].refused > 0 || (r.queues[q].wait_ms_p95 ?? 0) > max_wait_p95_ms);
    return { load, saturated: over, ...r, refused: r.refused.length };
  });
  const first = rows.find((r) => r.saturated.length);
  return { rows, saturates_at: first?.load ?? null, bottleneck: first?.saturated ?? [], swap_share: rows[0].load_ms / Math.max(1, rows[0].queues.inference.utilization * rows[0].span_ms * machine.workers.inference) };
}
