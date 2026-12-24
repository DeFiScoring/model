// Second frozen evaluation set. Written without sight of the classifier; see README.md.
// Every name, price and hash is invented. Ticks are counted from the start of the scenario.
// The helpers repeat a few from families.mjs, because that file is frozen byte for byte.
import { compare } from "../../../../src/lib/canonical.mjs";
import { DsiError } from "../../../../src/lib/errors.mjs";
import { iso, time } from "../../../../src/domain/anomalies/observation.mjs";
import { between, TICK, world } from "../../../../src/domain/anomalies/synthetic.mjs";

const ONE = "market.one", TWO = "market.two", FAR = "market.far", SLOT = 12_000, TICKS = 90, UNIT = 100_000_000n;
const DUO = { "feed.a": "up.one", "feed.b": "up.two" }, TRIO = { ...DUO, "feed.c": "up.three" }, QUARTET = { ...TRIO, "feed.e": "up.four" };
const NODES = { "node.x": "up.nodes-x", "node.y": "up.nodes-y", "node.z": "up.nodes-z" }, FAR_NODES = { "node.p": "up.nodes-p", "node.q": "up.nodes-q" };

const size = (n) => (n < 0n ? -n : n);
const put = (o, n) => ({ ...o, status: n === 0n ? "observed_zero" : "observed", value: `${n < 0n ? "-" : ""}${size(n) / UNIT}.${(size(n) % UNIT).toString().padStart(8, "0")}` });
const scaled = (n, ppm) => (n * BigInt(1_000_000 + ppm)) / 1_000_000n;
const blank = (o, status, missing_reason) => ({ ...o, status, value: null, missing_reason });
const during = (i, s, e) => i >= s && i < e;
const label = (subject, from, to, category, causes, more = {}) => ({ subject, from, to, category, causes, ...more });
const both = (...rest) => [ONE, TWO].map((subject) => label(subject, ...rest));
const restate = (o, base, revision, n, ms) => ({ ...put(o, n), id: `${base.id}.r${revision}`, revision, correction_of: revision === 1 ? base.id : `${base.id}.r${revision - 1}`, correction_reason: "source_restatement", collected_at: iso(ms), first_known_at: iso(ms + 900) });
const every = (n) => (o, x) => (x.i % n === 0 ? o : null);

/** A reorganization that is known a few seconds after tick `at` and removes the `depth` blocks before that tick. */
function reorg(x, { source, basis, at, depth }) {
  const top = x.tickTime(at), orphaned = Array.from({ length: depth }, (_, k) => x.blockAt(top - (depth - k) * SLOT, "old").hash), block = x.blockAt(top);
  return { type: "chain", id: `chain.${source.split(".")[1]}.reorg.${at}`, network: x.network, event: "reorg", source, upstream: NODES[source], basis, block, ancestor: x.blockAt(top - (depth + 1) * SLOT).number, orphaned, effective_at: block.time, collected_at: iso(top + 3_000), first_known_at: iso(top + 4_500) };
}
/** Head or finalized marks that stop at tick s. */
function stop(s, e, only = null) {
  const last = new Map();
  return (h, x) => {
    if (only !== null && x.source !== only) return h;
    const key = `${x.source}|${h.event}`;
    if (x.i < s) last.set(key, h);
    return during(x.i, s, e) && last.has(key) ? { ...h, block: last.get(key).block, effective_at: last.get(key).effective_at } : h;
  };
}

