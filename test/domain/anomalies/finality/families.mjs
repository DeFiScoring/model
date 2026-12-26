// Development scenarios for finality stalls. The author of the classifier wrote
// them, so they are for choosing and testing a rule, never for judging it.
//
// Each rhythm sets how fast blocks come and how finality follows them. The
// numbers are invented. The shapes come from the sources in the module README:
// whole epochs, a parent chain, a depth, or votes that arrive irregularly.
import { iso, time } from "../../../../src/domain/anomalies/observation.mjs";
import { TICK, between, world } from "../../../../src/domain/anomalies/synthetic.mjs";
import { sha256 } from "../../../../src/lib/canonical.mjs";

const S = 1_000, MIN = 60_000;
/** block: ms per block. step: ms between finality updates. depth: age of a block when it can become final. skip: percent of updates that do not come. late: largest extra delay of an update in ms. */
export const RHYTHMS = Object.freeze({
  epochs: { block: 12 * S, step: 384 * S, depth: 768 * S, skip: 3, late: 0, calibration: 180, ticks: 120 },
  rollup_on_epochs: { block: 250, step: 384 * S, depth: 1_000 * S, skip: 3, late: 90 * S, calibration: 180, ticks: 120 },
  certificates: { block: 400, step: 400, depth: 400, skip: 0, late: 0, calibration: 120, ticks: 80 },
  fixed_depth: { block: 30 * S, step: 30 * S, depth: 8 * 30 * S, skip: 0, late: 0, calibration: 120, ticks: 80 },
  irregular_votes: { block: 2 * S, step: 45 * S, depth: 20 * S, skip: 30, late: 60 * S, calibration: 240, ticks: 120 },
  slow_blocks: { block: 600 * S, step: 600 * S, depth: 6 * 600 * S, skip: 0, late: 0, calibration: 600, ticks: 240 },
  few_updates: { block: 5 * S, step: 40 * MIN, depth: 40 * MIN, skip: 0, late: 0, calibration: 260, ticks: 260 }, // five updates in the calibration window
});
/** A stall lasts at least six updates and 20 ticks. One or two missing updates carry no label: by the definition in DEFINITIONS.md they are ordinary. */
export const KINDS = Object.freeze(["quiet", "stall", "one_update_missing", "two_updates_missing", "half_speed", "one_node_stuck", "stall_then_halt", "nodes_share_upstream"]);

/** Outside the published counts: the whole chain slows to a quarter, and finality keeps pace with it. */
export const CHAIN_SLOWS = "chain_slows";
/** Outside the counts too: the chain is healthy and nobody reports its final block for a while. */
export const MARKS_MISSING = "marks_missing";
/** And these: a stall after both nodes moved to one upstream, or after one node moved behind the other's. One witness is left. */
export const UPSTREAMS_MERGE = Object.freeze({ to_a_new_one: { "node.x": "up.shared", "node.y": "up.shared" }, to_the_others: { "node.y": "up.nodes-x" } });

export function finalityScenario({ rhythm, kind, seed, start = "2026-01-10T00:00:00Z", lasts = 20, ticks = RHYTHMS[rhythm].ticks }) {
  const R = { ...RHYTHMS[rhythm], ticks }, t0 = time(start) - R.calibration * TICK, origin = t0 - 40 * Math.max(R.step, R.depth), unit = Math.max(R.step, TICK) / TICK;
  const from = Math.round(between(seed, 20, 30, "from", rhythm)), long = Math.max(lasts, Math.ceil(unit * 6)), to = Math.min(R.ticks - 1, from + long), at = (i) => time(start) + i * TICK;
  const stop = at(from), end = at(to), slows = kind === CHAIN_SLOWS, paced = (t) => (slows && t > stop ? stop + (t - stop) / 4 : t), made = (t) => (slows && t > stop ? stop + (t - stop) * 4 : t);
  const number = (t) => 5_000_000 + Math.floor((t - origin) / R.block), block = (n) => ({ number: n, hash: `0x${sha256(`${seed}|${rhythm}|${n}`).slice(0, 40)}`, time: iso(made(origin + (n - 5_000_000) * R.block)) });
  // Newest final height at time t in the ordinary case: the last update that was not skipped and has arrived.
  const usual = (t) => { let k = Math.floor((t - origin - R.depth) / R.step); while (between(seed, 1, 100, "skip", rhythm, k) <= R.skip || origin + k * R.step + R.depth + (R.late ? between(seed, 0, R.late, "late", rhythm, k) : 0) > t) k--; return number(origin + k * R.step); };
  const final = (t, node) => {
    if (slows) return usual(paced(t));
    if (kind === "stall" || kind === "nodes_share_upstream" || kind === "stall_then_halt" || Object.hasOwn(UPSTREAMS_MERGE, kind)) return t >= stop && t < end ? usual(stop) : usual(t);
    if (kind === "one_node_stuck") return node === "node.x" && t >= stop && t < end ? usual(stop) : usual(t);
    if (kind.endsWith("_missing")) { const late = (kind.startsWith("one") ? 1 : 2) * Math.max(R.step, TICK); return t >= stop && t < stop + late ? usual(stop) : usual(t); }
    if (kind === "half_speed") return t >= stop ? usual(stop + (t - stop) / 2) : usual(t);
    return usual(t);
  };
  const halt = kind === "stall_then_halt" ? at(from + Math.ceil(long / 2)) : Infinity, head = (t) => number(paced(Math.min(t, t < end ? halt : Infinity)));
  const kept = {}, first = (i) => { while (i > -R.calibration && head(at(i)) === head(at(i - 1))) i--; return i; };
  const moved = (r, x) => (x.i >= from - 5 ? UPSTREAMS_MERGE[kind]?.[x.source] ?? r.upstream : r.upstream), mark = (r, n) => { const b = block(n); return { ...r, block: b, effective_at: b.time }; };
  const plan = {
    providers: { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three" }, ...(kind === "nodes_share_upstream" ? { sources: { "node.x": "up.same", "node.y": "up.same" } } : {}),
    heads: (h, x) => mark({ ...h, upstream: moved(h, x) }, head(x.t)), finals: (f, x) => (kind === MARKS_MISSING && x.t >= stop && x.t < end ? null : mark({ ...f, upstream: moved(f, x) }, final(x.t, x.source))),
    reading: (o, x) => { const k = x.provider; (kept[k] ??= new Map()).set(x.i, o); const old = kept[k].get(first(x.i)) ?? o; return { ...old, block: block(head(x.t)), id: o.id, collected_at: o.collected_at, first_known_at: o.first_known_at }; },
    // Two nodes with one upstream are one report, so nothing about the chain follows.
    labels: ["stall", "stall_then_halt"].includes(kind) ? [{ subject: "market.one", from, to, category: "chain_incident", causes: ["finality_stall", "chain_halt"] }] : kind === "half_speed" ? [{ subject: "market.one", from, to: R.ticks, category: "chain_incident", causes: ["finality_stall"] }] : [],
  };
  return { schema: "dsi.anomaly-scenario/1", family: `${rhythm}.${kind}`, seed, step_ticks: unit, ...world({ seed: `${seed}.${rhythm}`, start, ticks: R.ticks, calibration: R.calibration, subjects: ["market.one"], plan }) };
}
