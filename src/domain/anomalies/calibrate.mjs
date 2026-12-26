// Frozen calibration. It reads only records known by the end of its window,
// and the engine refuses to decide inside that window.
//
// Provider lineage is fixed here. A record that later claims another upstream
// does not make its provider independent.
import { digest, compare } from "../../lib/canonical.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { factDigest, fixed, ppm, recordProblem, time } from "./observation.mjs";
import { center, median, mode, spread } from "./robust.mjs";

const gaps = (xs) => xs.slice(1).map((x, i) => x - xs[i]);
/** Usual value plus an allowance for the usual spread, at least `floor` above it. */
const limit = (xs, k, floor) => { if (!xs.length) return null; const m = median(xs); return Math.ceil(m + Math.max(k * spread(xs.map((x) => x - m), "mad"), floor)); };

/**
 * The longest usual wait. Readings and blocks that come at random have a long
 * tail that the usual spread does not describe. When at least three waits in
 * the calibration window exceed the usual limit, long waits are part of the
 * pattern and half as much again as the longest one is allowed. One or two are
 * treated as faults inside the window and change nothing.
 */
const waitLimit = (xs, k, floor) => { const usual = limit(xs, k, floor); return usual === null || xs.filter((x) => x > usual).length < 3 ? usual : Math.max(usual, Math.ceil(1.5 * xs.reduce((a, x) => Math.max(a, x), 0))); };
/** `blocks` behind on a fast chain. On a slow chain that would be hours, so there the same `ms` count, but never less than one block. */
const lagFloor = (block_ms, { lag_floor_blocks: blocks, lag_floor_ms: ms }) => (block_ms === null ? blocks : Math.min(blocks, Math.max(1, Math.ceil(ms / block_ms))));

/**
 * The rhythm of finality on one network: how often the final block moves, by how
 * many blocks, and how far it usually is behind the head. A number of blocks
 * means nothing by itself: 40 blocks are ten seconds on one chain and seven
 * hours on another. So both limits count usual updates.
 *   wait_ms  the longest usual time without a new final block
 *   lag      the greatest usual distance to the head
 * Sources report the same chain, so the number of updates is that of the best source and not a sum.
 */
export function finalityRhythm(marks, headAt, config) {
  const waits = [], sizes = [], lags = []; let updates = 0;
  for (const rows of Object.values(marks)) {
    let top = null, count = 0;
    for (const { t, number } of rows) {
      const h = headAt(t); if (h !== null) lags.push(h - number);
      if (top !== null && number <= top.number) continue;
      // The first mark was already there when the window began, so its age is unknown.
      if (top !== null && top !== rows[0]) waits.push(t - top.t);
      if (top !== null) { sizes.push(number - top.number); count++; }
      top = { t, number };
    }
    updates = Math.max(updates, count);
  }
  if (updates < 3 || !waits.length || !lags.length) return null;
  const step_ms = median(waits), step_blocks = median(sizes), m = config.finality_missed;
  // Updates that come irregularly have a tail. A value up to half above the usual limit belongs to it, and one more update is allowed on top. Anything longer in the window was a fault and is not learned.
  const tail = (xs, usual, step) => Math.max(usual, xs.reduce((a, x) => (x <= 1.5 * usual ? Math.max(a, x) : a), 0) + step);
  const wait = waitLimit(waits, config.k, Math.max(m * step_ms, config.stall_floor_ms)), far = limit(lags, config.k, m * step_blocks);
  return { updates, sure: updates >= config.finality_min_updates, step_ms, step_blocks, wait_ms: tail(waits, wait, step_ms), lag: tail(lags, far, step_blocks) };
}

