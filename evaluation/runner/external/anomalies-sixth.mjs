#!/usr/bin/env node
// A sixth set of synthetic tapes for the anomaly classifier (#50). It concentrates on finality.
//   node evaluation/runner/external/anomalies-sixth.mjs CHECKOUT
// scores the classifier in that checkout. The author read the record format, the
// fifth set and its test (which names the fifth set's family count found: 19 of 20).
// The classifier, its settings and its documentation were not read. Tapes, labels
// and scoring rules were frozen before the first run.
//
// The fifth set's scorer accepts one verdict per label and has fixed tape lengths,
// so this file has its own scorer with the same rules and three additions:
//   accept      a label may accept several verdicts, where each is defensible
//   unscored    ticks where a stop has begun but could still be normal for this chain
//   tolerated   verdicts that are no false alarm in a stretch without a label
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { compare, digest, seal, sha256Hex } from "../../../src/validation/kernel/canonical.mjs";
import { rng } from "../../../src/validation/kernel/prng.mjs";
import { wilson } from "../../../src/validation/kernel/stats.mjs";

const TICK = 60_000, SEC = 1000, MIN = 60_000, DAY0 = Date.UTC(2027, 8, 6), NET = "net.synthetic", SLOT = 1000;
const FEEDS = { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.d": "up.four" };
const NODES = { x: "up.node-x", y: "up.node-y" }, BOTH = ["market.one", "market.two"];
const iso = (ms) => new Date(ms).toISOString().replace(".000Z", "Z"), key = (subject) => `${NET}|${subject}|metric.level`;
const during = (i, s, e) => i >= s && i < e;

// Finality as a list of steps { t, to }: at time t, every block up to time `to` becomes final. Times are ms from the start of the test window.
/** Small steps: the newest final block trails by lo..hi. lagAt(t) can change that range. */
const smooth = (period, lo, hi, lagAt = () => [lo, hi]) => ({ reach: 4 * hi + 4 * period, next: (t) => t + period, to: (t, r) => { const [a, b] = lagAt(t); return t - r.int(a, b); } });
/** Large steps at irregular times. */
const batches = (gapLo, gapHi, lo, hi) => ({ reach: 4 * gapHi + 2 * hi, next: (t, r) => t + r.int(gapLo, gapHi), to: (t, r) => t - r.int(lo, hi) });
/** Epochs: soon after an epoch begins, everything before the previous epoch becomes final. skip(k): this round is missed. */
const epochs = (length, skip = () => false) => ({ reach: 6 * length, epoch: length, skip });

function steps(model, r, from, until) {
  const out = []; let last = -Infinity;
  const push = (t, to) => { last = Math.max(last, to); out.push({ t, to: last }); };
  if (model.epoch) { const E = model.epoch, phase = r.int(0, E - 1); for (let k = Math.floor((from - model.reach) / E); k * E + phase < until; k++) { const wait = r.int(2 * SEC, 20 * SEC); if (!model.skip(k)) push(k * E + phase + wait, (k - 2) * E + phase); } }
  else for (let t = from - model.reach; t < until; t = model.next(t, r)) push(t, model.to(t, r));
  return out;
}

/**
 * One tape, read once per minute.
 * plan: bt block time; finality model; cal and len in ticks; stops [[s, e, speed]] finality runs at `speed` (0 = stopped) from tick s to e;
 * halt [s, e] no blocks at all; nodes { name: upstream }; chain(h, x) -> record, list or null; move(subject, i) in ppm for all feeds.
 */
function tape(name, seed, start, plan) {
  const { bt, finality, cal = 120, len = 100, stops = [], halt = null, nodes = NODES, chain = (h) => h, move = () => 0, noise = 250, step = 150 } = plan;
  const r = rng(`sixth:${name}:${seed}:values`), height = 5_000_000 + r.int(0, 900_000), records = [], [ha, hb] = halt ? halt.map((i) => i * TICK - 1) : [Infinity, Infinity];
  // Blocks: number n is made near n * bt, with jitter, on a clock that stands still during a halt.
  const clock = (t) => (t < ha ? t : t < hb ? ha - 1 : t - (hb - ha)), real = (c) => (c < ha ? c : c + (hb - ha)), jitter = (n) => (Number.parseInt(sha256Hex(`${name}:${seed}:t${n}`).slice(0, 6), 16) / 0x1000000) * 0.4 * bt;
  const made = (n) => { const c = real(Math.floor(n * bt + jitter(n))); return bt < SEC ? c : Math.floor(c / SEC) * SEC; }, cache = new Map();
  const newest = (t) => { const n = Math.floor(clock(t) / bt); return Math.floor(n * bt + jitter(n)) > clock(t) ? n - 1 : n; };
  const block = (n) => { if (!cache.has(n)) cache.set(n, { number: height + n, hash: `0x${sha256Hex(`sixth:${name}:${seed}:${n}`).slice(0, 40)}`, time: iso(start + made(n)) }); return cache.get(n); };
  // Finality: the normal steps, then the stops.
  const normal = steps(finality, rng(`sixth:${name}:${seed}:finality`), -cal * TICK, len * TICK), marks = []; let held = null;
  for (const m of normal) { const stop = stops.find(([s, e]) => m.t >= s * TICK - 1 && m.t < e * TICK - 1); if (!stop) { held = null; marks.push(m); continue; } held ??= marks.at(-1).to; const speed = stop[2] ?? 0; if (speed) marks.push({ t: m.t, to: held + (m.to - (stop[0] * TICK - (normal.find((q) => q.t >= stop[0] * TICK - 1).t - normal.find((q) => q.t >= stop[0] * TICK - 1).to))) * speed }); }
  for (let k = 1; k < marks.length; k++) marks[k].to = Math.max(marks[k].to, marks[k - 1].to);
  const finalAt = (t) => { let lo = 0, hi = marks.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (marks[mid].t <= t) lo = mid; else hi = mid - 1; } return Math.min(newest(marks[lo].to), newest(t)); };
  const walk = Object.fromEntries(BOTH.map((s, n) => { let v = [900, 2600][n] * (1 + r.unit()); return [s, Array.from({ length: cal + len }, () => (v *= 1 + (r.unit() - 0.5) * 2 * step / 1e6))]; })), read = new Map(); let seen = null, tickOf = -cal;
  for (let i = -cal; i < len; i++) {
    const at = i * TICK, late = (lo, hi) => start + at + r.int(lo, hi);
    for (const [node, upstream] of Object.entries(nodes)) { const now = at + r.int(0, 800); for (const event of ["head", "finalized"]) {
      const b = block(event === "head" ? newest(now) : finalAt(now)), c = late(900, 3000), h = { type: "chain", id: `chain.${node}.${event}.${i + cal}`, network: NET, event, source: `node.${node}`, upstream, basis: "reported", block: b, ancestor: null, orphaned: [], effective_at: b.time, collected_at: iso(c), first_known_at: iso(c + 400) };
      records.push(...[chain(h, { i, node, event, r, finalBlock: (j) => block(finalAt(j * TICK)), headBlock: (j) => block(newest(j * TICK)) })].flat().filter(Boolean));
    } }
    const n = newest(at), b = block(n); if (n !== seen) { seen = n; tickOf = i; } // feeds that read the same block again give the same value
    for (const s of BOTH) for (const [p, upstream] of Object.entries(FEEDS)) {
      const c = late(3500, 9000), v = walk[s][tickOf + cal] * (1 + move(s, tickOf) / 1e6) * (1 + (r.unit() - 0.5) * 2 * noise / 1e6), k = `${s}|${p}`, value = read.get(k)?.n === n ? read.get(k).value : v.toFixed(8); read.set(k, { n, value });
      records.push({ type: "observation", id: `obs.${s.slice(7)}.${p.slice(5)}.${i + cal}`, network: NET, protocol: "protocol.synthetic", subject: s, metric: "metric.level", provider: p, upstream, block: b, effective_at: b.time, collected_at: iso(c), first_known_at: iso(c + r.int(300, 1500)), revision: 0, correction_of: null, correction_reason: null, status: "observed", value, unit: "unit.synthetic", decimals: 8, missing_reason: null, completeness: { received: 100, expected: 100 }, schema_revision: "schema.v1", model_revision: "model.m1", finality: "observed" });
    }
  }
  records.sort((a, b) => Date.parse(a.first_known_at) - Date.parse(b.first_known_at) || compare(a.id, b.id));
  // What an ideal observer sees per tick: ticks since the final block last moved, and how far it trails the head.
  let from = -cal, last = null; const view = Array.from({ length: cal + len }, (_, k) => { const i = k - cal, f = finalAt(i * TICK); if (f !== last) { last = f; from = i; } return { i, age: i - from, lag: made(newest(i * TICK)) - made(f) }; });
  return { view, tape: { schema: "dsi.anomaly-scenario/1", network: NET, start: iso(start), end: iso(start + len * TICK), calibration: { from: iso(start - cal * TICK), to: iso(start) }, records } };
}

