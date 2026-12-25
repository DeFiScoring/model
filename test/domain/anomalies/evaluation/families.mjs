// Frozen evaluation tapes. Written without sight of the classifier; see README.md.
// Every name, price and hash is invented. Ticks are counted from the start of the scenario.
import { compare } from "../../../../src/lib/canonical.mjs";
import { DsiError } from "../../../../src/lib/errors.mjs";
import { iso, time } from "../../../../src/domain/anomalies/observation.mjs";
import { between, TICK, world } from "../../../../src/domain/anomalies/synthetic.mjs";

const ONE = "market.one", TWO = "market.two", SLOT = 12_000, CALIBRATION = 90, TICKS = 90;
const TRIO = { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three" };
const QUARTET = { ...TRIO, "feed.e": "up.four" };
const NODES = { "node.x": "up.nodes-x", "node.y": "up.nodes-y" };

const text = (n) => `${n / 100_000_000n}.${(n % 100_000_000n).toString().padStart(8, "0")}`;
const scaled = (n, ppm) => (n * BigInt(1_000_000 + ppm)) / 1_000_000n;
const put = (o, n) => ({ ...o, value: text(n) });
const blank = (o, status, missing_reason) => ({ ...o, status, value: null, missing_reason });
const known = (o, ms, wait = 1_000) => ({ ...o, collected_at: iso(ms), first_known_at: iso(ms + wait) });
const trim = (o, decimals) => ({ ...o, decimals, value: o.value.slice(0, o.value.indexOf(".") + 1 + decimals) });
const during = (i, s, e) => i >= s && i < e;
const label = (subject, from, to, category, causes, more = {}) => ({ subject, from, to, category, causes, ...more });
const both = (...rest) => [ONE, TWO].map((subject) => label(subject, ...rest));
/** Apply `change` to one provider while the fault lasts, on one subject or on all. */
const fault = (provider, s, e, change, subject = null) => (o, x) => (x.provider === provider && during(x.i, s, e) && (subject === null || x.subject === subject) ? change(o, x) : o);
const correct = (o, n, at, reason, more = {}) => known({ ...put(o, n), ...more, id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: reason }, at);

/** Remembers every reading of the tape, so that a later reading can repeat an older one. */
function memory() {
  const seen = new Map(), key = (x, i) => `${x.subject}|${x.provider}|${i}`;
  return { save: (o, x) => seen.set(key(x, x.i), o), at: (x, i) => seen.get(key(x, i)) };
}
/** The reading of an older tick, delivered now under the current ID. */
const older = (o, past) => ({ ...o, value: past.value, block: past.block, effective_at: past.effective_at });

function reorg(x, { source, basis, at, depth }) {
  const top = x.tickTime(at), orphaned = Array.from({ length: depth }, (_, k) => x.blockAt(top - (depth - k) * SLOT, "old").hash), block = x.blockAt(top);
  return { type: "chain", id: `chain.${source.split(".")[1]}.reorg.${at}`, network: x.network, event: "reorg", source, upstream: NODES[source], basis, block, ancestor: x.blockAt(top - (depth + 1) * SLOT).number, orphaned, effective_at: block.time, collected_at: iso(top + 4_000), first_known_at: iso(top + 5_000) };
}
const epoch = (i) => Math.floor(((i + CALIBRATION) * 5 - 64) / 32);

export const EVALUATION = Object.freeze({
  // One provider is at fault.
  silent_provider: ({ s, e }) => ({ reading: fault("feed.c", s, e, () => null), labels: both(s, e, "provider_incident", ["outage"]) }),
  thin_provider: ({ s, e, r }) => ({
    reading: fault("feed.b", s, e, (o, x) => ((x.i - s) % 3 === 1 && x.i !== e - 1 ? null : { ...o, completeness: { received: r(20, 55, "part", x.i), expected: 100 } }), TWO),
    labels: [label(TWO, s, e, "provider_incident", ["partial_outage"])],
  }),
  growing_block_lag: ({ s, e }) => {
    const past = memory();
    return { reading: (o, x) => { past.save(o, x); return x.provider === "feed.c" && during(x.i, s, e) ? older(o, past.at(x, x.i - Math.min(14, 3 + Math.floor((x.i - s) / 2)))) : o; }, labels: both(s, e, "provider_incident", ["rpc_lag"]) };
  },
  late_index: ({ s, e, r }) => ({
    reading: fault("feed.b", s, e, (o, x) => ({ ...o, first_known_at: iso(time(o.first_known_at) + r(240, 540, "late", x.i) * 1_000) })),
    labels: both(s, e, "provider_incident", ["delayed_indexing"]),
  }),
  stuck_value_fresh_stamp: ({ s }) => {
    const past = memory(), e = s + 24;
    return {
      level: ({ i, subject }) => (subject === ONE ? 120 * Math.max(0, Math.min(i, e) - s) : 0),
      reading: (o, x) => { past.save(o, x); return x.provider === "feed.b" && x.subject === ONE && during(x.i, s, e) ? { ...o, value: past.at(x, s - 1).value } : o; },
      labels: [label(ONE, s, e, "provider_incident", ["stale_feed"])],
    };
  },
  sporadic_missing_rows: ({ s, e }) => ({
    reading: fault("feed.c", s, e, (o, x) => ((x.i - s) % 4 === 2 && x.i !== e - 1 ? o : blank(o, "missing", "row_not_found")), ONE),
    labels: [label(ONE, s, e, "provider_incident", ["missing_observations"])],
  }),
  repeated_rows: ({ s, e, r }) => ({
    reading: fault("feed.b", s, e, (o, x) => [o, ...Array.from({ length: r(1, 3, "copies", x.subject, x.i) }, (_, k) => known({ ...o, id: `${o.id}.copy${k + 1}` }, time(o.first_known_at) + (k + 1) * 9_000))]),
    labels: both(s, e, "provider_incident", ["duplicate_records"]),
  }),
  schema_rescaled: ({ s, e }) => ({
    reading: fault("feed.b", s, e, (o, x) => ({ ...put(o, x.n * 1_000n), schema_revision: "schema.v2" })),
    labels: both(s, e, "provider_incident", ["schema_migration"]),
  }),
  clock_ahead: ({ s, e }) => ({
    reading: fault("feed.c", s, e, (o) => ({ ...o, effective_at: iso(time(o.effective_at) + 120 * TICK) })),
    labels: both(s, e, "provider_incident", ["timestamp_error"]),
  }),
  corrected_history: ({ s, r }) => {
    const e = s + r(8, 14, "wrong"), fixed_at = e + r(8, 14, "fix"), off = r(7_000, 16_000, "off");
    return {
      reading: fault("feed.b", s, e, (o, x) => [put(o, scaled(x.n, off)), correct(o, x.n, x.tickTime(fixed_at) + 3_000 + (x.i - s) * 200, "source_restatement")], TWO),
      labels: [label(TWO, s, e, "provider_incident", ["wrong_value"], { corrected_at: fixed_at, corrected: "none" })],
    };
  },
  outage_then_backfill: ({ s, e }) => ({
    reading: fault("feed.b", s, e, (o, x) => known(o, x.tickTime(e + 2) + 5_000 + (x.i - s) * 400)),
    labels: both(s, e, "provider_incident", ["outage", "backfill"]),
  }),
  two_providers_fail: ({ s, e }) => {
    const silent = fault("feed.b", s, e, () => null), wrong = fault("feed.c", s + 4, e + 3, (o, x) => put(o, scaled(x.n, 40_000)));
    return { providers: QUARTET, reading: (o, x) => { const y = silent(o, x); return y && wrong(y, x); }, labels: both(s, e + 3, "provider_incident", ["outage", "wrong_value"]) };
  },
  jump_inside_outage: ({ s, e }) => ({
    level: ({ i }) => (i >= s + 6 ? 40_000 : 0), reading: fault("feed.c", s, e, (o) => blank(o, "unavailable", "endpoint_down")),
    labels: both(s, e, "provider_incident", ["outage", "market_move"]),
  }),

  // One upstream is at fault behind several providers.
  three_mirrors_jump: ({ s, e, r }) => {
    const size = r(20_000, 60_000, "size");
    return {
      providers: { ...TRIO, "feed.d": "up.one", "feed.e": "up.one" },
      reading: (o, x) => (x.upstream === "up.one" && x.subject === ONE && during(x.i, s, e) ? put(o, scaled(x.n, size)) : o),
      labels: [label(ONE, s, e, "shared_upstream_failure", ["shared_upstream"])],
    };
  },
  claimed_new_upstream: ({ s, e }) => ({
    reading: (o, x) => {
      if (x.upstream !== "up.one" || !during(x.i, s, e)) return o;
      return { ...put(o, scaled(x.n, -30_000)), upstream: x.provider === "feed.d" ? "up.four" : o.upstream };
    },
    labels: both(s, e, "shared_upstream_failure", ["shared_upstream", "lineage_claim"]),
  }),

  // The market moved, and independent sources agree.
  market_drop: ({ s, r }) => {
    const size = -r(35_000, 80_000, "size");
    return { providers: TRIO, level: ({ i, subject }) => (subject === TWO && i >= s ? size : 0), labels: [label(TWO, s, s + 6, "legitimate_change", ["market_move"])] };
  },
  staggered_jump: ({ s }) => {
    const arrives = { "feed.a": s, "feed.b": s + 1, "feed.c": s + 3 };
    return {
      providers: TRIO, reading: (o, x) => (x.subject === ONE && x.i >= arrives[x.provider] ? put(o, scaled(x.n, 28_000)) : o),
      labels: [label(ONE, s, s + 3, "provider_incident", ["uneven_arrival"], { accept: ["legitimate_change"] }), label(ONE, s + 3, s + 6, "legitimate_change", ["market_move"])],
    };
  },
  flash_crash: ({ s }) => ({
    level: ({ i }) => (during(i, s, s + 3) ? [-60_000, -45_000, -20_000][i - s] : 0),
    labels: both(s, s + 4, "legitimate_change", ["flash_crash"]),
  }),
  volatility_regime: ({ s, r }) => {
    const e = s + 14;
    return {
      level: ({ i, subject }) => (subject === ONE && during(i, s, e) ? (i % 2 ? 1 : -1) * r(4_000, 11_000, "swing", i) : 0),
      labels: [label(ONE, s, e + 1, "legitimate_change", ["volatility"])],
    };
  },

  // The network itself.
  reorg_two_reports: ({ s, r }) => {
    const depth = r(2, 4, "depth"), old = (i) => during(i, s - depth, s);
    return {
      reading: (o, x) => (old(x.i) ? [{ ...o, block: x.blockAt(x.t, "old") }, correct(o, x.n, x.tickTime(s + 1) + 3_000, "reorg")] : o),
      heads: (h, x) => (old(x.i) ? { ...h, block: x.blockAt(x.t, "old") } : h),
      extra: (x) => Object.keys(NODES).map((source) => reorg(x, { source, basis: "reported", at: s, depth: depth * 5 })),
      labels: both(s, s + 3, "chain_incident", ["reorg"]),
    };
  },
  reorg_between_readings: ({ s }) => ({
    extra: (x) => [reorg(x, { source: "node.y", basis: "linked", at: s, depth: 2 })],
    labels: both(s, s + 3, "chain_incident", ["reorg"], { accept: ["none"] }),
  }),
  reorg_one_report: ({ s }) => ({
    extra: (x) => [reorg(x, { source: "node.x", basis: "reported", at: s, depth: 8 })],
    labels: both(s, s + 3, "insufficient_evidence", ["reorg_unconfirmed"]),
  }),
  finality_stall: ({ s }) => {
    const e = s + 32, last = memory(); let from = s; while (epoch(from) === epoch(s - 1)) from++;
    const named = (x) => ({ subject: "final", provider: x.source });
    return {
      finals: (f, x) => { last.save(f, { ...named(x), i: x.i }); if (!during(x.i, s, e)) return f; const { block, effective_at } = last.at(named(x), s - 1); return { ...f, block, effective_at }; },
      labels: both(from, e, "chain_incident", ["finality_stall"]),
    };
  },
  other_network_halts: ({ s, e }) => {
    const past = memory(), frozen = new Map();
    const stop = (h, x) => { const key = `${x.source}|${h.event}`; if (x.i < s) frozen.set(key, h); if (!during(x.i, s, e)) return h; const { block, effective_at } = frozen.get(key); return { ...h, block, effective_at }; };
    return {
      providers: TRIO, subjects: [ONE], labels: [],
      second: {
        network: "net.second", subjects: ["market.far"],
        plan: {
          providers: TRIO, sources: { "node.p": "up.nodes-p", "node.q": "up.nodes-q" }, heads: stop, finals: stop,
          reading: (o, x) => { past.save(o, x); return during(x.i, s, e) ? older(o, past.at(x, s - 1)) : o; },
          labels: [label("market.far", s, e, "chain_incident", ["halt"])],
        },
      },
    };
  },

  // The model that computes the value changed.
  model_restated: ({ s, r }) => {
    const size = r(25_000, 50_000, "size");
    return {
      reading: (o, x) => {
        const v1 = { ...o, model_revision: "model.v1" };
        if (x.subject !== ONE || x.i < s - 6) return v1;
        const n = scaled(x.n, size), model_revision = "model.v2";
        return x.i >= s ? { ...put(o, n), model_revision } : [v1, correct(o, n, x.tickTime(s) + 2_000, "model_restatement", { model_revision })];
      },
      labels: [label(ONE, s, s + 6, "model_revision", ["model_revision"])],
    };
  },

  // The tape does not settle the cause.
  every_feed_dark: ({ s, r }) => {
    const e = s + r(7, 13, "dark");
    return { providers: TRIO, reading: (o, x) => (during(x.i, s, e) ? null : o), labels: both(s, e, "insufficient_evidence", ["no_source_left"]) };
  },
  three_way_split: ({ s, e }) => {
    const off = { "feed.a": 26_000, "feed.b": 0, "feed.c": -21_000 };
    return { providers: TRIO, reading: (o, x) => (x.subject === TWO && during(x.i, s, e) ? put(o, scaled(x.n, off[x.provider])) : o), labels: [label(TWO, s, e, "unknown", ["conflict"])] };
  },
  unknown_lineage_votes: ({ s, e }) => ({
    providers: { "feed.a": "up.one", "feed.b": "up.two", "feed.m": null, "feed.n": null },
    reading: (o, x) => (x.provider !== "feed.b" && x.subject === ONE && during(x.i, s, e) ? put(o, scaled(x.n, 33_000)) : o),
    labels: [label(ONE, s, e, "unknown", ["conflict", "unknown_upstream"], { accept: ["insufficient_evidence"] })],
  }),
  protocol_identity_lost: ({ s, e }) => ({
    reading: (o, x) => (x.subject === ONE && during(x.i, s, e) ? { ...o, protocol: null } : o),
    labels: [label(ONE, s, e, "insufficient_evidence", ["missing_protocol"])],
  }),

  // Quiet tapes: nothing needs an explanation.
  quiet_no_activity: ({ s, r }) => ({
    reading: (o, x) => (x.subject === TWO && during(x.i, s, s + 30) && r(0, 9, "idle", x.i) < 7 ? blank(o, "no_activity", "no_trades") : o), labels: [],
  }),
  quiet_format_change: ({ s }) => ({
    reading: (o, x) => {
      if (x.provider === "feed.b" && x.i >= s) return { ...trim(o, 3), schema_revision: "schema.v2" };
      return x.provider === "feed.c" && x.i >= s + 7 ? trim(o, 2) : o;
    },
    labels: [],
  }),
  quiet_rough_noise: ({ r }) => ({
    providers: TRIO,
    reading: (o, x) => {
      if (x.subject === ONE) return put(o, scaled(x.n, r(-600, 600, "rough", x.upstream, x.i)));
      const hit = r(0, 99, "tail", x.i) < 12 && Object.keys(TRIO)[r(0, 2, "who", x.i)] === x.provider;
      return hit ? put(o, scaled(x.n, (r(0, 1, "sign", x.i) ? 1 : -1) * r(1_600, 2_400, "blip", x.i))) : o;
    },
    labels: [],
  }),
  quiet_slow_and_small: ({ s }) => ({
    level: ({ i, subject }) => (subject === ONE ? 45 * Math.max(0, i) : i >= s ? 900 : 0),
    reading: fault("feed.c", s + 15, s + 35, (o, x) => put(o, scaled(x.n, -1_100)), TWO), labels: [],
  }),
  quiet_one_node_silent: ({ s, e }) => {
    const silent = (h, x) => (x.source === "node.x" && during(x.i, s, e) ? null : h);
    return { heads: silent, finals: silent, labels: [] };
  },
});

export function evaluationScenario({ family, seed }) {
  if (!Object.hasOwn(EVALUATION, family)) throw new DsiError("usage", "unknown_family");
  const key = `evaluation.${family}.${seed}`, r = (lo, hi, ...tag) => between(key, lo, hi, "plan", ...tag);
  const s = r(12, 46, "onset"), e = s + r(12, 31, "length"), start = iso(time("2026-04-02T00:00:00Z") + r(0, 88 * 1_440 - 1, "start") * TICK);
  const { second, ...plan } = EVALUATION[family]({ s, e, r });
  const build = ({ plan: p, ...more }) => world({ seed: key, start, ticks: TICKS, calibration: CALIBRATION, ...more, plan: p });
  const out = build({ plan, ...(plan.subjects && { subjects: plan.subjects }) });
  if (second) {
    const far = build(second);
    out.records = [...out.records, ...far.records].sort((a, b) => time(a.first_known_at) - time(b.first_known_at) || compare(a.id, b.id));
    out.labels = [...out.labels, ...far.labels];
  }
  return { schema: "dsi.anomaly-scenario/1", family, seed, ...out };
}

export const CASES = Object.freeze(Object.keys(EVALUATION).flatMap((family) => [4101, 4202, 4303, 4404, 4505].map((seed) => Object.freeze({ family, seed }))));
