// Third frozen evaluation set. Written without sight of the classifier; see README.md.
// Every name, price and hash is invented. Ticks are counted from the start of the scenario.
// The helpers repeat a few from the first two sets, because those files are frozen byte for byte.
import { compare } from "../../../../src/lib/canonical.mjs";
import { DsiError } from "../../../../src/lib/errors.mjs";
import { iso, time } from "../../../../src/domain/anomalies/observation.mjs";
import { between, TICK, world } from "../../../../src/domain/anomalies/synthetic.mjs";

const ONE = "market.one", TWO = "market.two", FAR = "market.far", SLOT = 12_000, TICKS = 110, UNIT = 100_000_000n;
const DUO = { "feed.a": "up.one", "feed.b": "up.two" }, TRIO = { ...DUO, "feed.c": "up.three" }, QUARTET = { ...TRIO, "feed.e": "up.four" };
const PAIRED = { ...TRIO, "feed.d": "up.one" }, FAR_NODES = { "node.p": "up.nodes-p", "node.q": "up.nodes-q" };

const size = (n) => (n < 0n ? -n : n);
const put = (o, n) => ({ ...o, status: n === 0n ? "observed_zero" : "observed", value: `${n < 0n ? "-" : ""}${size(n) / UNIT}.${(size(n) % UNIT).toString().padStart(8, "0")}` });
const scaled = (n, ppm) => (n * BigInt(1_000_000 + ppm)) / 1_000_000n;
const blank = (o, status, missing_reason) => ({ ...o, status, value: null, missing_reason });
const down = (o) => blank(o, "unavailable", "endpoint_down");
const during = (i, s, e) => i >= s && i < e;
const label = (subject, from, to, category, causes, more = {}) => ({ subject, from, to, category, causes, ...more });
const both = (...rest) => [ONE, TWO].map((subject) => label(subject, ...rest));
const restate = (o, n, ms) => ({ ...put(o, n), id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: "source_restatement", collected_at: iso(ms), first_known_at: iso(ms + 900) });
const phase = (i, n) => ((i % n) + n) % n;
const every = (n) => (o, x) => (phase(x.i, n) === 0 ? o : null);

/** Remembers the readings of a tape, so that a later one can repeat the content of an older one. */
function memory() {
  const seen = new Map(), key = (x, i) => `${x.subject}|${x.provider}|${i}`;
  return { save: (o, x) => seen.set(key(x, x.i), o), at: (x, i) => seen.get(key(x, i)) };
}
const older = (o, past) => ({ ...o, value: past.value, status: past.status, block: past.block, effective_at: past.effective_at });
/** Head and finalized marks that stand still on ticks [s, e). */
function stop(s, e) {
  const last = new Map();
  return (h, x) => {
    const key = `${x.source}|${h.event}`;
    if (x.i < s) last.set(key, h);
    return during(x.i, s, e) ? { ...h, block: last.get(key).block, effective_at: last.get(key).effective_at } : h;
  };
}
/** A report, known just after tick `heard`, that the `depth` blocks before tick `at` were removed. */
function reorg(x, { source, at, depth, heard = at }) {
  const top = x.tickTime(at), orphaned = Array.from({ length: depth }, (_, k) => x.blockAt(top - (depth - k) * SLOT, "old").hash), block = x.blockAt(top);
  return { type: "chain", id: `chain.${source.split(".")[1]}.reorg.${at}`, network: x.network, event: "reorg", source, upstream: `up.nodes-${source.split(".")[1]}`, basis: "reported", block, ancestor: x.blockAt(top - (depth + 1) * SLOT).number, orphaned, effective_at: block.time, collected_at: iso(x.tickTime(heard) + 3_000), first_known_at: iso(x.tickTime(heard) + 4_500) };
}

/**
 * Each family returns what is usual on its tape (`habit` for readings and
 * `head_habit` for heads, also in calibration) apart from what goes wrong
 * (`level`, `reading`, `heads`, `finals`, `extra`), so a tape can be built without its incident.
 */