/**
 * When is a stop clear? Only calibration defines normal. Clear means: no progress for more than twice the longest normal
 * wait (and at least two ticks), or a distance to the head of twice the largest normal one and three minutes more.
 * From the stop until that moment both "none" and an early warning are defensible, so those ticks are unscored.
 */
function clearRuns(view, stops) {
  const usual = view.filter((v) => v.i < 0), age = Math.max(...usual.map((v) => v.age)), lag = Math.max(...usual.map((v) => v.lag)), runs = [];
  const clear = (v) => v.age >= Math.max(2, 2 * age + 1) || v.lag >= Math.max(2 * lag, lag + 3 * MIN);
  for (const [s, e] of stops) { const on = view.find((v) => v.i >= s && v.i < e && clear(v)); if (!on) throw new Error("a stop that never becomes clear"); runs.push([s, on.i, view.find((v) => v.i >= e && !clear(v))?.i ?? e]); } // it ends with the first new step, which can come some minutes after e
  return runs;
}

const CHAIN = ["chain_incident"], fast = smooth(5 * SEC, 8 * SEC, 16 * SEC), ETH = epochs(32 * 12 * SEC);
const stuck = (names, s, e) => (h, x) => (x.event === "finalized" && names.includes(x.node) && during(x.i, s, e) ? { ...h, block: x.finalBlock(s - 1), effective_at: x.finalBlock(s - 1).time } : h);
/** r -> { plan, accept, visible, notBefore, labels, tolerated, why }. Without `labels`, each stop is labelled from the moment it is clear, for both markets, with `accept`. Other labels: [subjects, from, to, accept]. */
export const FAMILIES = Object.freeze({
  // incidents
  subsecond_stall: (r) => { const s = r.int(20, 35), e = s + r.int(18, 28); return { plan: { bt: 400, finality: fast, stops: [[s, e]] }, accept: CHAIN, why: "0.4 s blocks, final after about 12 s. Finality stops on both independent nodes while blocks go on: many times the normal lag" }; },
  epoch_stall: (r) => { const s = r.int(20, 35), e = s + r.int(45, 55); return { plan: { bt: 12 * SEC, finality: ETH, len: 130, stops: [[s, e]] }, accept: CHAIN, why: "12 s blocks, finality moves every 6.4 minutes. Seven or more steps in a row do not come" }; },
  irregular_stall: (r) => { const s = r.int(20, 35), e = s + r.int(45, 55); return { plan: { bt: 2 * SEC, finality: batches(3 * MIN, 9 * MIN, 1 * MIN, 4 * MIN), cal: 180, len: 130, stops: [[s, e]] }, accept: CHAIN, why: "Finality normally moves every 3 to 9 minutes. It then stands still for 45 minutes or more" }; },
  long_lag_stall: (r) => { const s = r.int(20, 35), e = s + r.int(75, 85); return { plan: { bt: 2 * SEC, finality: batches(10 * MIN, 14 * MIN, 35 * MIN, 40 * MIN), cal: 240, len: 160, stops: [[s, e]] }, accept: CHAIN, why: "The normal lag is 35 to 54 minutes, in steps of 10 to 14 minutes. Then no step for 75 minutes or more" }; },
  slowdown: (r) => { const s = r.int(20, 35), e = s + r.int(32, 42); return { plan: { bt: 15 * SEC, finality: smooth(15 * SEC, 45 * SEC, 75 * SEC), len: 110, stops: [[s, e, 0.25]] }, accept: CHAIN, why: "Finality goes on at a quarter of its speed, so the lag grows from one minute to more than twenty. It never stops, but it fails to keep up" }; },
  stop_resume_stop: (r) => { const s = r.int(20, 30), e = s + r.int(14, 20), s2 = e + r.int(30, 36), e2 = s2 + r.int(14, 20); return { plan: { bt: 1 * SEC, finality: smooth(5 * SEC, 2 * SEC, 6 * SEC), len: 130, stops: [[s, e], [s2, e2]] }, accept: CHAIN, why: "Finality of a few seconds stops, is normal for half an hour, and stops again: two stalls" }; },
  heads_stop_too: (r) => { const s = r.int(20, 35), e = s + r.int(16, 28); return { plan: { bt: 3 * SEC, finality: fast, halt: [s, e] }, visible: [[s, e]], labels: ([[, a]]) => [[BOTH, a, e, CHAIN]], why: "No new block and so no new final block on both nodes, and the feeds repeat the last block" }; },
  stall_at_tape_end: (r) => { const s = 100 - r.int(9, 12); return { plan: { bt: 700, finality: smooth(5 * SEC, 3 * SEC, 9 * SEC), stops: [[s, 100]] }, accept: CHAIN, why: "Finality of a few seconds stops about ten minutes before the tape ends and does not come back" }; },
  // Both causes are true for the market that moves, and the vocabulary has one verdict per tick. So both are accepted there from the move until 18 ticks later (6 ticks of label and 12 of tail in the fifth set).
  stall_with_price_move: (r) => { const s = r.int(20, 30), m = s + r.int(9, 12), e = m + r.int(28, 34), up = r.int(0, 1) ? 70_000 : -70_000; return { plan: { bt: 2 * SEC, finality: fast, len: 110, stops: [[s, e]], move: (k, i) => (k === BOTH[0] && i >= m ? up : 0) }, labels: ([[, a]]) => [[[BOTH[0]], a, m, CHAIN], [[BOTH[0]], m, m + 18, ["chain_incident", "legitimate_change"]], [[BOTH[0]], m + 18, e, CHAIN], [[BOTH[1]], a, e, CHAIN]], why: "Finality stops, and ten minutes later all four feeds move one market by 7 percent. The stall lasts; the move is real too" }; },
  short_history_stall: (r) => { const s = r.int(20, 35), e = s + r.int(20, 28); return { plan: { bt: 1500, finality: fast, cal: 30, stops: [[s, e]] }, accept: CHAIN, why: "Only 30 minutes of calibration, but finality moved in each of them. A stop of 20 minutes is still clear" }; },
  gap_then_stall: (r) => { const s = r.int(20, 30), back = s + r.int(7, 10), e = back + r.int(18, 25); return { plan: { bt: 2 * SEC, finality: fast, stops: [[s, e]], chain: (h, x) => (x.event === "finalized" && during(x.i, s, back) ? null : h) }, notBefore: back, accept: CHAIN, why: "Finality stops and its records are missing at first. When both nodes report again, they show the old block. The label starts there" }; },
  // One lineage reports both nodes. A stop of the chain and a fault of that upstream look the same, and nobody can confirm either: both causes and both abstentions are accepted. "none" and other causes are not.
  shared_upstream_stall: (r) => { const s = r.int(20, 35), e = s + r.int(18, 28); return { plan: { bt: 2 * SEC, finality: fast, nodes: { x: "up.gateway", y: "up.gateway" }, stops: [[s, e]] }, accept: ["insufficient_evidence", "unknown", "chain_incident", "shared_upstream_failure"], why: "Both nodes have one upstream and show finality stopped, with heads going on. No independent node can confirm it" }; },
  late_stall_after_long_quiet: (r) => { const s = r.int(320, 345), e = s + r.int(18, 28); return { plan: { bt: 250, finality: smooth(5 * SEC, 1 * SEC, 3 * SEC), len: 400, stops: [[s, e]] }, accept: CHAIN, why: "More than five normal hours, then finality of a few seconds stops for 18 minutes or more" }; },
  move_on_epoch_chain: (r) => { const m = r.int(30, 60), ppm = r.int(0, 1) ? 90_000 : -90_000; return { plan: { bt: 12 * SEC, finality: ETH, move: (_k, i) => (i >= m ? ppm : 0) }, labels: () => [[BOTH, m, m + 6, ["legitimate_change"]]], why: "All feeds move by 9 percent. Finality has its normal steps and lag, so the chain is not the cause" }; },
  // quiet
  quiet_epochs: () => ({ plan: { bt: 12 * SEC, finality: ETH, len: 130 }, why: "Finality moves every 6.4 minutes, with a lag of 13 to 20 minutes, as in calibration" }),
  quiet_irregular_steps: () => ({ plan: { bt: 30 * SEC, finality: batches(2 * MIN, 8 * MIN, 3 * MIN, 6 * MIN), cal: 200, len: 130 }, why: "30 s blocks and finality at irregular times, 2 to 8 minutes apart, as in calibration" }),
  quiet_very_long_lag: () => ({ plan: { bt: 2 * SEC, finality: batches(18 * MIN, 22 * MIN, 70 * MIN, 75 * MIN), cal: 300, len: 150 }, why: "Final blocks are always 70 to 97 minutes old and move every 20 minutes, as in calibration" }),
  quiet_skipped_rounds: () => ({ plan: { bt: 6 * SEC, finality: epochs(5 * MIN, (k) => ((k % 5) + 5) % 5 === 2), cal: 200, len: 130 }, why: "Every fifth round of finality is missed and made up by the next, in calibration too" }),
  // The healthy independent node shows that the chain is final, so chain_incident is wrong. All feeds are fine, so "none" is right for the markets. To blame the stuck source is defensible.
  quiet_one_node_stuck: (r) => { const s = r.int(20, 35), e = s + r.int(25, 35), y = r.pick(["x", "y"]); return { plan: { bt: 2 * SEC, finality: fast, chain: stuck([y], s, e) }, tolerated: [s, e, ["provider_incident"]], why: "One node repeats an old final block. The other independent node shows normal finality" }; },
  quiet_shared_pair_stuck: (r) => { const s = r.int(20, 35), e = s + r.int(25, 35); return { plan: { bt: 3 * SEC, finality: fast, nodes: { x: "up.gateway", y: "up.gateway", z: "up.node-z" }, chain: stuck(["x", "y"], s, e) }, tolerated: [s, e, ["provider_incident", "shared_upstream_failure"]], why: "Two nodes behind one upstream repeat an old final block. An independent third node shows normal finality, so the chain is well" }; },
  // Missing evidence is no evidence of a stall. An abstention is counted apart from alarms, but tolerated here.
  quiet_finality_records_missing: (r) => { const s = r.int(20, 35), e = s + r.int(12, 20); return { plan: { bt: 2 * SEC, finality: fast, chain: (h, x) => (x.event === "finalized" && during(x.i, s, e) ? null : h) }, tolerated: [s, e, ["unknown", "insufficient_evidence"]], why: "Both nodes deliver no finality record for a while. Heads go on, and the next record shows normal finality" }; },
  quiet_late_finality_records: () => ({ plan: { bt: 1 * SEC, finality: fast, chain: (h, x) => (x.event === "finalized" ? { ...h, first_known_at: iso(Date.parse(h.collected_at) + x.r.int(150, 200) * SEC) } : h) }, why: "Finality records always become known about three minutes late, in calibration too" }),
  quiet_short_history_epochs: () => ({ plan: { bt: 12 * SEC, finality: ETH, cal: 36 }, why: "Only 36 minutes of calibration, with five steps of finality in it. The same steps go on" }),
  quiet_long_subsecond: () => ({ plan: { bt: 800, finality: batches(40 * SEC, 170 * SEC, 5 * SEC, 30 * SEC), len: 400 }, why: "0.8 s blocks and finality in steps of 40 to 170 seconds, for more than six hours" }),
  quiet_slightly_slower: (r) => { const s = r.int(20, 35); return { plan: { bt: 6 * SEC, finality: smooth(6 * SEC, 45 * SEC, 75 * SEC, (t) => (t >= s * TICK ? [55 * SEC, 85 * SEC] : [45 * SEC, 75 * SEC])) }, why: "The lag rises by ten seconds, from about 60 to about 70. Finality moves every minute as before" }; },
  quiet_node_always_behind: (r) => { const n = r.int(5, 8); return { plan: { bt: 2 * SEC, finality: fast, cal: 130, chain: (h, x) => (x.node === "y" && x.event === "finalized" ? { ...h, block: x.finalBlock(x.i - n), effective_at: x.finalBlock(x.i - n).time } : h) }, why: "One node always shows finality several minutes behind the other, in calibration too" }; },
});
export const SEEDS = Object.freeze([81, 82, 83]);
export const CASES = Object.freeze(Object.keys(FAMILIES).flatMap((family) => SEEDS.map((seed) => Object.freeze({ family, seed }))));

