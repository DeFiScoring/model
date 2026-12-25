// Independent replay of a threshold alert over a whole timeline.
//
// Written over runs of observations instead of one tick at a time, so that it
// does not share a structure with the incremental product code it checks.
// Rules: a breach is strict, a clear includes the clear level; a dwell needs a
// number of consecutive usable ticks and a duration; missing data never
// changes the alert state; coverage is lost after a grace period.
import { compare, digest, utcMs } from "../kernel/canonical.mjs";
import { q, isExact } from "../kernel/rational.mjs";

const USABLE = ["observed", "observed_zero", "partial"];
const nat = (n) => Number.isSafeInteger(n) && n >= 0;

export function ruleProblems(r) {
  const p = [];
  if (!r?.id || !r.subject || !r.tenant) p.push("identity");
  if (!["below", "above"].includes(r?.direction)) p.push("direction");
  if (!isExact(r?.trigger) || !isExact(r?.clear)) p.push("levels");
  else if (r.direction === "below" ? q(r.clear).lt(r.trigger) : q(r.clear).gt(r.trigger)) p.push("clear_on_wrong_side");
  if (!nat(r?.grace_s)) p.push("grace");
  for (const k of ["breach", "clear"]) if (!nat(r?.dwell?.[k]?.ticks) || !nat(r.dwell[k].secs)) p.push(`dwell_${k}`);
  return p;
}

/**
 * observations: [{ at, value, status }] in arrival order. A repeated or older
 * time is ignored and counted. Returns events in time order with stable ids.
 */
export function timeline(rule, observations) {
  const bad = ruleProblems(rule);
  if (bad.length) throw new TypeError(`rule: ${bad.join(", ")}`);
  const ignored = { duplicate: 0, out_of_order: 0 }, ticks = [];
  for (const o of observations) {
    const at = utcMs(o?.at);
    if (at === null) throw new TypeError("observation time");
    const last = ticks.at(-1)?.at;
    if (last !== undefined && at <= last) { ignored[at === last ? "duplicate" : "out_of_order"]++; continue; }
    // A present value that is not an exact number is a gap, not a zero.
    ticks.push({ at, usable: USABLE.includes(o.status) && (o.value === null || isExact(o.value)), value: o.value });
  }
  const events = [], put = (type, at, detail = {}) => events.push({ id: `${rule.id}:${type}:${iso(at)}`, rule: rule.id, type, at: iso(at), ...detail });

  // Coverage: each run of unusable ticks, and the first tick in it past the grace period.
  for (let i = 0; i < ticks.length; i++) {
    if (ticks[i].usable) continue;
    let end = i; while (end + 1 < ticks.length && !ticks[end + 1].usable) end++;
    const lost = ticks.slice(i, end + 1).find((t) => t.at - ticks[i].at >= rule.grace_s * 1000);
    if (lost) { put("coverage_lost", lost.at, { since: iso(ticks[i].at) }); if (end + 1 < ticks.length) put("coverage_restored", ticks[end + 1].at, { since: iso(ticks[i].at) }); }
    i = end;
  }
  // State: look for the next run of usable ticks that all point to the other state and last long enough.
  const seen = ticks.filter((t) => t.usable), below = rule.direction === "below";
  const breach = (v) => v !== null && (below ? q(v).lt(rule.trigger) : q(v).gt(rule.trigger));
  const clear = (v) => v === null || (below ? q(v).gte(rule.clear) : q(v).lte(rule.clear));
  let open = false, start = 0;
  while (start < seen.length) {
    const toward = open ? clear : breach, need = open ? rule.dwell.clear : rule.dwell.breach;
    while (start < seen.length && !toward(seen[start].value)) start++;
    let k = start;
    while (k < seen.length && toward(seen[k].value) && !(k - start + 1 >= need.ticks && seen[k].at - seen[start].at >= need.secs * 1000)) k++;
    if (k >= seen.length) break;
    if (!toward(seen[k].value)) { start = k; continue; }
    put(open ? "cleared" : "breached", seen[k].at, { value: seen[k].value === null ? null : q(seen[k].value).toString(), dwell_since: iso(seen[start].at) });
    open = !open; start = k + 1;
  }
  const order = { coverage_lost: 0, coverage_restored: 0, breached: 1, cleared: 1 };
  events.sort((a, b) => compare(a.at, b.at) || order[a.type] - order[b.type]);
  const tail = ticks.at(-1), lastUsable = ticks.findLastIndex((t) => t.usable);
  const coverage = !tail || tail.usable ? "ok" : ticks.slice(lastUsable + 1).some((t) => t.at - ticks[lastUsable + 1].at >= rule.grace_s * 1000) ? "lost" : "gap";
  return { events, state: open ? "breached" : events.some((e) => e.type === "cleared") ? "cleared" : "armed", coverage, ignored, evaluated: seen.length, gaps: ticks.length - seen.length };
}
const iso = (ms) => new Date(ms).toISOString().replace(".000Z", "Z");

