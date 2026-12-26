// Deterministic synthetic tapes with labels. Every name, price and hash is
// invented. A draw depends only on (seed, purpose, position), so injecting a
// fault into one provider leaves every other reading unchanged.
import { compare, sha256 } from "../../lib/canonical.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { iso, time } from "./observation.mjs";

export const TICK = 60_000;
const BLOCK = 12_000, NET = "net.synthetic", E8 = 100_000_000n;
const draw = (seed, ...parts) => parseInt(sha256(`${seed}|${parts.join("|")}`).slice(0, 12), 16);
/** Whole number in [lo, hi]. */
export const between = (seed, lo, hi, ...parts) => lo + (draw(seed, ...parts) % (hi - lo + 1));
const hash = (...p) => `0x${sha256(p.join("|")).slice(0, 40)}`;
const text = (n, digits = 8) => { const u = 10n ** BigInt(digits), s = (n < 0n ? -n : n), frac = (s % u).toString().padStart(digits, "0"); return `${n < 0n ? "-" : ""}${s / u}${digits ? `.${frac}` : ""}`; };

export const PROVIDERS = Object.freeze({ "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.d": "up.one" });
const HEADS = Object.freeze({ "node.x": "up.nodes-x", "node.y": "up.nodes-y" });

/**
 * One scenario. `plan` may set: providers, level(i) in ppm on top of the usual
 * path, reading(o, x) returning null, one record or a list, heads(h, x),
 * finals(f, x), extra(x) for further records, noise, calibration (ticks) and labels.
 */
export function world({ seed, start, ticks = 80, calibration = 90, subjects = ["market.one", "market.two"], network = NET, plan = {} }) {
  const t0 = time(start) - calibration * TICK, records = [], total = calibration + ticks, providers = plan.providers ?? PROVIDERS, heads = plan.sources ?? HEADS, quiet = plan.noise === 0;
  const base = 18_000_000 + between(seed, 0, 100_000, "height"), blockAt = (t, fork = "main") => { const n = base + Math.floor((t - t0) / BLOCK); return { number: n, hash: hash(seed, network, n, fork), time: iso(t0 + (n - base) * BLOCK) }; };
  const push = (r, x, fn) => { const out = fn ? fn(r, x) : r; for (const y of Array.isArray(out) ? out : [out]) if (y) records.push(y); };
  for (const [si, subject] of subjects.entries()) {
    let drift = 0; const start_level = BigInt(between(seed, ...(plan.levels ?? [900, 4_000]), "level", subject)) * E8;
    for (let i = 0; i < total; i++) {
      const t = t0 + i * TICK, live = i - calibration;
      drift = quiet ? 0 : Math.trunc((drift * 9) / 10) + between(seed, -150, 150, "path", subject, i);
      const shift = plan.level?.({ i: live, si, subject }) ?? 0;
      for (const [provider, upstream] of Object.entries(providers)) {
        const eps = quiet ? 0 : between(seed, -60, 60, "noise", subject, upstream, i); // mirrors repeat their upstream exactly
        const n = (start_level * BigInt(1_000_000 + drift + eps + shift)) / 1_000_000n, collected = t + between(seed, 2_000, 6_000, "collect", subject, provider, i);
        const o = {
          type: "observation", id: `obs.${subject.split(".")[1]}.${provider.split(".")[1]}.${i}`, network, protocol: "protocol.synthetic", subject, metric: "metric.level", provider, upstream,
          block: blockAt(t), effective_at: iso(t), collected_at: iso(collected), first_known_at: iso(collected + between(seed, 500, 2_000, "index", subject, provider, i)),
          revision: 0, correction_of: null, correction_reason: null, status: "observed", value: text(n), unit: "unit.synthetic", decimals: 8, missing_reason: null,
          completeness: { received: 100, expected: 100 }, schema_revision: "schema.v1", model_revision: null, finality: "observed",
        };
        push(o, { i: live, si, subject, provider, upstream, t, n, blockAt, tickTime: (j) => t0 + (calibration + j) * TICK, level: start_level }, plan.reading);
      }
    }
  }
  for (const [source, upstream] of Object.entries(heads)) for (let i = 0; i < total; i++) {
    const t = t0 + i * TICK, x = { i: i - calibration, source, t, blockAt, tickTime: (j) => t0 + (calibration + j) * TICK }, collected = t + between(seed, 1_000, 4_000, "head", source, i);
    const mark = (event, block) => ({ type: "chain", id: `chain.${source.split(".")[1]}.${event}.${i}`, network, event, source, upstream, basis: "reported", block, ancestor: null, orphaned: [], effective_at: block.time, collected_at: iso(collected), first_known_at: iso(collected + 500) });
    push(mark("head", blockAt(t)), x, plan.heads);
    if (t - t0 >= 80 * BLOCK) push(mark("finalized", blockAt(t0 + Math.floor((t - t0 - 64 * BLOCK) / (32 * BLOCK)) * 32 * BLOCK)), x, plan.finals);
  }
  for (const r of plan.extra?.({ network, seed, blockAt, tickTime: (j) => t0 + (calibration + j) * TICK }) ?? []) records.push(r);
  records.sort((a, b) => time(a.first_known_at) - time(b.first_known_at) || compare(a.id, b.id));
  return {
    network, start, end: iso(time(start) + ticks * TICK), calibration: { from: iso(t0), to: start }, records,
    labels: (plan.labels ?? []).map((l) => ({ ...l, subject: `${network}|${l.subject}|metric.level`, from: iso(time(start) + l.from * TICK), to: iso(time(start) + l.to * TICK) })),
  };
}