export function calibrate(records, { from, to, config }) {
  const a = time(from), b = time(to);
  if (!(a < b)) throw new DsiError("usage", "bad_calibration_window");
  // The engine refuses malformed records, so they must not shape the calibration either.
  const inside = records.filter((r) => recordProblem(r) === null).map((r) => ({ r, k: time(r.first_known_at) })).filter(({ r, k }) => k <= b && k >= a && time(r.effective_at) >= a).sort((x, y) => x.k - y.k || compare(x.r.id, y.r.id)).map(({ r }) => r);
  const upstreams = {}, heads = {}, finals = {}, series = {};
  const claim = (net, name, up) => { const k = `${net}|${name}`; if (!Object.hasOwn(upstreams, k)) upstreams[k] = up; else if (upstreams[k] !== up) upstreams[k] = null; };
  for (const r of inside) {
    claim(r.network, r.type === "chain" ? `source:${r.source}` : `provider:${r.provider}`, r.upstream);
    if (r.type === "chain") { if (r.event === "head") (heads[r.network] ??= []).push(r); else if (r.event === "finalized") (finals[r.network] ??= []).push(r); }
    else ((series[`${r.network}|${r.subject}|${r.metric}`] ??= {})[r.provider] ??= []).push(r);
  }
  // Highest head known at t. `inside` is in known order, so a running maximum and a binary search are enough.
  const tops = Object.fromEntries(Object.entries(heads).map(([net, hs]) => { let top = -1; return [net, hs.map((h) => [time(h.first_known_at), top = Math.max(top, h.block.number)])]; }));
  const headAt = (net, t) => { const xs = tops[net] ?? []; let lo = 0, hi = xs.length; while (lo < hi) { const m = (lo + hi) >> 1; if (xs[m][0] <= t) lo = m + 1; else hi = m; } return lo ? xs[lo - 1][1] : null; };
  const networks = {};
  for (const net of Object.keys(heads).sort(compare)) {
    const firsts = new Map(); // head number to the first time it was known, over all sources
    for (const h of heads[net]) if (!firsts.has(h.block.number)) firsts.set(h.block.number, time(h.first_known_at));
    const step = gaps([...firsts.values()].sort((x, y) => x - y));
    // Time per block, not per reading: a source that is asked once a minute skips blocks.
    const known = [...firsts].sort((x, y) => x[0] - y[0]), blocks = known.at(-1)[0] - known[0][0], took = known.at(-1)[1] - known[0][1];
    const marks = {}; for (const f of finals[net] ?? []) (marks[f.source] ??= []).push({ t: time(f.first_known_at), number: f.block.number });
    networks[net] = {
      block_ms: step.length >= config.min_history && blocks > 0 && took > 0 ? Math.round(took / blocks) : null,
      head_interval_ms: step.length >= config.min_history ? median(step) : null,
      stall_ms: step.length >= config.min_history ? waitLimit(step, config.k, config.stall_floor_ms) : null,
      finality: finalityRhythm(marks, (t) => headAt(net, t), config),
    };
  }
  const subjects = {};
  for (const key of Object.keys(series).sort(compare)) {
    const S = { providers: {}, protocol: null, unit: null, divergence_ppm: null }, values = {}, sizes = [], protocols = new Set(), units = new Set();
    // A level that passes near zero has no useful ratio to itself. Its usual size is the base instead.
    for (const r of Object.values(series[key]).flat()) if (r.value !== null) { const n = fixed(r.value); sizes.push(n < 0n ? -n : n); }
    const usual = median(sizes) ?? 0n, least = sizes.some((n) => n * 4n < usual) ? usual : 0n;
    S.least_base = least.toString();
    for (const p of Object.keys(series[key]).sort(compare)) {
      // Each effective time once, at the newest revision known by the end of the window.
      const best = new Map();
      for (const r of series[key][p]) { const e = time(r.effective_at); if (e > time(r.collected_at) + config.skew_ms) continue; const o = best.get(e); if (!o || r.revision > o.revision) best.set(e, r); }
      const rows = [...best.entries()].sort((x, y) => x[0] - y[0]), valued = rows.filter(([, r]) => r.value !== null);
      const ns = valued.map(([, r]) => fixed(r.value)), devs = [];
      for (let i = config.window; i < ns.length; i++) devs.push(ppm(ns[i], center(ns.slice(i - config.window, i), config.estimator), least));
      valued.forEach(([, r]) => { if (r.protocol !== null) protocols.add(r.protocol); units.add(r.unit); });
      values[p] = valued.map(([e, r]) => ({ e, n: fixed(r.value) }));
      const enough = devs.length >= config.min_history, col = (f) => rows.map(([, r]) => f(r)).filter((x) => x !== null);
      const lag = col((r) => { const h = r.block && headAt(r.network, time(r.collected_at)); return h === null || r.block === null ? null : Math.max(0, h - r.block.number); });
      const full = col((r) => (r.completeness ? (r.completeness.received * 1e6) / r.completeness.expected : null));
      S.providers[p] = {
        readings: rows.length, sufficient: enough,
        cadence_ms: rows.length > config.window ? median(gaps(rows.map(([e]) => e))) : null,
        silence_ms: rows.length > config.window ? waitLimit(gaps([...new Set(series[key][p].map((r) => time(r.first_known_at)))]), config.k, config.silence_cadences * median(gaps(rows.map(([e]) => e)))) : null,
        source_delay_ms: enough ? limit(col((r) => time(r.collected_at) - time(r.effective_at)), config.k, config.delay_floor_ms) : null,
        index_delay_ms: enough ? limit(col((r) => time(r.first_known_at) - time(r.collected_at)), config.k, config.delay_floor_ms) : null,
        block_lag: lag.length >= config.min_history ? limit(lag, config.k, lagFloor(networks[key.split("|")[0]]?.block_ms ?? null, config)) : null,
        repeats: usualRepeats(series[key][p], config.hold_ticks * config.tick_ms),
        block_skew_ms: enough ? limit(col((r) => (r.block ? Math.abs(time(r.effective_at) - time(r.block.time)) : null)), config.k, config.skew_ms) : null,
        complete_ppm: full.length ? Math.floor(Math.min(median(full), 1e6) - config.complete_slack_ppm) : null,
        move_ppm: enough ? (config.estimator === "fixed" ? config.fixed_ppm : Math.ceil(Math.max(config.k * spread(devs, config.estimator), config.move_floor_ppm))) : null,
        decimals: mode(col((r) => (r.value === null ? null : r.decimals))), schemas: [...new Set(col((r) => r.schema_revision))].sort(compare),
        models: [...new Set(col((r) => r.model_revision))].sort(compare),
      };
    }
    const { divergence_ppm, offsets } = divergence(values, (p) => upstreams[`${key.split("|")[0]}|provider:${p}`] ?? null, config, least);
    S.divergence_ppm = divergence_ppm;
    for (const p of Object.keys(S.providers)) S.providers[p].offset_ppm = offsets[p] ?? 0;
    S.protocol = protocols.size === 1 ? [...protocols][0] : null; S.unit = units.size === 1 ? [...units][0] : null;
    subjects[key] = S;
  }
  const body = { schema: "dsi.anomaly-calibration/1", from, to, records: inside.length, records_digest: digest(inside.map((r) => digest(r))), config_digest: digest(config), upstreams, networks, subjects };
  return Object.freeze({ ...body, digest: digest(body) });
}