export const CONFIRMATION = Object.freeze({
  // One provider is at fault.
  correction_corrected: ({ s, r }) => {
    const e = s + r(9, 15, "wrong"), first = e + r(5, 8, "first"), second = first + r(5, 8, "second"), off = r(9_000, 18_000, "off");
    return {
      providers: TRIO,
      reading: (o, x) => (x.provider === "feed.c" && x.subject === ONE && during(x.i, s, e)
        ? [put(o, scaled(x.n, -off)), restate(o, o, 1, scaled(x.n, off), x.tickTime(first) + 2_000 + (x.i - s) * 150), restate(o, o, 2, x.n, x.tickTime(second) + 2_000 + (x.i - s) * 150)] : o),
      labels: [label(ONE, s, e, "provider_incident", ["wrong_value"], { corrected_at: second, corrected: "none" })],
    };
  },
  negative_levels: ({ s, e }) => ({
    providers: QUARTET, level: ({ i, subject }) => (subject === TWO && i >= s ? 45_000 : 0),
    reading: (o, x) => put(o, x.provider === "feed.e" && x.subject === ONE && during(x.i, s, e) ? x.n : -x.n),
    labels: [label(ONE, s, e, "provider_incident", ["sign_lost"]), label(TWO, s, s + 6, "legitimate_change", ["market_move"])],
  }),
  slow_provider_stops: ({ s, r }) => {
    const from = Math.ceil(s / 3) * 3, to = from + 3 * r(5, 9, "updates");
    return { calibration: 150, providers: TRIO, reading: (o, x) => (x.provider !== "feed.c" ? o : during(x.i, from, to) ? null : every(3)(o, x)), labels: both(from, to, "provider_incident", ["outage"]) };
  },
  silent_among_idle: ({ s, e }) => ({
    providers: QUARTET,
    reading: (o, x) => {
      if (x.subject !== TWO || !during(x.i, s - 8, e + 6)) return o;
      return x.provider === "feed.b" && during(x.i, s, e) ? null : blank(o, "no_activity", "no_trades");
    },
    labels: [label(TWO, s, e, "provider_incident", ["outage"])],
  }),
  whole_number_rounding: ({ s, e }) => ({
    reading: (o, x) => {
      const n = x.subject === ONE ? x.n / 10n : x.n;
      return x.provider === "feed.b" && x.subject === ONE && during(x.i, s, e) ? { ...o, value: `${(n + UNIT / 2n) / UNIT}`, decimals: 0 } : put(o, n);
    },
    labels: [label(ONE, s, e, "provider_incident", ["precision"])],
  }),
  migrated_pair_unconfirmed: ({ s, e }) => ({
    providers: TRIO,
    reading: (o, x) => (x.provider !== "feed.a" && during(x.i, s, e) ? { ...put(o, scaled(x.n, 24_000)), schema_revision: "schema.v2" } : o),
    labels: both(s, e, "provider_incident", ["schema_migration"]),
  }),

  // One upstream is at fault behind several providers.
  creeping_mirrors: ({ s, e, r }) => {
    const slope = r(300, 500, "slope");
    return {
      reading: (o, x) => (x.upstream === "up.one" && x.subject === TWO && during(x.i, s, e) ? put(o, scaled(x.n, slope * (x.i - s + 1))) : o),
      labels: [label(TWO, s + Math.ceil(1_500 / slope) - 1, e, "shared_upstream_failure", ["shared_upstream"])],
    };
  },
  one_upstream_two_networks: ({ s, e }) => {
    const down = (o, x) => (x.upstream === "up.one" && during(x.i, s, e) ? blank(o, "unavailable", "upstream_down") : o);
    return {
      subjects: [ONE], reading: down, labels: [label(ONE, s, e, "shared_upstream_failure", ["shared_upstream", "outage"])],
      second: { network: "net.second", subjects: [FAR], plan: { providers: TRIO, sources: FAR_NODES, reading: down, labels: [label(FAR, s, e, "provider_incident", ["outage"])] } },
    };
  },
  back_to_back: ({ s, r }) => {
    const second = s + r(8, 12, "first"), third = second + r(8, 12, "second");
    return {
      level: ({ i }) => (i >= third ? -36_000 : 0),
      reading: (o, x) => ((x.provider === "feed.c" && during(x.i, s, second)) || (x.upstream === "up.one" && during(x.i, second, third)) ? null : o),
      labels: [...both(s, second, "provider_incident", ["outage"]), ...both(second, third, "shared_upstream_failure", ["shared_upstream", "outage"]), ...both(third, third + 6, "legitimate_change", ["market_move"])],
    };
  },

  // The network itself.
  halt_during_wrong_value: ({ s, e }) => {
    const seen = new Map(), halt = stop(s, e), silent = (h, x) => (x.source === "node.z" && x.i >= s - 2 ? null : halt(h, x));
    return {
      providers: TRIO, sources: NODES, heads: silent, finals: silent,
      reading: (o, x) => {
        const key = `${x.subject}|${x.provider}`; if (x.i < s) seen.set(key, { o, n: x.n });
        const from = during(x.i, s, e) ? seen.get(key) : { o, n: x.n }, y = { ...o, value: from.o.value, block: from.o.block, effective_at: from.o.effective_at };
        return x.provider === "feed.b" && during(x.i, s - 7, e + 5) ? put(y, scaled(from.n, 17_000)) : y;
      },
      labels: [...both(s - 7, s, "provider_incident", ["wrong_value"]), ...both(s, e, "chain_incident", ["halt", "wrong_value"]), ...both(e, e + 5, "provider_incident", ["wrong_value"])],
    };
  },
  reorg_touches_one_subject: ({ s }) => {
    const late = 4 * SLOT; // market.two is read 48 seconds after market.one, so only its reading uses the removed block
    return {
      reading: (o, x) => (x.subject === ONE ? o : { ...o, block: x.blockAt(x.t + late, x.i === s - 1 ? "old" : "main"), effective_at: iso(x.t + late), collected_at: iso(time(o.collected_at) + late), first_known_at: iso(time(o.first_known_at) + late) }),
      extra: (x) => [reorg(x, { source: "node.x", basis: "linked", at: s, depth: 1 })],
      labels: [label(TWO, s, s + 10, "chain_incident", ["reorg"])],
    };
  },

  // The model that computes the value changed.
  lone_new_model: ({ s, r }) => {
    const off = -r(15_000, 40_000, "off");
    return {
      providers: TRIO,
      reading: (o, x) => (x.provider === "feed.a" && x.i >= s ? { ...put(o, scaled(x.n, off)), model_revision: "model.v8" } : { ...o, model_revision: "model.v7" }),
      labels: both(s, TICKS, "model_revision", ["model_revision"]),
    };
  },
  new_model_then_other_fault: ({ s, r }) => {
    const p = s + r(8, 14, "gap"), q = p + r(9, 16, "fault");
    return {
      providers: QUARTET,
      reading: (o, x) => {
        const y = { ...o, model_revision: "model.v3" };
        if (x.subject !== ONE) return y;
        if (x.provider === "feed.c" && x.i >= s) return { ...put(y, scaled(x.n, 21_000)), model_revision: "model.v4" };
        return x.provider === "feed.b" && during(x.i, p, q) ? put(y, scaled(x.n, -52_000)) : y;
      },
      labels: [label(ONE, s, p, "model_revision", ["model_revision"]), label(ONE, p, q, "provider_incident", ["wrong_value", "model_revision"]), label(ONE, q, TICKS, "model_revision", ["model_revision"])],
    };
  },

  // The market moved, and independent sources agree.
  late_movers: ({ s, r }) => {
    const jump = r(22_000, 45_000, "jump"), arrives = { [ONE]: s + 1, [TWO]: s + 4 };
    return {
      providers: TRIO, reading: (o, x) => (x.i >= (x.provider === "feed.b" ? arrives[x.subject] : s) ? put(o, scaled(x.n, jump)) : o),
      labels: [
        label(ONE, s, s + 6, "legitimate_change", ["market_move"]),
        label(TWO, s, s + 1, "legitimate_change", ["market_move"]), label(TWO, s + 1, s + 4, "provider_incident", ["late_arrival", "market_move"]), label(TWO, s + 4, s + 6, "legitimate_change", ["market_move"]),
      ],
    };
  },
  slow_market_jump: ({ s }) => {
    const from = Math.ceil(s / 2) * 2;
    return {
      calibration: 120, providers: QUARTET, level: ({ i, subject }) => (subject === TWO && i >= from ? 70_000 : 0),
      reading: (o, x) => (x.subject === TWO ? every(2)(o, x) : o), labels: [label(TWO, from, from + 12, "legitimate_change", ["market_move"])],
    };
  },

  // The tape does not settle the cause.
  reorg_rumour_on_used_blocks: ({ s, r }) => {
    const depth = r(1, 3, "depth"), old = (o, x) => (during(x.i, s - depth, s) ? { ...o, block: x.blockAt(x.t, "old") } : o);
    return { providers: TRIO, reading: old, heads: old, extra: (x) => [reorg(x, { source: "node.y", basis: "reported", at: s, depth: depth * 5 })], labels: both(s, s + 10, "insufficient_evidence", ["reorg_unconfirmed"]) };
  },
  one_lineage: ({ s, r }) => {
    const jump = -r(25_000, 60_000, "jump");
    return { providers: { "feed.a": "up.one", "feed.d": "up.one", "feed.f": "up.one" }, level: ({ i, subject }) => (subject === TWO && i >= s ? jump : 0), labels: [label(TWO, s, s + 6, "insufficient_evidence", ["no_independent_source"])] };
  },
  short_calibration: ({ s }) => ({ calibration: 34, providers: TRIO, level: ({ i, subject }) => (subject === ONE && i >= s ? 30_000 : 0), labels: both(0, TICKS, "insufficient_evidence", ["no_calibration"]) }),
  dark_without_chain: ({ s, e }) => ({
    subjects: [ONE], level: ({ i }) => (i >= s + 3 ? 52_000 : 0), labels: [label(ONE, s + 3, s + 9, "legitimate_change", ["market_move"])],
    second: { network: "net.second", subjects: [FAR], plan: { providers: QUARTET, sources: {}, reading: (o, x) => (during(x.i, s, e) ? null : o), labels: [label(FAR, s, e, "insufficient_evidence", ["no_source_left"])] } },
  }),
  dark_while_chain_moves: ({ s, e }) => ({
    providers: QUARTET,
    reading: (o, x) => (x.subject !== TWO || !during(x.i, s, e) ? o : x.provider === "feed.b" ? blank(o, "unavailable", "endpoint_down") : null),
    labels: [label(TWO, s, e, "unknown", ["no_source_left"])],
  }),
  one_against_one: ({ s, e, r }) => {
    const off = r(12_000, 30_000, "off");
    return { providers: DUO, reading: (o, x) => (x.provider === "feed.b" && x.subject === ONE && during(x.i, s, e) ? put(o, scaled(x.n, off)) : o), labels: [label(ONE, s, e, "unknown", ["conflict"])] };
  },

  // Quiet tapes: nothing needs an explanation.
  quiet_slow_provider: () => ({ calibration: 200, providers: TRIO, reading: (o, x) => (x.provider === "feed.b" ? every(4)(o, x) : o), labels: [] }),
  quiet_near_zero: () => ({ providers: TRIO, reading: (o, x) => (x.subject === TWO ? put(o, x.n - x.level) : o), labels: [] }),
  quiet_confirmed_migration: ({ s }) => ({
    providers: QUARTET,
    reading: (o, x) => (x.i >= { "feed.b": s, "feed.c": s + 9 }[x.provider] ? { ...o, schema_revision: "schema.v3", decimals: 4, value: o.value.slice(0, -4) } : o), labels: [],
  }),
  quiet_one_node_stops_finalizing: ({ s }) => ({ sources: NODES, finals: stop(s, TICKS, "node.z"), labels: [] }),
  quiet_idle_market: ({ r }) => ({ calibration: 120, reading: (o, x) => (r(0, 99, "idle", x.subject, x.i) < 35 ? blank(o, "no_activity", "no_trades") : o), labels: [] }),
  quiet_reorg_above_readings: ({ s }) => ({
    // Feeds read ten blocks behind the head on the whole tape, below every removed block.
    reading: (o, x) => { const block = x.blockAt(x.t - 10 * SLOT); return { ...o, block, effective_at: block.time }; },
    heads: (h, x) => (x.i === s - 1 ? { ...h, block: x.blockAt(x.t, "old") } : h),
    extra: (x) => ["node.x", "node.y"].map((source) => reorg(x, { source, basis: "linked", at: s, depth: 9 })), labels: [],
  }),
});