const plus = (t, ms) => iso(time(t) + ms);
const move = (o, ms) => ({ ...o, collected_at: plus(o.collected_at, ms), first_known_at: plus(o.first_known_at, ms) });
const signed = (n) => (n < 0n ? `-${text(-n)}` : text(n));
const blank = (o, status, missing_reason) => ({ ...o, status, value: null, missing_reason });
const shifted = (n, ppm) => (n * BigInt(1_000_000 + ppm)) / 1_000_000n;
const fix = (o, n, later_ms, extra = {}) => ({ ...o, id: `${o.id}.r${o.revision + 1}`, revision: o.revision + 1, correction_of: o.id, correction_reason: "reason.restated", value: text(n), first_known_at: plus(o.first_known_at, later_ms), collected_at: plus(o.collected_at, later_ms), ...extra });

/**
 * Families. Each returns a plan for an incident on ticks [s, e). `one` is the
 * first subject; labels say what a careful reader could conclude from the tape,
 * so a cause that cannot be told apart is labelled as an abstention.
 */
export const FAMILIES = Object.freeze({
  quiet: () => ({}),
  provider_outage: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.i >= s && x.i < e ? null : o), labels: both(s, e, "provider_incident", ["outage"]) }),
  partial_outage: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.si === 0 && x.i >= s && x.i < e ? null : o), labels: one(s, e, "provider_incident", ["outage_partial"]) }),
  incomplete_reading: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s && x.i < e ? { ...o, completeness: { received: 61, expected: 100 } } : o), labels: one(s, e, "provider_incident", ["incomplete"]) }),
  rpc_lag: ({ s, e }) => { // a stuck node keeps giving the answer of the block it stopped at
    const held = {};
    return { reading: (o, x) => { if (x.provider !== "feed.b") return o; if (x.i === s - 1) held[x.si] = o; return x.i >= s && x.i < e ? { ...held[x.si], id: o.id, collected_at: o.collected_at, first_known_at: o.first_known_at } : o; }, labels: both(s, e, "provider_incident", ["block_lag"]) };
  },
  delayed_indexing: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.i >= s && x.i < e ? { ...o, first_known_at: plus(o.first_known_at, 9 * TICK) } : o), labels: both(s, e + 9, "provider_incident", ["delayed_indexing", "outage"]) }),
  stale_feed: ({ s, e, seed }) => { let held = {}; const slope = between(seed, 700, 1_200, "slope"); return { level: ({ i, si }) => (si === 0 && i >= s ? Math.min(i - s + 1, e - s) * slope : 0), reading: (o, x) => { if (x.provider !== "feed.b" || x.si !== 0) return o; if (x.i === s - 1) held = o.value; return x.i >= s && x.i < e ? { ...o, value: held } : o; }, labels: one(s, e, "provider_incident", ["stale_feed", "diverging"]) }; },
  missing_observations: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s && x.i < e ? blank(o, "missing", "reason.empty-answer") : o), labels: one(s, e, "provider_incident", ["missing_data"]) }),
  duplicate_records: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.si === 0 && x.i >= s && x.i < e ? [o, { ...move(o, 5_000), id: `${o.id}.again1` }, { ...move(o, 9_000), id: `${o.id}.again2` }] : o), labels: one(s, e, "provider_incident", ["duplicate_delivery"]) }),
  shared_upstream_outage: ({ s, e }) => ({ reading: (o, x) => (x.upstream === "up.one" && x.i >= s && x.i < e ? null : o), labels: both(s, e, "shared_upstream_failure", ["outage"]) }),
  shared_upstream_error: ({ s, e }) => ({ reading: (o, x) => (x.upstream === "up.one" && x.si === 0 && x.i >= s && x.i < e ? { ...o, value: text(shifted(x.n, 25_000)) } : o), labels: one(s, e, "shared_upstream_failure", ["diverging"]) }),
  conflicting_sources: ({ s, e }) => ({ providers: pick("feed.b", "feed.c"), reading: (o, x) => (x.provider === "feed.b" && x.si === 0 && x.i >= s && x.i < e ? { ...o, value: text(shifted(x.n, -30_000)) } : o), labels: one(s, e, "unknown", ["conflicting_sources"]) }),
  outlier_feed: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s && x.i < e ? { ...o, value: text(shifted(x.n, 18_000)) } : o), labels: one(s, e, "provider_incident", ["diverging"]) }),
  market_jump: ({ s, e, seed }) => { const size = between(seed, 6_000, 60_000, "jump") * (draw(seed, "sign") % 2 ? 1 : -1); return { level: ({ i, si }) => (si === 0 && i >= s ? size : 0), labels: one(s, Math.min(e, s + 6), "legitimate_change", ["independent_agreement"]) }; },
  low_activity: ({ s, e }) => ({ reading: (o, x) => (x.si === 0 && x.i >= s && x.i < e ? blank(o, "no_activity", "reason.no-events") : o) }),
  reorganization: ({ s }) => forked(s, "linked", "chain_incident", ["reorganization"]),
  unconfirmed_reorganization: ({ s }) => forked(s, "reported", "insufficient_evidence", ["unconfirmed_reorganization"]),
  finality_stall: ({ s, e }) => ({ finals: (f, x) => (x.i >= s && x.i < e + 12 ? { ...f, block: x.blockAt(x.tickTime(s) - 80 * BLOCK), effective_at: x.blockAt(x.tickTime(s) - 80 * BLOCK).time } : f), labels: both(s, e + 12, "chain_incident", ["finality_stall"]) }),
  chain_halt: ({ s, e }) => { const at = (x) => x.blockAt(x.tickTime(s)); return { reading: (o, x) => (x.i > s && x.i < e ? null : o), heads: (h, x) => (x.i >= s && x.i < e ? { ...h, block: at(x), effective_at: at(x).time } : h), finals: (f, x) => (x.i >= s && x.i < e ? null : f), labels: both(s, e, "chain_incident", ["chain_halt"]) }; },
  halt_with_repeats: ({ s, e }) => { // feeds keep giving the last block's answer while the chain stands still
    const last = {}, stop = (h, x) => (x.i > s && x.i < e ? { ...h, block: x.blockAt(x.tickTime(s)), effective_at: x.blockAt(x.tickTime(s)).time } : h);
    return { heads: stop, finals: (f, x) => (x.i > s && x.i < e ? null : f), labels: both(s, e, "chain_incident", ["chain_halt"]),
      reading: (o, x) => { const k = `${x.si}|${x.provider}`; if (x.i === s) last[k] = o; return x.i > s && x.i < e ? { ...last[k], id: o.id, collected_at: o.collected_at, first_known_at: o.first_known_at } : o; } };
  },
  new_model_beside_outlier: ({ s, e }) => ({ // a provider with a new model has no vote on who else is wrong
    providers: { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.e": "up.four" },
    reading: (o, x) => { const m = { ...o, model_revision: x.provider === "feed.c" && x.i >= -20 ? "model.v2" : "model.v1" }; if (x.si !== 0 || x.i < 0) return m; return x.provider === "feed.c" ? { ...m, model_revision: "model.v3", value: text(shifted(x.n, 21_000)) } : x.provider === "feed.b" && x.i >= s && x.i < e ? { ...m, value: text(shifted(x.n, -40_000)) } : m; },
    labels: [...one(0, s, "model_revision", ["model_revision"]), ...one(s, e, "provider_incident", ["diverging"]), ...one(e, 80, "model_revision", ["model_revision"])],
  }),
  slow_blocks: () => { // one block every four ticks, so most answers are repeats, also in calibration
    const last = {}, start = (i) => i - (((i % 4) + 4) % 4), at = (x) => x.blockAt(x.tickTime(start(x.i)));
    return { calibration: 240, heads: (h, x) => ({ ...h, block: at(x), effective_at: at(x).time }), finals: () => null,
      reading: (o, x) => { const k = `${x.si}|${x.provider}`; if (x.i === start(x.i) || !last[k]) last[k] = o; return { ...last[k], id: o.id, collected_at: o.collected_at, first_known_at: o.first_known_at }; } };
  },
  outlier_near_zero: ({ s, e }) => ({ reading: (o, x) => { if (x.si !== 0) return o; const n = x.n - x.level + (x.provider === "feed.c" && x.i >= s && x.i < e ? x.level / 250n : 0n); return { ...o, value: signed(n), status: n === 0n ? "observed_zero" : "observed" }; }, labels: one(s, e, "provider_incident", ["diverging"]) }),
  two_wrong_come_back: ({ s, e }) => ({ // both sides count two sources; only the wrong ones moved
    providers: { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three", "feed.e": "up.four" },
    reading: (o, x) => (x.si === 0 && ["feed.c", "feed.e"].includes(x.provider) && x.i >= s && x.i < e ? { ...o, value: text(shifted(x.n, 30_000)) } : o), labels: one(s, e, "unknown", ["conflicting_sources"]),
  }),
  near_zero: () => ({ reading: (o, x) => (x.si === 0 ? { ...o, value: signed(x.n - x.level), status: x.n === x.level ? "observed_zero" : "observed" } : o) }),
  schema_migration: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.i >= s && x.i < e ? { ...o, schema_revision: "schema.v2", value: text(x.n * 1_000n) } : o), labels: both(s, e, "provider_incident", ["schema_change"]) }),
  late_correction: ({ s }) => ({ reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s - 5 && x.i < s - 2 ? [o, fix(o, shifted(x.n, 12_000), (s - x.i) * TICK)] : o), labels: one(s, s + 9, "provider_incident", ["historical_correction"]) }),
  corrected_jump: ({ s }) => ({ // every source reports a jump and later restates it away
    reading: (o, x) => (x.si === 0 && x.i >= s && x.i < s + 4 ? [{ ...o, value: text(shifted(x.n, 30_000)) }, fix(o, x.n, (s + 7 - x.i) * TICK)] : o),
    labels: one(s, s + 4, "legitimate_change", ["independent_agreement"], { corrected_at: s + 7, corrected: "none" }),
  }),
  model_revision: ({ s }) => ({
    reading: (o, x) => {
      const m = { ...o, model_revision: "model.v1" }; if (x.si !== 0) return m;
      if (x.provider === "feed.b" && x.i >= s) return { ...m, model_revision: "model.v2", value: text(shifted(x.n, 9_000)) };
      return x.provider === "feed.b" && x.i === s - 1 ? [m, fix(m, shifted(x.n, 9_000), TICK, { model_revision: "model.v2" })] : m;
    }, labels: one(s, 80, "model_revision", ["model_revision"]),
  }),
  timestamp_error: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.si === 0 && x.i >= s && x.i < e ? { ...o, effective_at: plus(o.effective_at, 3_600_000) } : o), labels: one(s, e, "provider_incident", ["timestamp_error"]) }),
  precision_change: ({ s, e }) => ({ levels: [20, 90], reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s && x.i < e ? { ...o, decimals: 0, value: text(x.n / E8, 0) } : o), labels: one(s, e, "provider_incident", ["precision_change"]) }),
  harmless_format_change: ({ s }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.i >= s ? { ...o, schema_revision: "schema.v2" } : x.provider === "feed.c" && x.i >= s + 5 ? { ...o, decimals: 4, value: text(x.n / 10_000n, 4) } : o) }),
  unit_change: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s && x.i < e ? { ...o, unit: "unit.other" } : o), labels: one(s, e, "provider_incident", ["unit_change"]) }),
  missing_metadata: ({ s, e }) => ({ reading: (o, x) => (x.si === 0 && x.i >= s && x.i < e ? { ...o, protocol: null } : o), labels: one(s, e, "insufficient_evidence", ["missing_metadata"]) }),
  recovery: ({ s, e }) => ({ reading: (o, x) => (x.provider === "feed.b" && x.i >= s && x.i < e ? { ...o, collected_at: iso(x.tickTime(e) + 2_000), first_known_at: iso(x.tickTime(e) + 3_000) } : o), labels: both(s, e, "provider_incident", ["outage", "source_delay"]) }),
  mirrored_jump: ({ s, e }) => ({ providers: pick("feed.a", "feed.d"), level: ({ i, si }) => (si === 0 && i >= s ? 30_000 : 0), labels: one(s, Math.min(e, s + 6), "insufficient_evidence", ["dependent_observations"]) }),
  zero_dispersion: ({ s, e }) => ({ noise: 0, level: ({ i, si }) => (si === 0 && i >= s ? 10_000 : 0), labels: one(s, Math.min(e, s + 6), "legitimate_change", ["independent_agreement"]) }),
  // Added after the fourth set was scored, for conditions it had shown to be weak.
  irregular_source: ({ seed }) => ({ calibration: 240, reading: irregular(seed) }), // one feed reads after random waits, in calibration too
  irregular_source_stops: ({ s, seed }) => ({ calibration: 240, reading: (o, x) => (x.provider === "feed.b" && x.i >= s ? null : irregular(seed)(o, x)), labels: both(s + 12, 80, "provider_incident", ["outage", "outage_partial"]) }),
  known_outage_then_outage: ({ s, e }) => ({ calibration: 240, reading: (o, x) => (x.provider === "feed.b" && ((x.i >= -120 && x.i < -95) || (x.i >= s && x.i < e)) ? null : o), labels: both(s, e, "provider_incident", ["outage"]) }),
  irregular_blocks: ({ seed }) => ({ calibration: 240, ...paced((i) => between(seed, 0, 5, "block", i) === 0) }), // blocks come at random, six ticks apart on average
  slow_blocks_old_answer: ({ s, e }) => ({ // a node that stays two and more blocks behind on a chain with one block every four ticks
    calibration: 240, ...paced((i) => i % 4 === 0, (x) => (x.provider === "feed.b" && x.i >= s && x.i < e ? Math.floor((x.i - s) / 4) + 1 : 0)), labels: both(Math.ceil((s + 1) / 4) * 4, e, "provider_incident", ["block_lag"]),
  }),
  sparse_source_wrong: ({ s }) => ({ calibration: 300, reading: (o, x) => (x.provider !== "feed.c" ? o : ((x.i % 5) + 5) % 5 ? null : x.si === 0 && x.i >= s ? { ...o, value: text(shifted(x.n, 25_000)) } : o), labels: one(Math.ceil(s / 5) * 5, 80, "provider_incident", ["diverging"]) }),
  late_batch_correction: ({ s }) => ({ // one source is wrong for a while and restates all of it at once, much later
    reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= s && x.i < s + 12 ? [{ ...o, value: text(shifted(x.n, 14_000)) }, fix(o, x.n, (s + 36 - x.i) * TICK)] : o),
    labels: one(s, s + 12, "provider_incident", ["diverging"], { corrected_at: s + 36, corrected: "none" }),
  }),
  spread_grows: ({ s, seed }) => ({ level: ({ i, si }) => (si === 0 && i >= s ? between(seed, -2_500, 2_500, "wide", i) : 0), labels: one(s, 80, "legitimate_change", ["independent_agreement"]) }), // calmer in calibration than after it, and all sources agree
  sparse_history: () => ({ calibration: 20, labels: both(1, 80, "insufficient_evidence", ["insufficient_history"]) }),
  all_sources_failed: ({ s, e }) => ({ reading: (o, x) => (x.i >= s && x.i < e ? null : o), labels: both(s, e, "unknown", ["all_sources_failed"]) }),
  dark: ({ s, e }) => ({ reading: (o, x) => (x.i >= s && x.i < e ? null : o), heads: (h, x) => (x.i >= s && x.i < e ? null : h), finals: (h, x) => (x.i >= s && x.i < e ? null : h), labels: both(s, e, "insufficient_evidence", ["no_independent_contrast"]) }),
});
/** One feed that skips readings after random waits: mostly short, now and then long. */
const irregular = (seed) => (o, x) => {
  if (x.provider !== "feed.b") return o;
  const slot = Math.floor((x.i + 1_000) / 12), wait = between(seed, 0, 5, "wait", slot) ? between(seed, 0, 3, "short", slot) : between(seed, 8, 11, "long", slot);
  return (x.i + 1_000) % 12 < wait ? null : o;
};
/** Blocks only at the ticks where `fresh(i)`. Every feed repeats the newest block's answer; `behind(x)` holds one back by whole blocks. */
function paced(fresh, behind = () => 0) {
  const kept = {}, back = (i) => { while (!fresh(i) && i > -10_000) i--; return i; };
  const mine = (x, n = 0) => { let i = back(x.i); while (n-- > 0) i = back(i - 1); return i; }, number = (i) => { let n = 1_000_000; for (let j = -300; j <= i; j++) if (fresh(j)) n++; return n; }, at = (x, i) => { const t = x.tickTime(i); return { ...x.blockAt(t), number: number(i), time: iso(t) }; };
  return {
    heads: (h, x) => { const b = at(x, back(x.i)); return { ...h, block: b, effective_at: b.time }; }, finals: () => null,
    reading: (o, x) => { const k = `${x.si}|${x.provider}`; (kept[k] ??= new Map()).set(x.i, o); const i = mine(x, behind(x)), old = kept[k].get(i) ?? o; return { ...old, block: at(x, i), id: o.id, collected_at: o.collected_at, first_known_at: o.first_known_at }; },
  };
}
function one(from, to, category, causes, more = {}) { return [{ subject: "market.one", from, to, category, causes, ...more }]; }
function both(from, to, category, causes) { return ["market.one", "market.two"].map((subject) => ({ subject, from, to, category, causes })); }
function pick(...names) { return Object.fromEntries(names.map((n) => [n, PROVIDERS[n]])); }
function forked(s, basis, category, causes) {
  const hit = (x) => x.i >= s - 2 && x.i < s;
  return {
    reading: (o, x) => (hit(x) ? [o, fix(o, x.n, (s - x.i) * TICK + 10_000, { block: x.blockAt(x.t, "fork"), correction_reason: "reason.reorganization" })] : o),
    extra: ({ network, blockAt, tickTime }) => {
      const first = blockAt(tickTime(s - 2)).number, last = blockAt(tickTime(s) - BLOCK), at = tickTime(s) + 1_000, orphaned = [];
      for (let t = tickTime(s - 2); t < tickTime(s); t += BLOCK) orphaned.push(blockAt(t).hash);
      return [{ type: "chain", id: "chain.x.reorg.1", network, event: "reorg", source: "node.x", upstream: "up.nodes-x", basis, block: { ...last, hash: blockAt(tickTime(s) - BLOCK, "fork").hash }, ancestor: first - 1, orphaned, effective_at: iso(at), collected_at: iso(at + 500), first_known_at: iso(at + 1_000) }];
    }, labels: both(s, s + 9, category, causes),
  };
}

export function scenario({ family, seed, start }) {
  if (!Object.hasOwn(FAMILIES, family)) throw new DsiError("usage", "unknown_family");
  const s = between(seed, 20, 34, "from"), e = s + between(seed, 14, 26, "length"), plan = FAMILIES[family]({ s, e, seed });
  return { schema: "dsi.anomaly-scenario/1", family, seed, ...world({ seed, start, plan, calibration: plan.calibration }) };
}
