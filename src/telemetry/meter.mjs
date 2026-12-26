/* Reservations and budgets for local work (#11).
 *
 * reserve() is called before every dispatch and settle() exactly once after
 * it. Both are ledger events, so the counters are a pure replay of the ledger
 * and a restart sees the same totals.
 *
 * - Memory pools are separate: simulation cannot use inference memory. A model's
 *   weights (shared_bytes) count once however many requests use them; each
 *   request adds its own KV cache (own_bytes). A pool belongs to one machine.
 * - Running out of memory refuses one dispatch. Going over a task or run budget
 *   is a breach: it is recorded and every later dispatch for that task, or for
 *   the whole run, is refused.
 * - If the backend gave no token counts the full reservation is charged.
 */
import crypto from "node:crypto";

const posInt = (n) => Number.isSafeInteger(n) && n > 0;
const LIMITS = ["max_tokens", "max_wall_ms", "max_steps"];

function checkBudget(name, b) {
  if (!b || LIMITS.some((k) => !posInt(b[k]))) throw new Error(`${name} budget needs positive ${LIMITS.join(", ")}`);
}

export function createMeter({ ledger, pools, task_budget, run_budget, owner = `run-${crypto.randomUUID()}` }) {
  checkBudget("task", task_budget); checkBudget("run", run_budget);
  for (const [k, p] of Object.entries(pools)) if (!posInt(p.memory_bytes) || !p.machine) throw new Error(`pool ${k} needs memory_bytes and machine`);

  const open = new Map(), holding = new Map(), settled = new Set(), tasks = new Map(), breached = new Map();
  const run = { tokens: 0, wall: 0, steps: 0 };
  let halted = null, runBreach = null;
  const listeners = new Set();
  const usage = (t) => { if (!tasks.has(t)) tasks.set(t, { tokens: 0, wall: 0, steps: 0 }); return tasks.get(t); };

  function apply(e) {
    if (e.kind === "reserve") {
      open.set(e.reservation_id, e); holding.set(e.reservation_id, e);
      for (const u of [usage(e.task_id), run]) { u.tokens += e.tokens_reserved; u.wall += e.wall_reserved_ms; u.steps += e.steps; }
    } else if (e.kind === "settle") {
      const r = open.get(e.reservation_id);
      if (!r) return;
      open.delete(e.reservation_id); settled.add(e.reservation_id);
      for (const u of [usage(r.task_id), run]) { u.tokens += e.tokens_charged - r.tokens_reserved; u.wall += e.wall_ms - r.wall_reserved_ms; }
    } else if (e.kind === "memory_released") holding.delete(e.reservation_id);
    else if (e.kind === "breach") { if (e.limit.startsWith("run_")) runBreach = e.reason; else breached.set(e.task_id, e.reason); }
    else if (e.kind === "halt") halted = e.reason;
    else if (e.kind === "resume") halted = null;
  }
  ledger.events().forEach(apply);
  const write = (e) => { const r = ledger.append(e); if (!r.duplicate) apply(r.event); return r; };
  const no = (code, reason) => ({ ok: false, code, reason });

  function memoryUse(pool) {
    const shared = new Map(); let own = 0;
    for (const r of holding.values()) if (r.pool === pool) { own += r.own_bytes; const k = r.model_id ?? r.reservation_id; shared.set(k, Math.max(shared.get(k) ?? 0, r.shared_bytes)); }
    return { own, shared, total: own + [...shared.values()].reduce((a, b) => a + b, 0) };
  }
  function breach(task_id, limit, reason) {
    write({ event_id: `breach:${limit}:${task_id}`, kind: "breach", task_id, limit, reason });
    return no("budget_exceeded", reason);
  }

  return {
    owner,
    reserve({ task_id, attempt, pool = "inference", model_id, backend, context_tokens, tokens, wall_ms, steps = 1, shared_bytes = 0, own_bytes = 0 }) {
      if (!ledger.available()) return no("meter_unavailable", "ledger_unavailable");
      if (halted) return no("halted", halted);
      if (runBreach) return no("budget_exceeded", runBreach);
      if (breached.has(task_id)) return no("budget_exceeded", breached.get(task_id));
      const P = Object.hasOwn(pools, pool) ? pools[pool] : null;
      if (!P) return no("insufficient_memory", "unknown_pool");
      const reservation_id = `${task_id}:${attempt}`;
      if (open.has(reservation_id) || settled.has(reservation_id)) return no("duplicate_attempt", "already_reserved");
      const want = { tokens, wall: wall_ms, steps };
      for (const [scope, used, budget] of [["task", usage(task_id), task_budget], ["run", run, run_budget]]) {
        for (const [k, l] of [["tokens", "max_tokens"], ["wall", "max_wall_ms"], ["steps", "max_steps"]]) {
          if (used[k] + want[k] > budget[l]) return breach(task_id, `${scope}_${k}`, `${scope}_${k}_budget`);
        }
      }
      const m = memoryUse(pool), have = m.shared.get(model_id) ?? 0;
      if (m.total + own_bytes + Math.max(0, shared_bytes - have) > P.memory_bytes) return no("insufficient_memory", "pool_full");
      try {
        write({
          event_id: `reserve:${reservation_id}`, kind: "reserve", task_id, attempt, reservation_id, owner, pool,
          tokens_reserved: tokens, wall_reserved_ms: wall_ms, steps, shared_bytes, own_bytes, retry: attempt > 0,
          ...(model_id ? { model_id } : {}), ...(backend ? { backend } : {}), ...(context_tokens !== undefined ? { context_tokens } : {}),
        });
      } catch (e) { return e.code === "ledger_unavailable" ? no("meter_unavailable", e.code) : no("invalid_request", e.code); }
      return { ok: true, reservation_id };
    },
    /* Idempotent. The first settlement wins and later ones change nothing. */
    settle(reservation_id, { outcome, error_code = null, tokens_in = null, tokens_out = null, dispatched = true, wall_ms = 0, memory_held = false, ...m } = {}) {
      const r = open.get(reservation_id);
      if (!r) return { ok: settled.has(reservation_id), duplicate: settled.has(reservation_id) };
      const actual = tokens_in !== null && tokens_out !== null;
      const basis = !dispatched ? "none" : actual ? "actual" : "reserved";
      const charged = basis === "none" ? 0 : actual ? tokens_in + tokens_out : r.tokens_reserved;
      write({
        event_id: `settle:${reservation_id}`, kind: "settle", task_id: r.task_id, attempt: r.attempt, reservation_id, outcome, error_code,
        tokens_in, tokens_out, tokens_charged: charged, tokens_basis: basis, wall_ms,
        ...(r.model_id ? { model_id: r.model_id } : {}), ...(r.backend ? { backend: r.backend } : {}), ...m,
      });
      if (!memory_held) this.releaseMemory(reservation_id);
      const u = usage(r.task_id);
      if (u.tokens > task_budget.max_tokens || u.wall > task_budget.max_wall_ms) breach(r.task_id, "task_actual", "task_actual_over_budget");
      return { ok: true, duplicate: false, tokens_charged: charged };
    },
    releaseMemory(reservation_id) {
      if (!holding.has(reservation_id)) return false;
      write({ event_id: `memory:${reservation_id}`, kind: "memory_released", reservation_id });
      return true;
    },
    /* After a crash: close what a dead owner left open, at full charge. */
    recover(isAlive = (o) => o === owner) {
      const orphans = [...open.values()].filter((r) => !isAlive(r.owner));
      for (const r of orphans) this.settle(r.reservation_id, { outcome: "orphaned", error_code: "owner_gone", wall_ms: r.wall_reserved_ms });
      for (const r of [...holding.values()]) if (!open.has(r.reservation_id) && !isAlive(r.owner)) this.releaseMemory(r.reservation_id);
      return orphans.map((r) => r.reservation_id);
    },
    halt(reason = "operator") {
      /* Stopping must work even when the ledger cannot be written. */
      halted = reason;
      try { ledger.append({ event_id: `halt:${crypto.randomUUID()}`, kind: "halt", reason }); } catch { /* still halted in this process */ }
      for (const f of listeners) f(reason);
    },
    resume({ actor, reason }) { write({ event_id: `resume:${crypto.randomUUID()}`, kind: "resume", actor, reason }); },
    onHalt(f) { listeners.add(f); return () => listeners.delete(f); },
    /** attempt: the attempt that was reviewed. Without it the review is about the whole task, and one reviewer can give only one. */
    review({ task_id, attempt, actor, decision, review_minutes = null }) {
      const of = attempt === undefined ? {} : { attempt };
      return write({ event_id: `review:${task_id}:${attempt === undefined ? "" : `${attempt}:`}${actor}`, kind: "review", task_id, ...of, actor, decision, review_minutes });
    },
    snapshot: () => ({
      halted, run: { ...run }, run_breach: runBreach, open: open.size, breached: Object.fromEntries(breached),
      pools: Object.fromEntries(Object.entries(pools).map(([k, p]) => [k, { machine: p.machine, used_bytes: memoryUse(k).total, memory_bytes: p.memory_bytes }])),
    }),
  };
}