/** The most repeats of one fact that this provider sent within `span`. A slow chain or a polling collector repeats all the time. */
function usualRepeats(rows, span) {
  const first = new Set(), times = []; let most = 0, from = 0;
  for (const r of [...rows].sort((a, b) => time(a.first_known_at) - time(b.first_known_at))) { const f = factDigest(r); if (first.has(f)) times.push(time(r.first_known_at)); else first.add(f); }
  for (let i = 0; i < times.length; i++) { while (times[i] - times[from] > span) from++; most = Math.max(most, i - from + 1); }
  return most;
}

/**
 * How far sources usually lie apart. Readings are paired by nearest time, within
 * half a tick, because feeds need not read at the same instant. Each upstream
 * counts once: a mirror repeats its upstream and would make the spread too small.
 * A provider that is always off by the same share gets that share as its offset.
 */
function divergence(values, upstreamOf, config, least) {
  const names = Object.keys(values).filter((p) => values[p].length).sort(compare), lead = names.reduce((a, p) => (a === null || values[p].length > values[a].length ? p : a), null), at = {}, devs = {}, rows = [];
  for (const { e } of lead === null ? [] : values[lead]) {
    const found = names.map((p) => {
      const xs = values[p]; let i = at[p] ?? 0;
      while (i + 1 < xs.length && Math.abs(xs[i + 1].e - e) <= Math.abs(xs[i].e - e)) i++;
      at[p] = i;
      return Math.abs(xs[i].e - e) <= config.tick_ms / 2 ? { p, n: xs[i].n } : null;
    }).filter(Boolean);
    const seen = new Set(), reps = found.filter(({ p }) => { const g = upstreamOf(p) ?? `alone:${p}`; return seen.has(g) ? false : seen.add(g); });
    if (reps.length < 2) continue;
    const m = median(reps.map((x) => x.n));
    for (const { p, n } of found) (devs[p] ??= []).push(ppm(n, m, least));
    rows.push(reps.map(({ p, n }) => [p, ppm(n, m, least)]));
  }
  const offsets = {};
  for (const [p, xs] of Object.entries(devs)) {
    const usual = Math.round(median(xs)), rest = spread(xs.map((x) => x - usual), "mad");
    offsets[p] = xs.length >= config.min_history && Math.abs(usual) > Math.max(config.k * rest, 1) && Math.abs(usual) < 500_000 ? usual : 0;
  }
  // Pairs, as in the comparison itself. Against the middle source, that source is always at zero and hides the spread.
  const apart = rows.flatMap((r) => r.flatMap(([p, d], i) => r.slice(i + 1).map(([q, e]) => Math.abs(d - offsets[p] - (e - offsets[q])))));
  return { offsets, divergence_ppm: apart.length >= config.min_history ? Math.ceil(Math.max(config.k * spread(apart, "mad"), config.divergence_floor_ppm)) : null };
}
