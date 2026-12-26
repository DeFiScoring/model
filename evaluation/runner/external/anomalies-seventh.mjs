#!/usr/bin/env node
// A seventh set of synthetic tapes for the anomaly classifier (#50). Two topics:
//   A  a stall of the final block that one independent lineage reports, against one that two report
//   B  stretches without any finality report, against a real stall before, during or after such a gap
//   node evaluation/runner/external/anomalies-seventh.mjs CHECKOUT
// scores the classifier in that checkout.
//
// The author read: the sixth set, the test file of the external sets, the "Sixth set" part of the
// runner's README (it quotes first scores and says which two sixth-set families caused trouble, and
// that the definition of a stall starts after more than two missing steps), the repository's working
// rules, and the canonical and prng modules. The author did not read the classifier, its settings,
// its definitions, its tests, any pull request or any commit message. Tapes, labels and scoring
// rules were frozen before the first run.
//
// What an honest observer can say, used for every label:
//   two lineages show the same old final block     chain_incident
//   only one lineage shows it, nobody else speaks  an abstention: chain fault and source fault look the same
//   any trusted lineage shows normal progress      the chain is well
//   no report at all                               no evidence of a stall: "none", or an abstention
//   no report, or one lineage left, after two      the stall stays the last thing known: chain_incident
//   lineages had confirmed a stall                 or an abstention, but not "none"
//
// The tape builder is a copy of the sixth set's, which does not export it, with one addition
// (`shown`). scoreTape is the sixth set's own. summarize is a copy with one more count: quiet families
// with neither an alarm nor an abstention that is not tolerated, so that a classifier that always
// abstains does not look good there.
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { compare, digest, seal, sha256Hex } from "../../../src/validation/kernel/canonical.mjs";
import { rng } from "../../../src/validation/kernel/prng.mjs";
import { wilson } from "../../../src/validation/kernel/stats.mjs";
import { scoreTape } from "./anomalies-sixth.mjs";
export { scoreTape };

