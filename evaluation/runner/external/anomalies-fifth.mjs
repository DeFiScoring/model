#!/usr/bin/env node
// A fifth set of synthetic tapes for the anomaly classifier (#50), with its own
// generator and its own scorer, written by the evaluation session.
//   node evaluation/runner/external/anomalies-fifth.mjs CHECKOUT
// scores the classifier in that checkout. The author read DEFINITIONS.md, the
// record format, the descriptions of the earlier sets, the scorer's command file
// and one tape with one result. The classifier and its settings were not read.
// Tapes, labels and scoring rules were committed before the first run.
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { compare, digest, seal, sha256Hex } from "../../../src/validation/kernel/canonical.mjs";
import { rng } from "../../../src/validation/kernel/prng.mjs";
import { wilson } from "../../../src/validation/kernel/stats.mjs";

const TICK = 60_000, CAL = 120, LEN = 100, DAY0 = Date.UTC(2027, 3, 5), NET = "net.synthetic";
const TRIO = { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three" }, FOUR = { ...TRIO, "feed.d": "up.four" };
const iso = (ms) => new Date(ms).toISOString().replace(".000Z", "Z"), key = (subject) => `${NET}|${subject}|metric.level`;
const BOTH = ["market.one", "market.two"], during = (i, s, e) => i >= s && i < e;
const down = (o) => ({ ...o, status: "unavailable", value: null, missing_reason: "endpoint_down" });
const times = (o, factor) => ({ ...o, value: (Number(o.value) * factor).toFixed(o.decimals) });
const off = (o, ppm) => times(o, 1 + ppm / 1e6);

/**
 * One tape. plan: providers, subjects, move(subject, i) in ppm for all sources,
 * noise in ppm, block(i) -> newest block at tick i, salt(k, i) -> branch of block k as seen at tick i, reading(o, x) -> reading,
 * list or null, chain(h, i) -> chain record, list or null.
 */
function tape(name, seed, start, plan) {
  const { providers = FOUR, subjects = BOTH, move = () => 0, noise = 250, step = 150, depth = 0, block = (i) => i, reading = (o) => o, chain = (h) => h, base = [900, 2600], decimals = 8, salt = () => "main" } = plan;
  const r = rng(`${name}:${seed}:values`), height = 5_000_000 + r.int(0, 900_000), t0 = start - CAL * TICK, records = [], done = new Map();
  const at = (i) => iso(start + i * TICK), blockOf = (k, i) => ({ number: height + k + CAL, hash: `0x${sha256Hex(`${name}:${seed}:${salt(k, i)}:${k}`).slice(0, 40)}`, time: at(k) });
  const walk = Object.fromEntries(subjects.map((s, n) => { let v = base[n % base.length] * (1 + r.unit()); return [s, Array.from({ length: CAL + LEN }, () => (v *= 1 + (r.unit() - 0.5) * 2 * step / 1e6))]; }));
  for (let i = -CAL; i < LEN; i++) {
    const k = block(i), late = (lo, hi) => start + i * TICK + r.int(lo, hi);
    for (const node of ["x", "y"]) for (const event of ["head", "finalized"]) {
      const b = blockOf(event === "head" ? k : Math.max(-CAL, k - 12), i), c = late(900, 3000), h = { type: "chain", id: `chain.${node}.${event}.${i + CAL}`, network: NET, event, source: `node.${node}`, upstream: `up.node-${node}`, basis: "reported", block: b, ancestor: null, orphaned: [], effective_at: b.time, collected_at: iso(c), first_known_at: iso(c + 400) };
      records.push(...[chain(h, { i, node, event, blockOf })].flat().filter(Boolean));
    }
    for (const s of subjects) for (const [p, upstream] of Object.entries(providers)) {
      const j = Math.max(-CAL, k - depth), b = blockOf(j, i), c = late(3500, 9000), level = walk[s][j + CAL] * (1 + move(s, j) / 1e6), v = level * (1 + (r.unit() - 0.5) * 2 * noise / 1e6);
      const o = { type: "observation", id: `obs.${s.slice(7)}.${p.slice(5)}.${i + CAL}`, network: NET, protocol: "protocol.synthetic", subject: s, metric: "metric.level", provider: p, upstream, block: b, effective_at: b.time, collected_at: iso(c), first_known_at: iso(c + r.int(300, 1500)), revision: 0, correction_of: null, correction_reason: null, status: "observed", value: v.toFixed(decimals), unit: "unit.synthetic", decimals, missing_reason: null, completeness: { received: 100, expected: 100 }, schema_revision: "schema.v1", model_revision: "model.m1", finality: "observed" };
      const repeat = done.get(`${s}|${p}|${j}`); // the same block read twice gives the same content
      const own = repeat ? { ...o, value: repeat } : o; done.set(`${s}|${p}|${j}`, own.value);
      const past = (n) => ({ ...o, value: done.get(`${s}|${p}|${n}`), block: blockOf(n, n), effective_at: blockOf(n, n).time }), other = (s2) => (walk[s2][j + CAL] * (1 + move(s2, j) / 1e6)).toFixed(decimals);
      records.push(...[reading(own, { i, s, p, r, past, other })].flat().filter(Boolean));
    }
  }
  records.sort((a, b) => compare(a.first_known_at.padEnd(24, "0"), b.first_known_at.padEnd(24, "0")) || compare(a.id, b.id));
  return { schema: "dsi.anomaly-scenario/1", network: NET, start: iso(start), end: at(LEN), calibration: { from: iso(t0), to: iso(start) }, records };
}
const restated = (o, ppm, wait) => ({ ...off(o, ppm), id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: "source_restatement", collected_at: iso(Date.parse(o.collected_at) + wait * TICK), first_known_at: iso(Date.parse(o.collected_at) + wait * TICK + 900) });

/** Each family: (s, e, r) -> { plan, labels: [[subjects, from, to, category]], cause }. No labels means quiet. */
export const FAMILIES = Object.freeze({
  // one provider
  markets_swapped: (s, e) => ({ plan: { reading: (o, x) => (x.p === "feed.b" && during(x.i, s, e) ? { ...o, value: x.other(x.s === BOTH[0] ? BOTH[1] : BOTH[0]) } : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "One provider delivers the value of the other market under each name" }),
  thousandfold: (s, e) => ({ plan: { reading: (o, x) => (x.p === "feed.a" && x.s === BOTH[0] && during(x.i, s, e) ? times(o, 1000) : o) }, labels: [[[BOTH[0]], s, e, "provider_incident"]], why: "One provider reports a value a thousand times too large" }),
  frozen_content: (s, e) => ({ plan: { move: (_m, i) => i * 450, reading: (o, x) => (x.p === "feed.c" && during(x.i, s, e) ? x.past(s - 1) : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "One provider keeps answering with one old block while the level rises by 450 ppm per tick, as in calibration" }),
  partial_batches: (s, e) => ({ plan: { reading: (o, x) => (x.p === "feed.d" && during(x.i, s, e) ? { ...o, completeness: { received: 35, expected: 100 } } : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "One provider delivers 35 of 100 parts; its value still agrees" }),
  creeping_error: (s, e) => ({ plan: { reading: (o, x) => (x.p === "feed.b" && during(x.i, s, e) ? off(o, (x.i - s + 1) * 500) : o) }, labels: [[BOTH, s + 4, e, "provider_incident"]], why: "One provider moves away by 500 ppm per tick. The label starts above 2,000 ppm" }),
  flapping: (s, e) => ({ plan: { reading: (o, x) => (x.p === "feed.a" && during(x.i, s, e) && (x.i - s) % 5 < 3 ? down(o) : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "One endpoint is down for three ticks in every five" }),
  outage_hides_no_move: (s, e) => ({ plan: { move: (_m, i) => (i >= s + 4 ? 42_000 : 0), reading: (o, x) => (x.p === "feed.d" && during(x.i, s, e) ? down(o) : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "One provider is down before, during and after a real move. The provider has precedence" }),
  two_unrelated_outages: (s, e) => ({ plan: { reading: (o, x) => ((x.p === "feed.a" && during(x.i, s, e)) || (x.p === "feed.b" && during(x.i, s + 5, e)) ? down(o) : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "Two providers with different upstreams are down. Nothing is shared" }),
  unknown_upstream_wrong: (s, e) => ({ plan: { providers: { ...TRIO, "feed.n": null }, reading: (o, x) => (x.p === "feed.n" && during(x.i, s, e) ? off(o, -30_000) : o) }, labels: [[BOTH, s, e, "provider_incident"]], why: "The provider whose upstream is unknown is 3 percent too low" }),
  // one upstream
  three_mirrors_down: (s, e) => ({ plan: { providers: { "feed.a": "up.one", "feed.b": "up.one", "feed.c": "up.one", "feed.d": "up.two", "feed.e": "up.three" }, reading: (o, x) => (["feed.a", "feed.b", "feed.c"].includes(x.p) && during(x.i, s, e) ? down(o) : o) }, labels: [[BOTH, s, e, "shared_upstream_failure"]], why: "All three mirrors of one upstream are down" }),
  mirrors_partial: (s, e) => ({ plan: { providers: { ...TRIO, "feed.d": "up.one" }, reading: (o, x) => (["feed.a", "feed.d"].includes(x.p) && during(x.i, s, e) ? { ...o, completeness: { received: 20, expected: 100 } } : o) }, labels: [[BOTH, s, e, "shared_upstream_failure"]], why: "Both mirrors of one upstream deliver 20 of 100 parts" }),
  mirrors_wrong: (s, e) => ({ plan: { providers: { ...TRIO, "feed.d": "up.one" }, reading: (o, x) => (["feed.a", "feed.d"].includes(x.p) && x.s === BOTH[1] && during(x.i, s, e) ? off(o, 25_000) : o) }, labels: [[[BOTH[1]], s, e, "shared_upstream_failure"]], why: "Both mirrors of one upstream are 2.5 percent too high in one market" }),
  // the network
  chain_stops: (s, e) => ({ plan: { block: (i) => (i < s ? i : i < e ? s - 1 : i) }, labels: [[BOTH, s, e, "chain_incident"]], why: "No new block for the whole time. The feeds repeat the last one" }),
  finality_stops: (s, e) => ({ plan: { chain: (h, x) => (x.event === "finalized" && during(x.i, s, e) ? { ...h, block: x.blockOf(s - 13, x.i), effective_at: x.blockOf(s - 13, x.i).time } : h) }, labels: [[BOTH, s, e, "chain_incident"]], why: "Blocks go on, but both nodes report an unchanged final block" }),
  five_blocks_replaced: (s) => ({ plan: { salt: (k, i) => (i >= s && k >= s - 5 ? "new" : "main"), chain: (h, x) => (x.event === "head" && x.i === s ? [h, { ...h, id: `${h.id}.reorg`, event: "reorg", basis: "linked", ancestor: h.block.number - 6, orphaned: [1, 2, 3, 4, 5].map((n) => x.blockOf(s - n, s - 1).hash) }] : h) }, labels: [[BOTH, s, s + 10, "chain_incident"]], why: "Linked headers remove the last five blocks, which all feeds had read" }),
  // the model
  new_model_shift: (s, e) => ({ plan: { reading: (o, x) => (x.p === "feed.c" && during(x.i, s, e) ? { ...off(o, 18_000), model_revision: "model.m2" } : o) }, labels: [[BOTH, s, e, "model_revision"]], why: "One provider computes with a new model, 1.8 percent higher, and goes back later" }),
  // a real move
  crash: (s) => ({ plan: { move: (_m, i) => (i >= s ? -120_000 : 0) }, labels: [[BOTH, s, s + 6, "legitimate_change"]], why: "All sources fall by 12 percent in one tick" }),
  two_sources_move: (s) => ({ plan: { providers: { "feed.a": "up.one", "feed.b": "up.two" }, move: (m, i) => (m === BOTH[0] && i >= s ? 35_000 : 0) }, labels: [[[BOTH[0]], s, s + 6, "legitimate_change"]], why: "There are two independent sources, and both move" }),
  // not decidable
  lone_source_jumps: (s) => ({ plan: { providers: { "feed.a": "up.one" }, move: (m, i) => (m === BOTH[0] && i >= s ? 40_000 : 0) }, labels: [[[BOTH[0]], s, s + 6, "insufficient_evidence"]], why: "The only source jumps, and nobody can confirm it" }),
  pair_disagrees: (s, e) => ({ plan: { providers: { "feed.a": "up.one", "feed.b": "up.two" }, reading: (o, x) => (x.p === "feed.b" && during(x.i, s, e) ? off(o, 28_000) : o) }, labels: [[BOTH, s, e, "unknown"]], why: "Two independent sources differ, and there is no third" }),
  // quiet, all with the same habit in calibration
  quiet_plain: () => ({ plan: {}, labels: [], why: "Nothing happens" }),
  quiet_long_wave: () => ({ plan: { move: (_m, i) => 14_000 * Math.sin((2 * Math.PI * i) / 70) }, labels: [], why: "A wave of 1.4 percent each way with a period of 70 ticks" }),
  quiet_noisy_sources: () => ({ plan: { noise: 1300 }, labels: [], why: "Every source has noise of up to 1,300 ppm" }),
  quiet_single_gaps: () => ({ plan: { reading: (o, x) => (x.p === "feed.b" && (x.i + CAL) % 25 === 11 ? null : o) }, labels: [], why: "One provider misses one reading every 25 ticks" }),
  quiet_new_schema: (s) => ({ plan: { reading: (o, x) => (x.p === "feed.a" && x.i >= s ? { ...o, schema_revision: "schema.v2" } : o) }, labels: [], why: "One provider changes its schema name. Three others confirm every value" }),
  quiet_tiny_price: () => ({ plan: { base: [0.0000031, 0.0000074], decimals: 14 }, labels: [], why: "Prices of a few millionths with 14 decimals" }),
  quiet_late_delivery: () => ({ plan: { reading: (o, x) => (x.p === "feed.c" ? { ...o, first_known_at: iso(Date.parse(o.collected_at) + x.r.int(12_000, 40_000)) } : o) }, labels: [], why: "One provider's readings always become known 12 to 40 seconds late" }),
  quiet_one_lineage: () => ({ plan: { providers: { "feed.a": "up.one", "feed.b": "up.one", "feed.c": "up.one" } }, labels: [], why: "Three mirrors of one upstream, and a calm market" }),
  quiet_deep_readings: (s) => ({ plan: { depth: 8, salt: (k, i) => (i >= s && k >= s - 2 ? "new" : "main"), chain: (h, x) => (x.event === "head" && x.i === s ? [h, { ...h, id: `${h.id}.reorg`, event: "reorg", basis: "linked", ancestor: h.block.number - 3, orphaned: [1, 2].map((n) => x.blockOf(s - n, s - 1).hash) }] : h) }, labels: [], why: "Two blocks are replaced. All feeds read eight blocks behind the head" }),
  quiet_small_restatements: () => ({ plan: { reading: (o, x) => (x.p === "feed.d" && (x.i + CAL) % 9 === 4 ? [o, restated(o, x.r.int(-200, 200), 6)] : o) }, labels: [], why: "One provider restates every ninth reading by at most 200 ppm" }),
});
export const SEEDS = Object.freeze([71, 72, 73]);
export const CASES = Object.freeze(Object.keys(FAMILIES).flatMap((family) => SEEDS.map((seed) => Object.freeze({ family, seed }))));

export function build({ family, seed }) {
  const r = rng(`fifth:${family}:${seed}`), s = r.int(20, 35), e = s + r.int(16, 28), slot = CASES.findIndex((c) => c.family === family && c.seed === seed); if (slot < 0) throw new TypeError("case");
  const f = FAMILIES[family](s, e, r), start = DAY0 + (slot * 300 + 150) * TICK, t = tape(family, seed, start, f.plan);
  return { ...t, family, seed, labels: f.labels.flatMap(([subjects, from, to, category]) => subjects.map((x) => ({ subject: key(x), from: iso(start + from * TICK), to: iso(start + to * TICK), category, causes: [] }))) };
}
export const setDigest = () => digest(CASES.map((c) => digest(build(c))));

// Scoring rules, fixed before the first run. A verdict at tick t speaks about the reading before it, so a label [from, to) covers verdicts in (from, to].
const SETTLE = 3, TAIL = 12, ABSTAIN = ["unknown", "insufficient_evidence"];
/** verdicts: [{ subject, at, category }]. Found: the right category at least once inside the label. Right ticks: from SETTLE ticks after the start. Quiet ticks: outside every label and TAIL ticks after it. */
export function scoreTape(x, verdicts) {
  const by = new Map(); for (const v of verdicts) { const k = `${v.subject}@${Date.parse(v.at)}`; if (!by.has(k)) by.set(k, v.category); } // the first verdict of a tick counts, not a later restatement
  const start = Date.parse(x.start), subjects = [...new Set(x.records.filter((r) => r.type === "observation").map((r) => `${r.network}|${r.subject}|${r.metric}`))], out = { labels: [], quiet: 0, alarms: 0, abstained: 0, unheard: 0, alarm_kinds: [] };
  for (const l of x.labels) { const a = Date.parse(l.from), b = Date.parse(l.to), row = { category: l.category, found: false, latency: null, ticks: 0, right: 0, wrong: 0, abstained: 0, missed: 0 };
    for (let t = a + TICK; t <= b; t += TICK) { const c = by.get(`${l.subject}@${t}`); if (c === l.category && !row.found) { row.found = true; row.latency = (t - a) / TICK - 1; } if (t <= a + SETTLE * TICK) continue; row.ticks++; if (c === l.category) row.right++; else if (c === undefined || c === "none") row.missed++; else if (ABSTAIN.includes(c)) row.abstained++; else row.wrong++; }
    out.labels.push(row); }
  for (const s of subjects) for (let t = start + TICK; t <= start + LEN * TICK; t += TICK) { if (x.labels.some((l) => l.subject === s && t > Date.parse(l.from) && t <= Date.parse(l.to) + TAIL * TICK)) continue; out.quiet++; const c = by.get(`${s}@${t}`); if (c === undefined) out.unheard++; else if (ABSTAIN.includes(c)) out.abstained++; else if (c !== "none") { out.alarms++; out.alarm_kinds.push(c); } }
  return out;
}
const rate = (k, n) => ({ k, n, rate: n ? Number((k / n).toFixed(4)) : null, ci95: n ? wilson(k, n).map((v) => Number(v.toFixed(4))) : null });
export function summarize(rows) {
  const fam = Object.keys(FAMILIES).map((family) => { const xs = rows.filter((r) => r.family === family), L = xs.flatMap((r) => r.score.labels), sum = (f) => xs.reduce((n, r) => n + r.score[f], 0), add = (f) => L.reduce((n, l) => n + l[f], 0); return { family, labels: L.length, found: L.filter((l) => l.found).length, latency_max: L.length && L.some((l) => l.found) ? Math.max(...L.filter((l) => l.found).map((l) => l.latency)) : null, ticks: add("ticks"), right: add("right"), wrong: add("wrong"), abstained: add("abstained"), missed: add("missed"), quiet_ticks: sum("quiet"), alarms: sum("alarms"), quiet_abstained: sum("abstained"), unheard: sum("unheard"), alarm_kinds: [...new Set(xs.flatMap((r) => r.score.alarm_kinds))].sort(compare) }; });
  const incident = fam.filter((f) => f.labels), quiet = fam.filter((f) => !f.labels), S = (xs, k) => xs.reduce((n, f) => n + f[k], 0);
  // Tapes of one family are siblings, so intervals count families.
  return { families: { incident: incident.length, quiet: quiet.length }, incident_families_all_found: rate(incident.filter((f) => f.found === f.labels).length, incident.length), quiet_families_without_alarm: rate(quiet.filter((f) => !f.alarms).length, quiet.length), labels_found: [S(incident, "found"), S(incident, "labels")], settled_ticks: { n: S(incident, "ticks"), right: S(incident, "right"), wrong: S(incident, "wrong"), abstained: S(incident, "abstained"), missed: S(incident, "missed") }, quiet_ticks: { n: S(fam, "quiet_ticks"), alarms: S(fam, "alarms"), abstained: S(fam, "quiet_abstained"), unheard: S(fam, "unheard") }, by_family: fam };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const root = resolve(process.argv[2] ?? "."), { runScenario } = await import(pathToFileURL(join(root, "src/domain/anomalies/evaluate.mjs")).href), outputs = [];
  const rows = CASES.map((c) => { const { labels, ...x } = build(c), run = runScenario({ ...x, labels: [] }, { estimator: "mad" }); outputs.push(run.digest); return { ...c, score: scoreTape({ ...x, labels }, run.events.filter((e) => e.kind === "verdict")) }; }); // the classifier never receives the labels
  console.log(JSON.stringify(seal({ schema: "dsi.external-score/1", subject: "src/domain/anomalies", set_digest: setDigest(), output_digest: digest(outputs), ...summarize(rows) }), null, 1));
}