export const THIRD = Object.freeze({
  // One provider is at fault.
  long_absence_two_returns: ({ s, r }) => {
    const e = s + r(34, 40, "away"), cached = e + r(6, 12, "cached"), past = memory();
    return {
      providers: TRIO, level: ({ i }) => 1_000 * Math.max(0, Math.min(20, i - s + 1)),
      reading: (o, x) => {
        past.save(o, x);
        if (x.provider !== "feed.c") return o;
        if (during(x.i, s, e)) return null;
        return x.subject === TWO && during(x.i, e, cached) ? { ...o, value: past.at(x, s - 1).value } : o;
      },
      labels: [label(ONE, s, e, "provider_incident", ["outage", "market_move"]), label(TWO, s, cached, "provider_incident", ["outage", "stale_feed", "market_move"])],
    };
  },
  small_error_among_five: ({ s, e, r }) => {
    const off = r(3_500, 5_500, "off");
    return { providers: { ...QUARTET, "feed.g": "up.five" }, reading: (o, x) => (x.provider === "feed.g" && x.subject === TWO && during(x.i, s, e) ? put(o, scaled(x.n, off)) : o), labels: [label(TWO, s, e, "provider_incident", ["wrong_value"])] };
  },
  zero_instead_of_error: ({ s, e, r }) => ({
    providers: QUARTET,
    reading: (o, x) => (x.provider === "feed.a" && x.subject === ONE && during(x.i, s, e) && (x.i === s || x.i === e - 1 || r(0, 9, "fails", x.i) < 7) ? put(o, 0n) : o),
    labels: [label(ONE, s, e, "provider_incident", ["wrong_value"])],
  }),
  one_lagging_replica: ({ s, r }) => {
    // Every second request reaches a replica that is several ticks behind.
    const e = s + 2 * r(6, 13, "pairs") + 1, behind = r(7, 11, "behind"), past = memory();
    return { providers: TRIO, reading: (o, x) => { past.save(o, x); return x.provider === "feed.b" && during(x.i, s, e) && (x.i - s) % 2 === 0 ? older(o, past.at(x, x.i - behind)) : o; }, labels: both(s, e, "provider_incident", ["rpc_lag"]) };
  },
  two_answers_for_one_time: ({ s, e, r }) => {
    const off = -r(9_000, 20_000, "off");
    return {
      providers: TRIO,
      reading: (o, x) => (x.provider === "feed.c" && x.subject === ONE && during(x.i, s, e) ? [o, { ...put(o, scaled(x.n, off)), id: `${o.id}.alt`, collected_at: iso(time(o.collected_at) + 4_000), first_known_at: iso(time(o.first_known_at) + 4_000) }] : o),
      labels: [label(ONE, s, e, "provider_incident", ["inconsistent"])],
    };
  },
  five_minute_rough_feeds: ({ s, r }) => {
    const from = Math.ceil(s / 5) * 5, to = from + 5 * r(4, 7, "readings"), off = -r(45_000, 70_000, "off");
    const rough = (x) => scaled(x.n, r(-1_800, 1_800, "rough", x.subject, x.upstream, x.i));
    return {
      calibration: 300, providers: TRIO, habit: (o, x) => every(5)(put(o, rough(x)), x),
      reading: (o, x) => (x.provider === "feed.a" && x.subject === TWO && during(x.i, from, to) ? put(o, scaled(rough(x), off)) : o),
      labels: [label(TWO, from, to, "provider_incident", ["wrong_value"])],
    };
  },
  late_correction_shows_move: ({ s, r }) => {
    const e = s + r(12, 18, "wrong"), fixed_at = e + r(20, 30, "fix"), off = -r(40_000, 60_000, "off");
    return {
      providers: TRIO, level: ({ i, subject }) => (subject === ONE && i >= s ? 30_000 : 0),
      reading: (o, x) => (x.provider === "feed.c" && x.subject === ONE && during(x.i, s, e) ? [put(o, scaled(x.n, off)), restate(o, x.n, x.tickTime(fixed_at) + 2_000 + (x.i - s) * 150)] : o),
      labels: [
        label(ONE, s, s + 6, "provider_incident", ["wrong_value", "market_move"], { corrected_at: fixed_at, corrected: "legitimate_change" }),
        label(ONE, s + 6, e, "provider_incident", ["wrong_value"], { corrected_at: fixed_at, corrected: "none" }),
      ],
    };
  },

  // One upstream is at fault behind several providers.
  failure_spreads_and_shrinks: ({ s, r }) => {
    const p = s + r(7, 12, "first"), q = p + r(8, 14, "all"), z = q + r(7, 12, "last");
    const broken = (x) => during(x.i, p, q) || (x.provider === "feed.d" && during(x.i, s, p)) || (x.provider === "feed.f" && during(x.i, q, z));
    return {
      providers: { ...PAIRED, "feed.f": "up.one" }, reading: (o, x) => (x.upstream === "up.one" && broken(x) ? down(o) : o),
      labels: [...both(s, p, "provider_incident", ["outage"]), ...both(p, q, "shared_upstream_failure", ["shared_upstream", "outage"]), ...both(q, z, "provider_incident", ["outage"])],
    };
  },
  two_subjects_two_causes: ({ s, e, r }) => {
    const off = r(6_000, 12_000, "off");
    return {
      providers: PAIRED,
      reading: (o, x) => {
        if (x.subject === ONE) return x.upstream === "up.one" && during(x.i, s, e) ? put(o, scaled(x.n, off)) : o;
        return x.provider === "feed.b" && during(x.i, s + 5, e + 7) ? { ...o, completeness: { received: r(35, 60, "part", x.i), expected: 100 } } : o;
      },
      labels: [label(ONE, s, e, "shared_upstream_failure", ["shared_upstream"]), label(TWO, s + 5, e + 7, "provider_incident", ["partial_outage"])],
    };
  },

  // The network itself.
  halt_then_mirrors_stay_down: ({ s, r }) => {
    const p = s + r(12, 20, "halt"), q = p + r(9, 18, "after"), past = memory(), still = stop(s, p);
    return {
      providers: PAIRED, heads: still, finals: still,
      reading: (o, x) => { past.save(o, x); if (during(x.i, s, p)) return older(o, past.at(x, s - 1)); return x.upstream === "up.one" && during(x.i, p, q) ? down(o) : o; },
      labels: [...both(s, p, "chain_incident", ["halt"]), ...both(p, q, "shared_upstream_failure", ["shared_upstream", "outage"])],
    };
  },
  stall_here_outage_there: ({ s, r }) => {
    const calibration = 130, epoch = (i) => Math.floor(((i + calibration) * 5 - 64) / 32), e = s + r(32, 40, "stall");
    let from = s; while (epoch(from) === epoch(s - 1)) from++;
    return {
      calibration, providers: TRIO, subjects: [ONE], finals: stop(s, e), labels: [label(ONE, from, e, "chain_incident", ["finality_stall"])],
      second: { network: "net.second", subjects: [FAR], plan: { providers: TRIO, sources: FAR_NODES, reading: (o, x) => (x.provider === "feed.b" && during(x.i, s + 8, s + 26) ? down(o) : o), labels: [label(FAR, s + 8, s + 26, "provider_incident", ["outage"])] } },
    };
  },
  reorg_leaves_one_behind: ({ s, r }) => {
    // One provider keeps reading the abandoned branch, with values that no longer hold.
    const depth = r(1, 3, "depth"), e = s + r(18, 28, "behind"), off = r(12_000, 20_000, "off"), old = (o, x) => ({ ...o, block: x.blockAt(x.t, "old") });
    return {
      providers: TRIO,
      reading: (o, x) => (during(x.i, s - depth, s) ? old(o, x) : x.provider === "feed.c" && during(x.i, s, e) ? old(put(o, scaled(x.n, off)), x) : o),
      heads: (h, x) => (during(x.i, s - depth, s) ? old(h, x) : h), extra: (x) => ["node.x", "node.y"].map((source) => reorg(x, { source, at: s, depth: depth * 5 })),
      labels: [...both(s, s + 10, "chain_incident", ["reorg", "wrong_value"]), ...both(s + 10, e, "provider_incident", ["wrong_value"])],
    };
  },

  // The model that computes the value changed.
  half_on_new_model: ({ s, e, r }) => {
    const off = r(5_000, 9_000, "off"), until = { [ONE]: e, [TWO]: TICKS };
    return {
      providers: QUARTET, habit: (o) => ({ ...o, model_revision: "model.v5" }),
      reading: (o, x) => (["feed.b", "feed.e"].includes(x.provider) && during(x.i, s, until[x.subject]) ? { ...put(o, scaled(x.n, off)), model_revision: "model.v6" } : o),
      labels: [label(ONE, s, e, "model_revision", ["model_revision"]), label(TWO, s, TICKS, "model_revision", ["model_revision"])],
    };
  },
  error_equal_to_new_model: ({ s, r }) => {
    // Two against two, but one of the two that moved has a new model and no vote.
    const p = s + r(8, 14, "gap"), q = p + r(9, 16, "fault"), off = r(14_000, 26_000, "off");
    return {
      providers: QUARTET, habit: (o) => ({ ...o, model_revision: "model.v2" }),
      reading: (o, x) => {
        if (x.subject !== ONE) return o;
        if (x.provider === "feed.c" && x.i >= s) return { ...put(o, scaled(x.n, off)), model_revision: "model.v3" };
        return x.provider === "feed.b" && during(x.i, p, q) ? put(o, scaled(x.n, off)) : o;
      },
      labels: [label(ONE, s, p, "model_revision", ["model_revision"]), label(ONE, p, q, "provider_incident", ["wrong_value", "model_revision"]), label(ONE, q, TICKS, "model_revision", ["model_revision"])],
    };
  },

  // A level that crosses zero, with one provider at fault.
  error_near_zero: ({ s, e, r }) => {
    const off = BigInt(r(3_000, 5_000, "off"));
    return {
      providers: TRIO, habit: (o, x) => put(o, x.n - x.level),
      reading: (o, x) => (x.provider === "feed.b" && x.subject === TWO && during(x.i, s, e) ? put(o, x.n - x.level + (x.level * off) / 1_000_000n) : o),
      labels: [label(TWO, s, e, "provider_incident", ["wrong_value"])],
    };
  },

  // The market moved, and independent sources agree.
  staircase_move: ({ s, r }) => {
    const step = r(9_000, 14_000, "step");
    return { providers: QUARTET, level: ({ i, subject }) => (subject === ONE && i >= s ? step * Math.min(3, 1 + Math.floor((i - s) / 4)) : 0), labels: [label(ONE, s, s + 14, "legitimate_change", ["market_move"])] };
  },
  reopens_at_new_level: ({ s, r }) => {
    const p = s + r(14, 22, "idle"), jump = r(25_000, 45_000, "jump");
    return {
      providers: TRIO, level: ({ i, subject }) => (subject === TWO && i >= s ? jump : 0),
      reading: (o, x) => (x.subject === TWO && during(x.i, s, p) ? blank(o, "no_activity", "no_trades") : o), labels: [label(TWO, p, p + 6, "legitimate_change", ["market_move"])],
    };
  },
  true_here_false_there: ({ s, e, r }) => {
    const jump = -r(4_000, 6_500, "jump");
    return {
      providers: QUARTET, subjects: [ONE], level: ({ i }) => (i >= s ? jump : 0), labels: [label(ONE, s, s + 6, "legitimate_change", ["market_move"])],
      second: { network: "net.second", subjects: [FAR], plan: { providers: TRIO, sources: FAR_NODES, reading: (o, x) => (x.provider === "feed.b" && during(x.i, s, e) ? put(o, scaled(x.n, jump)) : o), labels: [label(FAR, s, e, "provider_incident", ["wrong_value"])] } },
    };
  },

  // The tape does not settle the cause.
  heads_stop_feeds_go_on: ({ s, e }) => { const still = stop(s, e); return { providers: TRIO, heads: still, finals: still, labels: both(s, e, "unknown", ["halt_conflict"]) }; },
  two_against_two: ({ s, e, r }) => {
    const off = r(15_000, 30_000, "off");
    return { providers: QUARTET, reading: (o, x) => (["feed.b", "feed.e"].includes(x.provider) && x.subject === TWO && during(x.i, s, e) ? put(o, scaled(x.n, off)) : o), labels: [label(TWO, s, e, "unknown", ["conflict"])] };
  },
  dark_then_mirrors_stay_down: ({ s, r }) => {
    const p = s + r(5, 9, "dark"), q = p + r(10, 18, "after");
    return {
      providers: PAIRED, reading: (o, x) => (during(x.i, s, p) ? null : x.upstream === "up.one" && during(x.i, p, q) ? down(o) : o),
      labels: [...both(s, p, "unknown", ["no_source_left"]), ...both(p, q, "shared_upstream_failure", ["shared_upstream", "outage"])],
    };
  },
  spike_between_slow_readings: ({ s, r }) => {
    // Two of three sources report every sixth tick. The third shows a spike that ends before they report again.
    const from = Math.ceil(s / 6) * 6 + 1, off = r(20_000, 40_000, "off");
    return {
      calibration: 270, providers: TRIO, habit: (o, x) => (x.provider === "feed.a" ? o : every(6)(o, x)),
      level: ({ i, subject }) => (subject === TWO && during(i, from, from + 4) ? off : 0),
      labels: [label(TWO, from, from + 4, "insufficient_evidence", ["move_unconfirmed"]), label(TWO, from + 4, from + 5, "insufficient_evidence", ["move_unconfirmed"], { accept: ["none"] })],
    };
  },
  second_source_just_joined: () => ({ providers: DUO, reading: (o, x) => (x.provider === "feed.b" && x.subject === TWO && x.i < -8 ? null : o), labels: [label(TWO, 0, TICKS, "insufficient_evidence", ["no_calibration"])] }),
  rumour_then_confirmed: ({ s, r }) => {
    const depth = r(1, 3, "depth"), old = (o, x) => (during(x.i, s - depth, s) ? { ...o, block: x.blockAt(x.t, "old") } : o);
    return {
      providers: TRIO, reading: old, heads: old,
      extra: (x) => [reorg(x, { source: "node.y", at: s, depth: depth * 5 }), reorg(x, { source: "node.x", at: s, depth: depth * 5, heard: s + 4 })],
      labels: [...both(s, s + 4, "insufficient_evidence", ["reorg_unconfirmed"]), ...both(s + 4, s + 10, "chain_incident", ["reorg"]), ...both(s + 10, s + 14, "chain_incident", ["reorg"], { accept: ["none"] })],
    };
  },

  // Quiet tapes: nothing needs an explanation.
  quiet_constant_offset: () => ({ providers: TRIO, habit: (o, x) => (x.provider === "feed.b" ? put(o, scaled(x.n, 8_000)) : o), labels: [] }),
  quiet_slow_blocks: () => {
    // One block every four ticks, so three of four requests can only repeat the last answer.
    const past = memory();
    return {
      calibration: 240, providers: TRIO, habit: (o, x) => { past.save(o, x); return older(o, past.at(x, x.i - phase(x.i, 4))); },
      head_habit: (h, x) => { const block = x.blockAt(x.t - phase(x.i, 4) * TICK); return { ...h, block, effective_at: block.time }; }, labels: [],
    };
  },
  quiet_uneven_schedule: ({ r }) => ({
    // Sources read 14 and 27 seconds after the first one, and one of them is slow to deliver.
    providers: TRIO,
    habit: (o, x) => {
      const late = { "feed.a": 0, "feed.b": 14_000, "feed.c": 27_000 }[x.provider], wait = x.provider === "feed.c" ? r(8_000, 20_000, "wait", x.subject, x.i) : 0;
      return { ...o, block: x.blockAt(x.t + late), effective_at: iso(x.t + late), collected_at: iso(time(o.collected_at) + late), first_known_at: iso(time(o.first_known_at) + late + wait) };
    },
    labels: [],
  }),
  quiet_routine_corrections: ({ r }) => ({
    // One source restates every reading 20 ticks later by a few hundred parts per million.
    calibration: 120, providers: TRIO,
    habit: (o, x) => (x.provider === "feed.b" && x.i + 20 < TICKS ? [o, restate(o, scaled(x.n, r(-300, 300, "polish", x.subject, x.i)), x.tickTime(x.i + 20) + 7_000)] : o), labels: [],
  }),
  quiet_node_behind: ({ r }) => ({
    providers: TRIO, head_habit: (h, x) => { if (x.source !== "node.y") return h; const block = x.blockAt(x.t - r(3, 6, "behind", x.i) * SLOT); return { ...h, block, effective_at: block.time }; }, labels: [],
  }),
  quiet_regular_cycle: () => ({
    // A triangle wave of 6,000 parts per million each way, 48 ticks long, on the whole tape.
    calibration: 240, providers: QUARTET, habit: (o, x) => put(o, scaled(x.n, 500 * (Math.abs(phase(x.i, 48) - 24) - 12))), labels: [],
  }),
});

