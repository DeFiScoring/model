/* Latency percentiles and cost per independently accepted task (#11).
 *
 * Money is in integer micro-units of one currency. A missing input makes the
 * total unknown and is named; it is never counted as zero. */
export function percentile(values, p) {
  const v = values.filter((x) => typeof x === "number" && Number.isFinite(x)).sort((a, b) => a - b);
  return v.length ? v[Math.max(0, Math.ceil((p / 100) * v.length) - 1)] : null;   // nearest rank
}
const stat = (xs) => { const k = xs.filter((x) => x !== null && x !== undefined); return { n: k.length, missing: xs.length - k.length, p50: percentile(k, 50), p95: percentile(k, 95) }; };

/* A review counts only for work that ran to its end: the reviewed attempt was settled as completed. A review of the whole task
 * needs its latest settled attempt to be completed. An acceptance without such work is named in the report, not counted. */
const same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();
function ran(events, task, attempt) {
  const done = events.filter((e) => e.kind === "settle" && e.task_id === task);
  const last = attempt ?? Math.max(...done.map((e) => e.attempt));
  return done.some((e) => e.attempt === last && e.outcome === "completed");
}
/* A task is accepted when a reviewer other than its writers accepted it and no
 * reviewer rejected it. The reviews of the latest reviewed attempt decide, so a repaired task can still be accepted.
 * A review that names no attempt is about the whole task, and its rejection stays.
 * Without a list of its writers nobody can tell who is independent, so the task is not counted. */
const named = (w) => Array.isArray(w) && w.length > 0;
export function acceptedTasks(events, { writers = {} } = {}) {
  const by = new Map();
  for (const e of events) if (e.kind === "review") {
    by.set(e.task_id, [...(by.get(e.task_id) ?? []), e]);
  }
  return [...by].filter(([task, all]) => {
    const last = Math.max(...all.map((e) => e.attempt ?? -1)), now = all.filter((e) => e.attempt === undefined || e.attempt === last);
    return !now.some((e) => e.decision === "rejected") && now.some((e) => e.decision === "accepted" && named(writers[task]) && !writers[task].some((w) => same(w, e.actor)) && ran(events, task, e.attempt));
  }).map(([t]) => t).sort();
}

/* rates: { currency, amortization_micros_per_hour, energy_micros_per_kwh, services_micros, review_micros_per_hour } */
export function costReport(events, rates = {}, { writers = {} } = {}) {
  const attempts = events.filter((e) => e.kind === "settle");
  const reviews = events.filter((e) => e.kind === "review");
  const accepted = acceptedTasks(events, { writers });
  /* Work that was reserved and never settled may still run, or its process died. Nobody knows what it cost. */
  const closed = new Set(attempts.map((e) => e.reservation_id)), open = events.filter((e) => e.kind === "reserve" && !closed.has(e.reservation_id)).length;
  const missing = open ? ["unsettled_attempts"] : [];
  if (reviews.some((e) => e.decision === "accepted" && !named(writers[e.task_id]))) missing.push("writers");
  if (reviews.some((e) => e.decision === "accepted" && !ran(events, e.task_id, e.attempt))) missing.push("accepted_work");
  const unclear = missing.includes("writers") || missing.includes("accepted_work");
  const sum = (xs, f, name) => { let s = 0; for (const x of xs) { const v = f(x); if (v === null || v === undefined) { missing.push(name); return null; } s += v; } return s; };
  const rate = (k) => { if (!Number.isFinite(rates[k])) { missing.push(k); return null; } return rates[k]; };
  const times = (a, b) => (a === null || b === null ? null : Math.round(a * b));
  const parts = {
    amortization: times(sum(attempts, (e) => e.wall_ms / 3_600_000, "wall_ms"), rate("amortization_micros_per_hour")),
    energy: times(sum(attempts, (e) => (e.energy_wh === undefined || e.energy_wh === null ? null : e.energy_wh / 1000), "energy_wh"), rate("energy_micros_per_kwh")),
    services: rate("services_micros"),
    review: times(sum(reviews, (e) => (e.review_minutes === null ? null : e.review_minutes / 60), "review_minutes"), rate("review_micros_per_hour")),
  };
  const known = open === 0 && Object.values(parts).every((x) => x !== null);
  const total = known ? Object.values(parts).reduce((a, b) => a + b, 0) : null;
  return {
    currency: rates.currency ?? null, parts_micros: parts, total_micros: total, missing: [...new Set(missing)].sort(),
    attempts: attempts.length, unsettled_attempts: open, failed_attempts: attempts.filter((e) => e.outcome !== "completed").length,
    tasks: new Set(attempts.map((e) => e.task_id)).size, accepted: accepted.length,
    per_accepted_micros: total === null || unclear || accepted.length === 0 ? null : Math.round(total / accepted.length),
    per_accepted_status: total === null || unclear ? "unknown" : accepted.length === 0 ? "undefined" : "known",
    latency_ms: { wall: stat(attempts.map((e) => e.wall_ms)), queue: stat(attempts.map((e) => e.queue_ms)), ttft: stat(attempts.map((e) => e.ttft_ms)), decode: stat(attempts.map((e) => e.decode_ms)) },
    synthetic: attempts.some((e) => e.synthetic === true),
  };
}