export function confirmationScenario({ family, seed }) {
  if (!Object.hasOwn(CONFIRMATION, family)) throw new DsiError("usage", "unknown_family");
  const key = `confirmation.${family}.${seed}`, r = (lo, hi, ...tag) => between(key, lo, hi, "plan", ...tag);
  const s = r(15, 44, "onset"), e = s + r(13, 32, "length"), start = iso(time("2026-07-02T00:00:00Z") + r(0, 90 * 1_440 - 1, "start") * TICK);
  const { second, calibration = 90, subjects = [ONE, TWO], ...plan } = CONFIRMATION[family]({ s, e, r });
  const build = (more) => world({ seed: key, start, ticks: TICKS, calibration, ...more }), out = build({ subjects, plan });
  if (second) {
    const far = build(second);
    out.records = [...out.records, ...far.records].sort((a, b) => time(a.first_known_at) - time(b.first_known_at) || compare(a.id, b.id));
    out.labels = [...out.labels, ...far.labels];
  }
  return { schema: "dsi.anomaly-scenario/1", family, seed, ...out };
}

export const CONFIRMATION_CASES = Object.freeze(Object.keys(CONFIRMATION).flatMap((family) => [7019, 7127, 7331, 7583].map((seed) => Object.freeze({ family, seed }))));