const FAULTS = ["level", "reading", "heads", "finals", "extra"];
/** The usual behaviour first, then the incident. */
function compose({ habit, head_habit, ...plan }, incident) {
  const usual = incident ? plan : Object.fromEntries(Object.entries(plan).filter(([k]) => !FAULTS.includes(k)));
  const chain = (first, then) => { if (!first || !then) return first ?? then; return (o, x) => { const y = first(o, x); return y && then(y, x); }; };
  return { ...usual, reading: chain(habit, usual.reading), heads: chain(head_habit, usual.heads), labels: incident ? plan.labels : [] };
}

/** `incident: false` builds the same tape without what goes wrong on it, and without labels. */
export function thirdScenario({ family, seed, incident = true }) {
  if (!Object.hasOwn(THIRD, family)) throw new DsiError("usage", "unknown_family");
  const key = `third.${family}.${seed}`, r = (lo, hi, ...tag) => between(key, lo, hi, "plan", ...tag);
  // Each case has its own 940 minutes, so no two tapes share a time.
  const slot = THIRD_CASES.findIndex((c) => c.family === family && c.seed === seed);
  if (slot < 0) throw new DsiError("usage", "unknown_seed");
  const s = r(18, 50, "onset"), e = s + r(14, 30, "length"), start = iso(time("2026-10-02T06:00:00Z") + (slot * 940 + r(0, 500, "start")) * TICK);
  const { second, calibration = 90, subjects = [ONE, TWO], ...plan } = THIRD[family]({ s, e, r });
  const build = ({ plan: p, ...more }) => world({ seed: key, start, ticks: TICKS, calibration, ...more, plan: compose(p, incident) }), out = build({ subjects, plan });
  if (second) {
    const far = build(second);
    out.records = [...out.records, ...far.records].sort((a, b) => time(a.first_known_at) - time(b.first_known_at) || compare(a.id, b.id));
    out.labels = [...out.labels, ...far.labels];
  }
  return { schema: "dsi.anomaly-scenario/1", family, seed, ...out };
}

export const THIRD_CASES = Object.freeze(Object.keys(THIRD).flatMap((family) => [8117, 8291, 8447, 8623].map((seed) => Object.freeze({ family, seed }))));