/**
 * readings: [{ at, known_at, revision, value, status }]. The timeline as it
 * was known at `known_by`: the newest revision of each time that had arrived.
 */
export function knownTimeline(rule, readings, known_by) {
  const cut = utcMs(known_by), best = new Map();
  if (cut === null) throw new TypeError("known_by");
  for (const r of readings) {
    const t = utcMs(r.at), k = utcMs(r.known_at);
    if (t === null || k === null || k < t || !nat(r.revision)) throw new TypeError("reading");
    if (k > cut) continue;
    const old = best.get(r.at);
    if (old && old.revision === r.revision && digest([old.value, old.status]) !== digest([r.value, r.status])) throw new TypeError("two values for one revision");
    if (!old || r.revision > old.revision) best.set(r.at, r);
  }
  return timeline(rule, [...best.values()].sort((a, b) => compare(a.at, b.at)));
}

/**
 * The ledger of one rule: at every time that information arrived, which events
 * became known and which earlier ones the new information removed. Entries are
 * never deleted; a wrong alert gets a `retracted` entry that names it.
 */
export function ledger(rule, readings) {
  const entries = [], standing = new Map(); let covered = null; // newest reading time seen before this arrival
  for (const known_at of [...new Set(readings.map((r) => r.known_at))].sort(compare)) {
    const now = new Map(knownTimeline(rule, readings, known_at).events.map((e) => [e.id, e]));
    const corrected = readings.some((r) => r.known_at === known_at && r.revision > 0);
    for (const [id, e] of standing) if (!now.has(id)) { entries.push({ entry: "retracted", known_at, event: id, type: e.type, at: e.at, of: digest(e), cause: corrected ? "revised_reading" : "late_reading" }); standing.delete(id); }
    for (const [id, e] of now) if (!standing.has(id) || digest(standing.get(id)) !== digest(e)) { entries.push({ entry: standing.has(id) ? "amended" : "recorded", known_at, event: id, type: e.type, at: e.at, detail: e, late: covered !== null && utcMs(e.at) <= covered }); standing.set(id, e); }
    covered = Math.max(covered ?? -Infinity, ...readings.filter((r) => r.known_at === known_at).map((r) => utcMs(r.at)));
  }
  return entries.map((e, i) => ({ seq: i, ...e }));
}

/** Breach-to-clear spans of one timeline. */
function spans(events) {
  const out = [];
  for (const e of events) if (e.type === "breached") out.push({ breach: e.id, from: utcMs(e.at), clear: null, to: Infinity }); else if (e.type === "cleared") Object.assign(out.at(-1), { clear: e.id, to: utcMs(e.at) });
  return out;
}
/**
 * Logical incidents over the whole life of the readings. At each arrival the
 * spans are rebuilt from the timeline known then, and matched to the incidents
 * known before: first by the same breach, then by overlap, so that a revised
 * start time keeps its incident. An incident without a span is retracted.
 */
export function incidents(rule, readings) {
  const out = [], L = ledger(rule, readings);
  for (const known_at of [...new Set(readings.map((r) => r.known_at))].sort(compare)) {
    const now = spans(knownTimeline(rule, readings, known_at).events), before = out.map((i) => i.span), taken = new Map();
    for (const same of [(i, s) => (i.span ?? i.last).breach === s.breach, (i, s) => i.span && s.from < i.span.to && i.span.from < s.to]) for (const s of now) if (!taken.has(s)) { const i = out.find((x) => ![...taken.values()].includes(x) && same(x, s)); if (i) taken.set(s, i); }
    for (const s of now) if (!taken.has(s)) { const base = `incident:${s.breach}`, again = out.filter((x) => x.id === base || x.id.startsWith(`${base}#`)).length, i = { id: again ? `${base}#${again + 1}` : base, entries: [], span: null, last: s }; out.push(i); taken.set(s, i); }
    for (const i of out) { const s = [...taken].find(([, x]) => x === i)?.[0] ?? null; if (s) i.last = s; i.span = s; }
    for (const e of L.filter((x) => x.known_at === known_at)) {
      const at = utcMs(e.at), about = (s) => s && (s.breach === e.event || s.clear === e.event || (e.type.startsWith("coverage") && at >= s.from && at <= s.to));
      const i = out.find((x) => about(x.span)) ?? out.find((_, n) => about(before[n])); if (i) i.entries.push(e);
    }
  }
  // A span split by a late reading can end with a clear that was first recorded for its neighbour.
  for (const i of out) if (i.span) for (const ev of [i.span.breach, i.span.clear]) { const e = ev && L.findLast((x) => x.event === ev && x.entry !== "retracted"); if (e && !i.entries.includes(e)) { i.entries.push(e); i.entries.sort((a, b) => a.seq - b.seq); } }
  return out.map(({ id, entries, span, last }) => ({ id, status: !span ? "retracted" : span.clear ? "cleared" : "open", opened_at: iso((span ?? last).from), opened_by: (span ?? last).breach, cleared_by: span?.clear ?? null, entries }));
}
