// Long replay on a generated tape. The tape is produced tick by tick, so the
// measured memory is the engine's and not the tape's.
import { between, TICK } from "./synthetic.mjs";
import { calibrate } from "./calibrate.mjs";
import { configure } from "./config.mjs";
import { createEngine } from "./engine.mjs";
import { fixed, iso, time } from "./observation.mjs";
import { fixedThreshold } from "./evaluate.mjs";
import { sha256 } from "../../lib/canonical.mjs";

const FEEDS = [["feed.a", "up.one"], ["feed.b", "up.two"], ["feed.c", "up.three"], ["feed.d", "up.one"]];
const value = (n) => { const s = n.toString().padStart(9, "0"); return `${s.slice(0, -8)}.${s.slice(-8)}`; };
const level = fixed("1000") / 10n ** 10n;

/** Records of one tick: every subject from every feed, two heads and two finalized marks, with some faults mixed in. */
export function* longTape({ seed, start, subjects, ticks }) {
  const t0 = time(start), block = (n) => ({ number: 1_000_000 + n, hash: `0x${sha256(`${seed}|${n}`).slice(0, 40)}`, time: iso(t0 + n * 12_000) });
  const state = Array.from({ length: subjects }, () => 0); let later = []; // corrections wait for the tick in which they become known
  for (let i = 0; i < ticks; i++) {
    const t = t0 + i * TICK, rows = later.filter((r) => time(r.first_known_at) < t + TICK), at = block(i * 5);
    later = later.filter((r) => time(r.first_known_at) >= t + TICK);
    for (let s = 0; s < subjects; s++) {
      state[s] = Math.trunc((state[s] * 9) / 10) + between(seed, -150, 150, "p", s, i) + (between(seed, 0, 2_999, "jump", s, i) === 0 ? 30_000 : 0);
      for (const [provider, upstream] of FEEDS) {
        if (between(seed, 0, 199, "gap", s, provider, i) === 0) continue;
        const n = (level * BigInt(1_000_000 + state[s] + between(seed, -60, 60, "e", s, upstream, i))) / 1_000_000n, seen = t + between(seed, 2_000, 6_000, "c", s, provider, i);
        const o = { type: "observation", id: `o.${s}.${provider.slice(5)}.${i}`, network: "net.long", protocol: "protocol.synthetic", subject: `market.s${s}`, metric: "metric.level", provider, upstream, block: at, effective_at: iso(t), collected_at: iso(seen), first_known_at: iso(seen + 900), revision: 0, correction_of: null, correction_reason: null, status: "observed", value: value(n), unit: "unit.synthetic", decimals: 8, missing_reason: null, completeness: null, schema_revision: "schema.v1", model_revision: null, finality: "observed" };
        rows.push(o);
        const luck = between(seed, 0, 399, "luck", s, provider, i);
        if (luck === 0) rows.push({ ...o, id: `${o.id}.again`, collected_at: iso(seen + 4_000), first_known_at: iso(seen + 5_000) });
        if (luck === 1) later.push({ ...o, id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: "reason.restated", value: value((n * 1_004n) / 1_000n), collected_at: iso(seen + 3 * TICK), first_known_at: iso(seen + 3 * TICK + 500) });
      }
    }
    for (const x of ["x", "y"]) for (const [event, b] of [["head", at], ["finalized", block(Math.max(0, i * 5 - 64))]]) rows.push({ type: "chain", id: `c.${x}.${event}.${i}`, network: "net.long", event, source: `node.${x}`, upstream: `up.node-${x}`, basis: "reported", block: b, ancestor: null, orphaned: [], effective_at: b.time, collected_at: iso(t + 2_000), first_known_at: iso(t + 2_500) });
    // Delivery order is not known-time order: shuffle inside the tick, reproducibly.
    yield rows.map((r) => [between(seed, 0, 1 << 30, "order", r.id), r]).sort((a, b) => a[0] - b[0]).map(([, r]) => r);
  }
}

export function longReplay({ seed = "bench-1", events = 100_000, subjects = 20, over = {}, restarts = 0, onEvent, clock = () => performance.now() } = {}) {
  const start = "2026-02-01T00:00:00Z", calibration = 120, per_tick = subjects * FEEDS.length + 4, ticks = calibration + Math.ceil(events / (per_tick * 0.99)) + 1, first = [], tape = longTape({ seed, start, subjects, ticks });
  for (let i = 0; i < calibration; i++) first.push(...tape.next().value);
  const from = iso(time(start) + calibration * TICK), config = configure(over), cal = calibrate(first, { from: start, to: from, config }), counts = {};
  const heard = (e) => { const k = e.kind === "verdict" ? e.category : `restatement:${e.outcome}`; counts[k] = (counts[k] ?? 0) + 1; onEvent?.(e); };
  let engine = createEngine({ calibration: cal, config: over, start: from, onEvent: heard }), stops = 0, snapshot_bytes = 0;
  engine.prime(first);
  let n = 0, spent = 0, peak = 0, peak_slots = 0; const rate = [], base = heap();
  for (const rows of tape) {
    if (n >= events) break;
    const a = clock(); for (const r of rows) engine.push(r); spent += clock() - a; n += rows.length;
    // A crash: only the snapshot survives, and the source sends the last tick again.
    if (stops < restarts && n >= ((stops + 1) * events) / (restarts + 1)) { const saved = engine.snapshot(); snapshot_bytes = Math.max(snapshot_bytes, saved.length); engine = createEngine({ calibration: cal, config: over, snapshot: saved, onEvent: heard }); for (const r of rows) engine.push(r); stops++; }
    if (rate.length < Math.floor((n * 10) / events)) { rate.push(spent); const h = heap(); peak = Math.max(peak, h - base); peak_slots = Math.max(peak_slots, engine.size().slots); }
  }
  engine.advance(iso(Math.floor(time(engine.decided()) / TICK) * TICK + 3 * TICK));
  return { records: n, subjects, restarts: stops, snapshot_bytes, verdicts: engine.stats().verdicts, restatements: engine.stats().restatements, refused: engine.stats().refused, counts, seconds: spent / 1000, records_per_second: Math.round(n / (spent / 1000)), tenth_seconds: rate.map((x, i) => Math.round(x - (rate[i - 1] ?? 0)) / 1000), peak_retained_mb: Math.round(peak / 1e5) / 10, peak_rss_mb: Math.round(process.resourceUsage().maxRSS / 1024), peak_slots, peak_buffer: engine.stats().peak_buffer, digest: engine.digest(), engine };
}
/** The simple monitor on the same tape in the same process. It needs the whole tape in memory. */
export function longBaseline({ seed = "bench-1", events = 100_000, subjects = 20, clock = () => performance.now() } = {}) {
  const start = "2026-02-01T00:00:00Z", calibration = 120, ticks = calibration + Math.ceil(events / ((subjects * FEEDS.length + 4) * 0.99)) + 1, records = [...longTape({ seed, start, subjects, ticks })].flat();
  const a = clock(), out = fixedThreshold({ records, start: iso(time(start) + calibration * TICK), end: iso(time(start) + ticks * TICK) }), seconds = (clock() - a) / 1000, counts = {};
  for (const e of out.events) counts[e.category] = (counts[e.category] ?? 0) + 1;
  return { records: records.length, verdicts: out.events.length, counts, seconds, records_per_second: Math.round(records.length / seconds), digest: out.digest };
}
/** Memory still in use after collection when Node runs with --expose-gc; otherwise it includes garbage. */
function heap() { globalThis.gc?.(); return process.memoryUsage().heapUsed; }