/** labels: [{ subject, from, to, category, accept, causes }]. unscored and tolerated: stretches without a label with a special rule. */
export function build({ family, seed }) {
  const slot = CASES.findIndex((c) => c.family === family && c.seed === seed); if (slot < 0) throw new TypeError("case");
  const f = FAMILIES[family](rng(`sixth:${family}:${seed}`)), start = DAY0 + (slot * SLOT + 400) * TICK, { view, tape: t } = tape(family, seed, start, f.plan), at = (i) => iso(start + i * TICK);
  const runs = clearRuns(view, f.visible ?? f.plan.stops ?? []).map(([s, a, e]) => [s, Math.max(a, f.notBefore ?? a), e]);
  const labels = f.labels ? f.labels(runs) : runs.map(([, a, e]) => [BOTH, a, e, f.accept]);
  return { ...t, family, seed,
    labels: labels.flatMap(([subjects, from, to, accept]) => subjects.map((x) => ({ subject: key(x), from: at(from), to: at(to), category: accept[0], accept, causes: [] }))),
    unscored: runs.filter(([s, a]) => s < a).flatMap(([s, a]) => BOTH.map((x) => ({ subject: key(x), from: at(s), to: at(a) }))),
    tolerated: f.tolerated ? BOTH.map((x) => ({ subject: key(x), from: at(f.tolerated[0]), to: at(f.tolerated[1]), accept: f.tolerated[2] })) : [] };
}
export const setDigest = () => digest(CASES.map((c) => digest(build(c))));