const TICK = 60_000, SEC = 1000, MIN = 60_000, DAY0 = Date.UTC(2028, 0, 10), NET = "net.synthetic", SLOT = 1000;
const FEEDS = { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.d": "up.four" };
const NODES = { x: "up.node-x", y: "up.node-y" }, SHARED = { x: "up.gateway", y: "up.gateway" }, BOTH = ["market.one", "market.two"];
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
 * halt [s, e] no blocks at all; nodes { name: upstream }; chain(h, x) -> record, list or null; move(subject, i) in ppm for all feeds;
 * shown(i) the tick whose final block the reporting nodes show at tick i, where that is not i (used for the start of a label only).
 */
function tape(name, seed, start, plan) {
  const { bt, finality, cal = 120, len = 100, stops = [], halt = null, nodes = NODES, chain = (h) => h, shown = (i) => i, move = () => 0, noise = 250, step = 150 } = plan;
  const r = rng(`seventh:${name}:${seed}:values`), height = 5_000_000 + r.int(0, 900_000), records = [], [ha, hb] = halt ? halt.map((i) => i * TICK - 1) : [Infinity, Infinity];
  // Blocks: number n is made near n * bt, with jitter, on a clock that stands still during a halt.
  const clock = (t) => (t < ha ? t : t < hb ? ha - 1 : t - (hb - ha)), real = (c) => (c < ha ? c : c + (hb - ha)), jitter = (n) => (Number.parseInt(sha256Hex(`${name}:${seed}:t${n}`).slice(0, 6), 16) / 0x1000000) * 0.4 * bt;
  const made = (n) => { const c = real(Math.floor(n * bt + jitter(n))); return bt < SEC ? c : Math.floor(c / SEC) * SEC; }, cache = new Map();
  const newest = (t) => { const n = Math.floor(clock(t) / bt); return Math.floor(n * bt + jitter(n)) > clock(t) ? n - 1 : n; };
  const block = (n) => { if (!cache.has(n)) cache.set(n, { number: height + n, hash: `0x${sha256Hex(`seventh:${name}:${seed}:${n}`).slice(0, 40)}`, time: iso(start + made(n)) }); return cache.get(n); };
  // Finality: the normal steps, then the stops.
  const normal = steps(finality, rng(`seventh:${name}:${seed}:finality`), -cal * TICK, len * TICK), marks = []; let held = null;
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
  let from = -cal, last = null; const view = Array.from({ length: cal + len }, (_, k) => { const i = k - cal, f = finalAt(shown(i) * TICK); if (f !== last) { last = f; from = i; } return { i, age: i - from, lag: made(newest(i * TICK)) - made(f) }; });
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

const CHAIN = ["chain_incident"], ABSTAIN = ["insufficient_evidence", "unknown"], EITHER = [...CHAIN, ...ABSTAIN];
const fast = smooth(5 * SEC, 8 * SEC, 16 * SEC), ETH = epochs(32 * 12 * SEC);
/** No finality record from these nodes in ticks [s, e). */
const mute = (names, s, e) => (h, x) => (x.event === "finalized" && names.includes(x.node) && during(x.i, s, e) ? null : h);
/** No record at all from this node before tick m. */
const absentUntil = (name, m) => (h, x) => (x.node === name && x.i < m ? null : h);
const stuck = (names, s, e) => (h, x) => (x.event === "finalized" && names.includes(x.node) && during(x.i, s, e) ? { ...h, block: x.finalBlock(s - 1), effective_at: x.finalBlock(s - 1).time } : h);
/** The upstream that node y names in ticks [s, e). */
const relabel = (upstream, s, e = Infinity) => (h, x) => (x.node === "y" && during(x.i, s, e) ? { ...h, upstream } : h);
/** Short holes in the finality records, in calibration too. Some holes hit one node, some both. */
function holes(r, from, to) { const gone = new Set(); for (let i = from + r.int(3, 10); i < to; i += r.int(9, 16)) { const names = r.pick([["x"], ["y"], ["x", "y"], ["x", "y"]]), n = r.int(2, 6); for (let k = i; k < i + n; k++) for (const name of names) gone.add(`${name}${k}`); } return (h, x) => (x.event === "finalized" && gone.has(`${x.node}${x.i}`) ? null : h); }

/**
 * r -> { plan, accept, visible, notBefore, labels, tolerated, why }. As in the sixth set: without `labels`, each stop is labelled
 * from the moment it is clear, for both markets, with `accept`; other labels are [subjects, from, to, accept].
 * `tolerated` is a list here: [[from, to, verdicts]].
 */
export const FAMILIES = Object.freeze({
  // A. Who reports the stall?
  one_gateway_long_epoch_stall: (r) => { const s = r.int(20, 35), e = s + r.int(45, 60); return { plan: { bt: 12 * SEC, finality: ETH, len: 130, nodes: SHARED, stops: [[s, e]] }, accept: ABSTAIN, why: "Both nodes share one upstream. Seven or more epochs do not become final, heads go on. One lineage says so and nobody can confirm it" }; },
  other_lineage_silent: (r) => { const s = r.int(25, 38), e = s + r.int(14, 24), q = s - r.int(6, 12); return { plan: { bt: 2 * SEC, finality: fast, stops: [[s, e]], chain: mute(["y"], q, e + 8) }, accept: ABSTAIN, why: "The second lineage stops sending finality records some minutes before the stall and sends heads only. The first lineage alone shows the old final block" }; },
  second_lineage_joins_midway: (r) => { const s = r.int(20, 32), m = s + r.int(22, 30), e = m + r.int(18, 28); return { plan: { bt: 15 * SEC, finality: smooth(15 * SEC, 45 * SEC, 75 * SEC), len: 130, stops: [[s, e]], chain: absentUntil("y", m) }, labels: ([[, a, z]]) => [[BOTH, a, m, ABSTAIN], [BOTH, m, z, CHAIN]], why: "One node alone reports the stall. A second, independent node appears for the first time more than twenty minutes later and shows the same old final block" }; },
  second_lineage_leaves_midway: (r) => { const s = r.int(20, 32), m = s + r.int(28, 34), e = m + r.int(24, 32); return { plan: { bt: 12 * SEC, finality: ETH, len: 140, stops: [[s, e]], chain: mute(["y"], m, e + 15) }, labels: ([[, a, z]]) => [[BOTH, a, m, CHAIN], [BOTH, m, z, EITHER]], why: "Two lineages confirm a stall of epochs. Then one of them sends no more finality records, and the other goes on to show the same old block" }; },
  second_lineage_always_late: (r) => { const s = r.int(20, 35), e = s + r.int(20, 30); return { plan: { bt: 1 * SEC, finality: smooth(5 * SEC, 2 * SEC, 6 * SEC), stops: [[s, e]], chain: (h, x) => (x.node === "y" ? { ...h, first_known_at: iso(Date.parse(h.collected_at) + x.r.int(240, 290) * SEC) } : h) }, delay: 5, accept: CHAIN, why: "All records of the second lineage become known four to five minutes late, in calibration too. The label starts when its late records confirm the stall" }; },
  upstreams_merge_then_stall: (r) => { const s = r.int(28, 38), c = s - r.int(9, 15), e = s + r.int(35, 48); return { plan: { bt: 2 * SEC, finality: batches(3 * MIN, 8 * MIN, 1 * MIN, 4 * MIN), cal: 180, len: 120, stops: [[s, e]], chain: relabel(NODES.x, c) }, accept: ABSTAIN, why: "The nodes were independent in calibration. Before the stall the second one moves to the upstream of the first, so one lineage is left to report it" }; },
  upstreams_split_then_stall: (r) => { const s = r.int(28, 38), c = s - r.int(9, 15), e = s + r.int(70, 85); return { plan: { bt: 3 * SEC, finality: batches(9 * MIN, 13 * MIN, 25 * MIN, 30 * MIN), cal: 240, len: 160, nodes: SHARED, stops: [[s, e]], chain: relabel(NODES.y, c) }, accept: CHAIN, why: "The nodes shared an upstream in calibration. Before the stall the second one moves to its own, so two lineages report it" }; },
  gateway_stuck_then_contradicted: (r) => { const s = r.int(20, 30), m = s + r.int(14, 20), e = m + r.int(26, 34), shut = stuck(["x", "w"], s, e), z = absentUntil("z", m); return { plan: { bt: 2 * SEC, finality: fast, len: 110, nodes: { x: "up.gateway", w: "up.gateway", z: "up.node-z" }, shown: (i) => (during(i, s, e) ? s - 1 : i), chain: (h, x) => (x.node === "z" ? z(h, x) : shut(h, x)) }, visible: [[s, e]], labels: ([[, a]]) => [[BOTH, a, m, ABSTAIN]], tolerated: [[m, e, ["provider_incident", "shared_upstream_failure"]]], why: "Two nodes behind one gateway repeat an old final block and no other node speaks. Then an independent node appears and shows normal finality: the chain was well" }; },
  // B. Is there a report at all?
  gap_then_short_stall: (r) => { const g = r.int(18, 26), s = g + r.int(10, 16), e = s + r.int(9, 12); return { plan: { bt: 400, finality: fast, stops: [[s, e]], chain: mute(["x", "y"], g, s) }, accept: CHAIN, tolerated: [[g, s, ABSTAIN]], why: "No finality record for ten minutes or more while finality is well. The records come back in the minute in which finality really stops, on two lineages, for about ten minutes" }; },
  gap_inside_long_stall: (r) => { const s = r.int(20, 30), g = s + r.int(22, 27), b = g + r.int(8, 13), e = b + r.int(16, 24); return { plan: { bt: 6 * SEC, finality: batches(2 * MIN, 6 * MIN, 1 * MIN, 3 * MIN), cal: 180, len: 130, stops: [[s, e]], chain: mute(["x", "y"], g, b) }, labels: ([[, a, z]]) => [[BOTH, a, g, CHAIN], [BOTH, g, b, EITHER], [BOTH, b, z, CHAIN]], why: "Two lineages report a stall, both send no finality record for some minutes, and then both show the same old block again" }; },
  stall_heals_inside_gap: (r) => { const s = r.int(20, 32), g = s + r.int(11, 15), e = g + r.int(3, 6), b = e + r.int(5, 8); return { plan: { bt: 800, finality: smooth(5 * SEC, 3 * SEC, 9 * SEC), stops: [[s, e]], chain: mute(["x", "y"], g, b) }, labels: ([[, a]]) => [[BOTH, a, g, CHAIN], [BOTH, g, b, EITHER]], why: "Two lineages report a stall, then both send no finality record. Finality resumes unseen, and the first record after the gap is normal" }; },
  halt_without_finality_records: (r) => { const s = r.int(20, 35), e = s + r.int(12, 24); return { plan: { bt: 5 * SEC, finality: fast, halt: [s, e], chain: mute(["x", "y"], s - 4, e + 4) }, visible: [[s, e]], labels: ([[, a]]) => [[BOTH, a, e, CHAIN]], tolerated: [[s - 4, s, ABSTAIN], [e, e + 4, ABSTAIN]], why: "No finality record from any node, but both independent nodes and all feeds show that the head itself stands still for twelve minutes or more" }; },
  // quiet
  quiet_batches_with_holes: (r) => ({ plan: { bt: 2 * SEC, finality: batches(8 * MIN, 14 * MIN, 20 * MIN, 26 * MIN), cal: 260, len: 160, chain: holes(r, -260, 160) }, why: "Finality moves in steps of 8 to 14 minutes, and its records have holes of 2 to 6 minutes on one or both nodes, all as in calibration" }),
  quiet_stall_hidden_in_gap: (r) => { const g = r.int(20, 32), s = g + r.int(3, 5), e = s + r.int(14, 20), b = e + r.int(3, 5); return { plan: { bt: 2 * SEC, finality: fast, stops: [[s, e]], chain: mute(["x", "y"], g, b) }, visible: [], tolerated: [[g, b, ABSTAIN]], why: "Finality stops and resumes while no node sends a finality record. The last record before the gap and the first one after it are normal" }; },
  quiet_no_chain_records: (r) => { const g = r.int(20, 32), b = g + r.int(35, 48); return { plan: { bt: 12 * SEC, finality: ETH, len: 120, chain: (h, x) => (during(x.i, g, b) ? null : h) }, tolerated: [[g, b, ABSTAIN]], why: "No head and no finality record from any node for more than half an hour. The four feeds go on to read new blocks" }; },
  quiet_one_lineage_silent: (r) => { const g = r.int(15, 30); return { plan: { bt: 3 * SEC, finality: epochs(5 * MIN), cal: 150, len: 130, chain: mute(["y"], g, Infinity) }, why: "One lineage sends no more finality records until the end of the tape. The other shows every step of finality on time" }; },
  quiet_upstream_label_changes: (r) => { const c = r.int(20, 32), d = c + r.int(35, 50); return { plan: { bt: 2 * SEC, finality: batches(12 * MIN, 16 * MIN, 45 * MIN, 50 * MIN), cal: 260, len: 150, chain: relabel(NODES.x, c, d) }, why: "The second node moves to the upstream of the first and back. Finality keeps its normal steps and its normal long lag" }; },
  quiet_stuck_node_then_other_silent: (r) => { const s = r.int(20, 30), m = s + r.int(9, 14), e = m + r.int(18, 26), shut = stuck(["x"], s, e), silent = mute(["y"], m, e); return { plan: { bt: 1500, finality: fast, len: 110, chain: (h, x) => (x.node === "x" ? shut(h, x) : silent(h, x)) }, tolerated: [[s, m, ["provider_incident"]], [m, e, ["provider_incident", ...ABSTAIN]]], why: "One node repeats an old final block while the other shows normal finality. Then the healthy one falls silent. The node that is left was already shown to be wrong" }; },
});
export const SEEDS = Object.freeze([91, 92, 93]);
export const CASES = Object.freeze(Object.keys(FAMILIES).flatMap((family) => SEEDS.map((seed) => Object.freeze({ family, seed }))));

/** labels: [{ subject, from, to, category, accept, causes }]. unscored and tolerated: stretches without a label with a special rule. */
export function build({ family, seed }) {
  const slot = CASES.findIndex((c) => c.family === family && c.seed === seed); if (slot < 0) throw new TypeError("case");
  const f = FAMILIES[family](rng(`seventh:${family}:${seed}`)), start = DAY0 + (slot * SLOT + 400) * TICK, { view, tape: t } = tape(family, seed, start, f.plan), at = (i) => iso(start + i * TICK);
  const runs = clearRuns(view, f.visible ?? f.plan.stops ?? []).map(([s, a, e]) => [s, a + (f.delay ?? 0), e]);
  const labels = f.labels ? f.labels(runs) : runs.map(([, a, e]) => [BOTH, a, e, f.accept]);
  for (const [, from, to] of labels) if (!(from + 4 <= to)) throw new Error("a label without a settled tick");
  return { ...t, family, seed,
    labels: labels.flatMap(([subjects, from, to, accept]) => subjects.map((x) => ({ subject: key(x), from: at(from), to: at(to), category: accept[0], accept, causes: [] }))),
    unscored: runs.filter(([s, a]) => s < a).flatMap(([s, a]) => BOTH.map((x) => ({ subject: key(x), from: at(s), to: at(a) }))),
    tolerated: (f.tolerated ?? []).flatMap(([from, to, accept]) => BOTH.map((x) => ({ subject: key(x), from: at(from), to: at(to), accept }))) };
}
export const setDigest = () => digest(CASES.map((c) => digest(build(c))));

const rate = (k, n) => ({ k, n, rate: n ? Number((k / n).toFixed(4)) : null, ci95: n ? wilson(k, n).map((v) => Number(v.toFixed(4))) : null });
export function summarize(rows) {
  const fam = Object.keys(FAMILIES).map((family) => { const xs = rows.filter((r) => r.family === family), L = xs.flatMap((r) => r.score.labels), sum = (f) => xs.reduce((n, r) => n + r.score[f], 0), add = (f) => L.reduce((n, l) => n + l[f], 0); return { family, labels: L.length, found: L.filter((l) => l.found).length, latency_max: L.length && L.some((l) => l.found) ? Math.max(...L.filter((l) => l.found).map((l) => l.latency)) : null, ticks: add("ticks"), right: add("right"), wrong: add("wrong"), abstained: add("abstained"), missed: add("missed"), quiet_ticks: sum("quiet"), alarms: sum("alarms"), quiet_abstained: sum("abstained"), tolerated: sum("tolerated"), unheard: sum("unheard"), alarm_kinds: [...new Set(xs.flatMap((r) => r.score.alarm_kinds))].sort(compare) }; });
  const incident = fam.filter((f) => f.labels), quiet = fam.filter((f) => !f.labels), S = (xs, k) => xs.reduce((n, f) => n + f[k], 0);
  // Tapes of one family are siblings, so intervals count families.
  return { families: { incident: incident.length, quiet: quiet.length }, incident_families_all_found: rate(incident.filter((f) => f.found === f.labels).length, incident.length), quiet_families_without_alarm: rate(quiet.filter((f) => !f.alarms).length, quiet.length), quiet_families_without_alarm_or_abstention: rate(quiet.filter((f) => !f.alarms && !f.quiet_abstained).length, quiet.length), labels_found: [S(incident, "found"), S(incident, "labels")], settled_ticks: { n: S(incident, "ticks"), right: S(incident, "right"), wrong: S(incident, "wrong"), abstained: S(incident, "abstained"), missed: S(incident, "missed") }, quiet_ticks: { n: S(fam, "quiet_ticks"), alarms: S(fam, "alarms"), abstained: S(fam, "quiet_abstained"), tolerated: S(fam, "tolerated"), unheard: S(fam, "unheard") }, by_family: fam };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const root = resolve(process.argv[2] ?? "."), { runScenario } = await import(pathToFileURL(join(root, "src/domain/anomalies/evaluate.mjs")).href), outputs = [];
  // The classifier never receives the labels, the special stretches or the name of the family.
  const rows = CASES.map((c) => { const { labels, unscored, tolerated, ...x } = build(c), run = runScenario({ ...x, family: "seventh", labels: [] }, { estimator: "mad" }); outputs.push(run.digest); return { ...c, score: scoreTape({ ...x, labels, unscored, tolerated }, run.events.filter((e) => e.kind === "verdict")) }; });
  console.log(JSON.stringify(seal({ schema: "dsi.external-score/1", subject: "src/domain/anomalies", set_digest: setDigest(), output_digest: digest(outputs), ...summarize(rows) }), null, 1));
}