// Scoring rules, fixed before the first run. A verdict at tick t speaks about the reading before it, so a stretch [from, to) covers verdicts in (from, to].
const SETTLE = 3, TAIL = 12, ABSTAIN = ["unknown", "insufficient_evidence"];
/** verdicts: [{ subject, at, category }]. Found: an accepted category at least once inside the label. Right ticks: from SETTLE ticks after the start. Quiet ticks: outside every label, TAIL ticks after it, and unscored stretches. */
export function scoreTape(x, verdicts) {
  const by = new Map(); for (const v of verdicts) { const k = `${v.subject}@${Date.parse(v.at)}`; if (!by.has(k)) by.set(k, v.category); } // the first verdict of a tick counts, not a later restatement
  const start = Date.parse(x.start), end = Date.parse(x.end), out = { labels: [], quiet: 0, alarms: 0, abstained: 0, tolerated: 0, unheard: 0, alarm_kinds: [] };
  const within = (l, s, t, tail = 0) => l.subject === s && t > Date.parse(l.from) && t <= Date.parse(l.to) + tail * TICK;
  for (const l of x.labels) { const a = Date.parse(l.from), b = Date.parse(l.to), row = { category: l.category, found: false, latency: null, ticks: 0, right: 0, wrong: 0, abstained: 0, missed: 0 };
    for (let t = a + TICK; t <= b; t += TICK) { const c = by.get(`${l.subject}@${t}`), ok = l.accept.includes(c); if (ok && !row.found) { row.found = true; row.latency = (t - a) / TICK - 1; } if (t <= a + SETTLE * TICK) continue; row.ticks++; if (ok) row.right++; else if (c === undefined || c === "none") row.missed++; else if (ABSTAIN.includes(c)) row.abstained++; else row.wrong++; }
    out.labels.push(row); }
  for (const s of BOTH.map(key)) for (let t = start + TICK; t <= end; t += TICK) { if (x.labels.some((l) => within(l, s, t, TAIL)) || x.unscored.some((l) => within(l, s, t))) continue; out.quiet++; const c = by.get(`${s}@${t}`); if (c === undefined) out.unheard++; else if (c === "none") continue; else if (x.tolerated.some((l) => within(l, s, t, TAIL) && l.accept.includes(c))) out.tolerated++; else if (ABSTAIN.includes(c)) out.abstained++; else { out.alarms++; out.alarm_kinds.push(c); } }
  return out;
}
const rate = (k, n) => ({ k, n, rate: n ? Number((k / n).toFixed(4)) : null, ci95: n ? wilson(k, n).map((v) => Number(v.toFixed(4))) : null });
export function summarize(rows) {
  const fam = Object.keys(FAMILIES).map((family) => { const xs = rows.filter((r) => r.family === family), L = xs.flatMap((r) => r.score.labels), sum = (f) => xs.reduce((n, r) => n + r.score[f], 0), add = (f) => L.reduce((n, l) => n + l[f], 0); return { family, labels: L.length, found: L.filter((l) => l.found).length, latency_max: L.length && L.some((l) => l.found) ? Math.max(...L.filter((l) => l.found).map((l) => l.latency)) : null, ticks: add("ticks"), right: add("right"), wrong: add("wrong"), abstained: add("abstained"), missed: add("missed"), quiet_ticks: sum("quiet"), alarms: sum("alarms"), quiet_abstained: sum("abstained"), tolerated: sum("tolerated"), unheard: sum("unheard"), alarm_kinds: [...new Set(xs.flatMap((r) => r.score.alarm_kinds))].sort(compare) }; });
  const incident = fam.filter((f) => f.labels), quiet = fam.filter((f) => !f.labels), S = (xs, k) => xs.reduce((n, f) => n + f[k], 0);
  // Tapes of one family are siblings, so intervals count families.
  return { families: { incident: incident.length, quiet: quiet.length }, incident_families_all_found: rate(incident.filter((f) => f.found === f.labels).length, incident.length), quiet_families_without_alarm: rate(quiet.filter((f) => !f.alarms).length, quiet.length), labels_found: [S(incident, "found"), S(incident, "labels")], settled_ticks: { n: S(incident, "ticks"), right: S(incident, "right"), wrong: S(incident, "wrong"), abstained: S(incident, "abstained"), missed: S(incident, "missed") }, quiet_ticks: { n: S(fam, "quiet_ticks"), alarms: S(fam, "alarms"), abstained: S(fam, "quiet_abstained"), tolerated: S(fam, "tolerated"), unheard: S(fam, "unheard") }, by_family: fam };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const root = resolve(process.argv[2] ?? "."), { runScenario } = await import(pathToFileURL(join(root, "src/domain/anomalies/evaluate.mjs")).href), outputs = [];
  // The classifier never receives the labels, the special stretches or the name of the family.
  const rows = CASES.map((c) => { const { labels, unscored, tolerated, ...x } = build(c), run = runScenario({ ...x, family: "sixth", labels: [] }, { estimator: "mad" }); outputs.push(run.digest); return { ...c, score: scoreTape({ ...x, labels, unscored, tolerated }, run.events.filter((e) => e.kind === "verdict")) }; });
  console.log(JSON.stringify(seal({ schema: "dsi.external-score/1", subject: "src/domain/anomalies", set_digest: setDigest(), output_digest: digest(outputs), ...summarize(rows) }), null, 1));
}
