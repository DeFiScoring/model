// Fourth frozen evaluation set. Written without sight of the classifier; see README.md.
// Every name, price and hash is invented. Ticks are counted from the start of the scenario.
// The helpers repeat a few from the earlier sets, because those files are frozen byte for byte.
import { sha256 } from "../../../../src/lib/canonical.mjs";
import { DsiError } from "../../../../src/lib/errors.mjs";
import { fixed, iso, time } from "../../../../src/domain/anomalies/observation.mjs";
import { between, TICK, world } from "../../../../src/domain/anomalies/synthetic.mjs";

const ONE = "market.one", TWO = "market.two", TICKS = 120, UNIT = 100_000_000n;
const TRIO = { "feed.a": "up.one", "feed.b": "up.two", "feed.c": "up.three" }, QUARTET = { ...TRIO, "feed.e": "up.four" }, PAIRED = { ...TRIO, "feed.d": "up.one" };

const size = (n) => (n < 0n ? -n : n);
const put = (o, n) => ({ ...o, status: n === 0n ? "observed_zero" : "observed", value: `${n < 0n ? "-" : ""}${size(n) / UNIT}.${(size(n) % UNIT).toString().padStart(8, "0")}` });
const scaled = (n, ppm) => (n * BigInt(1_000_000 + ppm)) / 1_000_000n;
/** Moves the value that a reading already has, which may belong to an older block. */
const bent = (o, ppm) => put(o, scaled(fixed(o.value) / 10_000_000_000n, ppm));
const blank = (o, status, missing_reason) => ({ ...o, status, value: null, missing_reason });
const down = (o) => blank(o, "unavailable", "endpoint_down");
const during = (i, s, e) => i >= s && i < e;
const label = (subject, from, to, category, causes, more = {}) => ({ subject, from, to, category, causes, ...more });
const both = (...rest) => [ONE, TWO].map((subject) => label(subject, ...rest));
/** Revision `nth` of reading `base`, with the content of `o`. */
const restate = (o, base, nth, ms) => ({ ...o, id: `${base.id}.r${nth}`, revision: nth, correction_of: nth === 1 ? base.id : `${base.id}.r${nth - 1}`, correction_reason: "source_restatement", collected_at: iso(ms), first_known_at: iso(ms + 900) });
const phase = (i, n) => ((i % n) + n) % n;
const every = (n) => (o, x) => (phase(x.i, n) === 0 ? o : null);

/** Remembers the readings of a tape, so that a later one can repeat the content of an older one. */
function memory() {
  const seen = new Map(), key = (x, i) => `${x.subject}|${x.provider}|${i}`;
  return { save: (o, x) => seen.set(key(x, x.i), o), at: (x, i) => seen.get(key(x, i)) };
}
const older = (o, past) => ({ ...o, value: past.value, status: past.status, block: past.block, effective_at: past.effective_at });

/**
 * A chain with its own block times, counted in milliseconds from the start of
 * the scenario. `gap(k, at, longest)` is the wait after block k. After the
 * calibration no wait is longer than the longest one in it, apart from a halt:
 * blocks due in ticks [from, to) appear at `to`.
 */
function ledger(r, { calibration, gap, depth, halt = null }) {
  const times = [-calibration * TICK], tag = r(1, 1_000_000_000, "chain"), base = r(1_000_000, 9_000_000, "height"), past = memory();
  let longest = 0;
  while (times.at(-1) < TICKS * TICK) {
    const at = times.at(-1), wait = gap(times.length, at, longest), ends = at + wait;
    if (ends <= 0) longest = Math.max(longest, wait);
    const next = ends <= 0 ? ends : at + Math.min(wait, longest);
    times.push(halt && during(next, halt[0] * TICK, halt[1] * TICK) ? halt[1] * TICK : next);
  }
  /** Position of the last block at that time. */
  const last = (ms) => { let lo = 0, hi = times.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (times[mid] <= ms) lo = mid; else hi = mid - 1; } return lo; };
  const block = (x, k) => ({ number: base + k, hash: `0x${sha256(`${tag}|${base + k}`).slice(0, 40)}`, time: iso(x.tickTime(0) + times[k]) });
  const mark = (h, b) => ({ ...h, block: b, effective_at: b.time });
  return {
    last: (i) => last(i * TICK), before: (i) => last(i * TICK - 1), start: (k) => times[k], longest,
    /** First tick at which block k can be read. */
    seen: (k) => Math.ceil(times[k] / TICK),
    /** A reading of the newest block. Between two blocks a source can only repeat itself. */
    reading: (o, x, behind = 0) => { past.save(o, x); const k = last(x.i * TICK - behind), b = block(x, Math.max(0, k)); return { ...mark(older(o, past.at(x, Math.floor(times[k] / TICK))), b) }; },
    head: (h, x, behind = 0) => mark(h, block(x, last(x.i * TICK - behind))),
    final: (h, x) => { const k = last(x.i * TICK) - depth; return k < 0 ? null : mark(h, block(x, k)); },
  };
}
const on = (chain) => ({ habit: (o, x) => chain.reading(o, x), head_habit: (h, x) => chain.head(h, x), final_habit: chain.final });
/** Waits in seconds as on a proof-of-work chain: quantiles of an exponential law with a mean of 10 minutes. */
const WAITS = [19, 59, 102, 148, 198, 253, 313, 380, 454, 541, 641, 761, 912, 1_114, 1_420, 1_900];
const mined = (r) => (k) => (WAITS[r(0, 15, "wait", k)] + r(0, 18, "second", k)) * 1_000;
const uneven = (r) => (k) => r(240, 600, "wait", k) * 1_000;
/** The first tick after which a stop is longer than any wait in the calibration window. */
const overdue = (chain, s) => Math.floor((chain.start(chain.before(s)) + chain.longest) / TICK) + 1;

/** Silent and busy periods over the whole tape. Returns whether tick i is silent. */
function bursts(r, calibration, silent = [0, 0]) {
  const idle = new Set();
  for (let i = -calibration, k = 0; i < TICKS; k++) { const from = i + r(4, 10, "busy", k); i = from + r(5, 20, "idle", k); for (let j = from; j < i; j++) idle.add(j); }
  return (i) => during(i, ...silent) || idle.has(i);
}
/** Skips about 4 of 10 readings of each source, but never more than 4 in a row. */
const present = (r) => (subject, provider, i) => phase(i, 5) === r(0, 4, "sure", subject, provider) || r(0, 9, "skip", subject, provider, i) >= 4;

/**
 * Each family returns what is usual on its tape (`habit` for readings,
 * `head_habit` and `final_habit` for the chain, also in calibration) apart from
 * what goes wrong (`level`, `reading`). `incident` is only needed for a halt,
 * because the blocks after it depend on it.
 */
export const FOURTH = Object.freeze({
  // 1. Block times.
  pow_chain_halts: ({ s, r, incident }) => {
    const e = r(102, 112, "resume"), chain = ledger(r, { calibration: 640, gap: mined(r), depth: 6, halt: incident ? [s, e] : null });
    return { calibration: 640, subjects: [ONE], providers: TRIO, ...on(chain), labels: [label(ONE, overdue(chain, s), e, "chain_incident", ["halt"])] };
  },
  two_second_chain_halts: ({ s, r, incident }) => {
    const e = s + r(12, 22, "halt"), chain = ledger(r, { calibration: 90, gap: () => 2_000, depth: 90, halt: incident ? [s, e] : null });
    return { providers: PAIRED, ...on(chain), labels: both(overdue(chain, s), e, "chain_incident", ["halt"]) };
  },
  fast_chain_one_feed_behind: ({ s, e, r }) => {
    // 150 blocks in a tick, so a few ticks are many hundred blocks. The market is calm: only the blocks tell.
    const chain = ledger(r, { calibration: 90, gap: () => 400, depth: 32 }), behind = r(4, 8, "behind"), past = memory();
    return { providers: TRIO, ...on(chain), reading: (o, x) => { past.save(o, x); return x.provider === "feed.b" && during(x.i, s, e) ? older(o, past.at(x, x.i - behind)) : o; }, labels: both(s, e, "provider_incident", ["rpc_lag"]) };
  },
  quiet_fast_blocks: ({ r }) => {
    // Sources read 2 and 4 seconds apart, which is 5 and 10 blocks.
    const chain = ledger(r, { calibration: 90, gap: () => 400, depth: 32 }), late = { "feed.a": 0, "feed.b": 2_000, "feed.c": 4_000 };
    return { providers: TRIO, ...on(chain), habit: (o, x) => chain.reading(o, x, late[x.provider]), labels: [] };
  },
  quiet_pow_long_wait: ({ s, r }) => {
    // One wait is almost as long as the longest one in calibration.
    const usual = mined(r); let waited = false;
    const chain = ledger(r, { calibration: 640, depth: 6, gap: (k, at, longest) => { if (waited || at < s * TICK) return usual(k); waited = true; return Math.floor(longest * 0.95); } });
    return { calibration: 640, subjects: [ONE], providers: TRIO, ...on(chain), labels: [] };
  },
  quiet_uneven_blocks: ({ r }) => {
    // A block every 4 to 10 ticks. The second node hears of each one up to 90 seconds later.
    const chain = ledger(r, { calibration: 480, gap: uneven(r), depth: 4 });
    return { calibration: 480, providers: TRIO, ...on(chain), head_habit: (h, x) => chain.head(h, x, x.source === "node.y" ? r(0, 90, "hears", chain.last(x.i)) * 1_000 : 0), labels: [] };
  },

  // 2. Activity that comes and goes.
  outage_inside_silence: ({ s, e, r }) => {
    const idle = bursts(r, 300, [s - 5, e + 5]);
    return {
      calibration: 300, providers: QUARTET, habit: (o, x) => (x.subject === ONE && idle(x.i) ? blank(o, "no_activity", "no_trades") : o),
      reading: (o, x) => (x.provider === "feed.c" && x.subject === ONE && during(x.i, s, e) ? down(o) : o), labels: [label(ONE, s, e, "provider_incident", ["outage"])],
    };
  },
  dark_inside_silence: ({ s, r }) => {
    // Nobody affirms the silence any more, while the chain advances.
    const e = s + r(8, 16, "dark"), idle = bursts(r, 300, [s - 6, e + 6]);
    return {
      calibration: 300, providers: TRIO, habit: (o, x) => (x.subject === TWO && idle(x.i) ? blank(o, "no_activity", "no_trades") : o),
      reading: (o, x) => (x.subject === TWO && during(x.i, s, e) ? null : o), labels: [label(TWO, s, e, "unknown", ["no_source_left"])],
    };
  },
  quiet_bursts: ({ r }) => { const idle = bursts(r, 300); return { calibration: 300, providers: TRIO, habit: (o, x) => (idle(x.i) ? blank(o, "no_activity", "no_trades") : o), labels: [] }; },
  quiet_longest_silence: ({ s, r }) => {
    // Every source affirms a silence that is at least twice as long as any before.
    const idle = bursts(r, 300, [s, s + r(42, 60, "long")]);
    return { calibration: 300, providers: TRIO, habit: (o, x) => (idle(x.i) ? blank(o, "no_activity", "no_trades") : o), labels: [] };
  },

  // 3. Providers with one upstream.
  pow_mirrors_keep_old_block: ({ s, r }) => {
    const chain = ledger(r, { calibration: 640, gap: mined(r), depth: 6 }), k = chain.last(s - 1), from = chain.seen(k + 1), second = Math.max(from + 1, chain.seen(k + 2));
    const e = Math.min(TICKS - 6, Math.max(from + r(30, 44, "stuck"), second + 12)), past = memory();
    return {
      calibration: 640, subjects: [ONE], providers: PAIRED, ...on(chain),
      reading: (o, x) => { past.save(o, x); return x.upstream === "up.one" && during(x.i, s, e) ? older(o, past.at(x, s - 1)) : o; },
      labels: [label(ONE, from, second, "shared_upstream_failure", ["shared_upstream", "stale_feed"], { accept: ["none"] }), label(ONE, second, e, "shared_upstream_failure", ["shared_upstream", "stale_feed"])],
    };
  },
  two_upstreams_in_turn: ({ s, r }) => {
    const p = s + r(10, 16, "first"), q = p + r(4, 7, "healthy"), z = q + r(10, 18, "second"), off = -r(12_000, 25_000, "off");
    return {
      providers: { ...QUARTET, "feed.d": "up.one", "feed.h": "up.two" },
      reading: (o, x) => (x.upstream === "up.one" && during(x.i, s, p) ? bent(o, off) : x.upstream === "up.two" && during(x.i, q, z) ? down(o) : o),
      labels: [...both(s, p, "shared_upstream_failure", ["shared_upstream", "wrong_value"]), ...both(q, z, "shared_upstream_failure", ["shared_upstream", "outage"])],
    };
  },
  twin_stays_right: ({ s, e, r }) => {
    const off = r(10_000, 22_000, "off");
    return { providers: PAIRED, reading: (o, x) => (x.provider === "feed.a" && x.subject === TWO && during(x.i, s, e) ? bent(o, off) : o), labels: [label(TWO, s, e, "provider_incident", ["wrong_value"])] };
  },

  // 4. Corrections that arrive late.
  batches_for_some_values: ({ s, r }) => {
    // The two older parts are corrected 40 ticks later and more, 8 ticks apart. The last part never is.
    const e = s + 16, first = e + r(40, 55, "batch"), off = r(9_000, 18_000, "off"), batch = (i) => (i < s + 5 ? first : first + 8);
    return {
      providers: TRIO,
      reading: (o, x) => (x.provider !== "feed.c" || x.subject !== ONE || !during(x.i, s, e) ? o : x.i < s + 10 ? [bent(o, off), restate(o, o, 1, x.tickTime(batch(x.i)) + 2_000 + (x.i - s) * 150)] : bent(o, off)),
      labels: [...[s, s + 5].map((from) => label(ONE, from, from + 5, "provider_incident", ["wrong_value"], { corrected_at: batch(from), corrected: "none" })), label(ONE, s + 10, e, "provider_incident", ["wrong_value"])],
    };
  },
  correction_withdrawn: ({ s, r }) => {
    // The correction is right. A second one brings the wrong value back.
    const e = s + r(8, 14, "wrong"), first = e + r(8, 14, "first"), second = first + r(12, 20, "second"), off = -r(10_000, 20_000, "off");
    return {
      providers: QUARTET,
      reading: (o, x) => {
        if (x.provider !== "feed.b" || x.subject !== TWO || !during(x.i, s, e)) return o;
        const wrong = bent(o, off), wait = 2_000 + (x.i - s) * 150;
        return [wrong, restate(o, o, 1, x.tickTime(first) + wait), restate(wrong, o, 2, x.tickTime(second) + wait)];
      },
      labels: [label(TWO, s, e, "provider_incident", ["wrong_value"], { corrected_at: second, corrected: "provider_incident" })],
    };
  },
  quiet_correction_batches: ({ r }) => ({
    // Every 40 ticks one source restates its last 30 readings by at most 300 ppm.
    calibration: 240, providers: TRIO,
    habit: (o, x) => {
      const wait = 40 - phase(x.i, 40), at = x.i + wait;
      return x.provider === "feed.b" && wait <= 30 && at < TICKS ? [o, restate(bent(o, r(-300, 300, "polish", x.subject, x.i)), o, 1, x.tickTime(at) + 7_000 + (30 - wait) * 100)] : o;
    },
    labels: [],
  }),

  // 5. The market itself changed.
  volatility_stays_high: ({ s, r }) => ({
    providers: TRIO, level: ({ i, subject }) => (subject === TWO && i >= s ? (i % 2 ? 1 : -1) * r(15_000, 30_000, "swing", i) : 0),
    labels: [label(TWO, s, TICKS, "legitimate_change", ["volatility"])],
  }),
  step_then_half_back: ({ s, r }) => {
    const step = r(30_000, 50_000, "step"), back = s + r(20, 32, "back");
    return {
      providers: QUARTET, level: ({ i, subject }) => (subject !== ONE || i < s ? 0 : i < back ? step : step / 2 | 0),
      labels: [label(ONE, s, s + 6, "legitimate_change", ["market_move"]), label(ONE, back, back + 6, "legitimate_change", ["market_move"])],
    };
  },
  trend_speeds_up: ({ s, r }) => {
    // 100 ppm in a tick for 20 ticks, then 40 to 60 times as fast for 10 to 14 ticks.
    const p = s + 20, n = r(10, 14, "fast"), pace = r(4_000, 6_000, "pace");
    return { providers: TRIO, level: ({ i, subject }) => (subject === ONE ? 100 * Math.max(0, Math.min(20, i - s)) + pace * Math.max(0, Math.min(n, i - p + 1)) : 0), labels: [label(ONE, p, p + n + 5, "legitimate_change", ["market_move"])] };
  },
  quiet_steady_trend: () => ({ calibration: 240, providers: TRIO, habit: (o, x) => bent(o, 180 * (x.i + 240)), labels: [] }),
  quiet_always_volatile: ({ r }) => ({ calibration: 240, providers: TRIO, habit: (o, x) => bent(o, r(-6_000, 6_000, "swing", x.subject, x.i)), labels: [] }),

  // 6. Few observations.
  sparse_source_wrong: ({ s, r }) => {
    const from = Math.ceil(s / 8) * 8, to = from + 8 * r(4, 6, "updates"), off = r(15_000, 30_000, "off");
    return {
      calibration: 480, providers: QUARTET, habit: (o, x) => (x.provider === "feed.e" ? every(8)(o, x) : o),
      reading: (o, x) => (x.provider === "feed.e" && x.subject === TWO && during(x.i, from, to) ? bent(o, off) : o), labels: [label(TWO, from, to, "provider_incident", ["wrong_value"])],
    };
  },
  move_between_sparse_updates: ({ s, r }) => {
    // The sparse source shows the move 7 to 11 ticks later than the others. It had nothing to report before.
    const from = Math.ceil(s / 12) * 12 + r(1, 5, "after"), jump = -r(20_000, 40_000, "jump");
    return {
      calibration: 640, subjects: [ONE], providers: QUARTET, habit: (o, x) => (x.provider === "feed.e" ? every(12)(o, x) : o), level: ({ i }) => (i >= from ? jump : 0),
      labels: [label(ONE, from, from + 6, "legitimate_change", ["market_move"])],
    };
  },
  random_gaps_then_outage: ({ s, e, r }) => {
    const here = present(r), late = (subject) => {
      const seen = (i) => here(subject, "feed.c", i), stop = (i, step) => { while (!seen(i)) i += step; return i; };
      let longest = 0; for (let i = stop(-240, 1), next; i < 0; i = next) { next = stop(i + 1, 1); if (next < 0) longest = Math.max(longest, next - i); }
      return label(subject, stop(s - 1, -1) + longest + 1, stop(e + 8, 1), "provider_incident", ["outage"]);
    };
    return { calibration: 240, providers: QUARTET, habit: (o, x) => (here(x.subject, x.provider, x.i) ? o : null), reading: (o, x) => (x.provider === "feed.c" && during(x.i, s, e + 8) ? null : o), labels: [ONE, TWO].map(late) };
  },
  quiet_ten_minute_readings: () => ({ calibration: 640, subjects: [ONE], providers: TRIO, habit: every(10), labels: [] }),
  quiet_random_gaps: ({ r }) => { const here = present(r); return { calibration: 240, providers: TRIO, habit: (o, x) => (here(x.subject, x.provider, x.i) ? o : null), labels: [] }; },

  // 7. Sources that contradict each other.
  three_ways_then_one_apart: ({ s, r }) => {
    const p = s + r(9, 16, "split"), q = p + r(9, 16, "apart"), up = r(15_000, 25_000, "up"), low = -r(15_000, 25_000, "low");
    return {
      providers: TRIO, reading: (o, x) => (x.subject !== ONE ? o : x.provider === "feed.b" && during(x.i, s, p) ? bent(o, up) : x.provider === "feed.c" && during(x.i, s, q) ? bent(o, low) : o),
      labels: [label(ONE, s, p, "unknown", ["conflict"]), label(ONE, p, q, "provider_incident", ["wrong_value"])],
    };
  },
  split_here_move_there: ({ s, e, r }) => {
    const off = -r(12_000, 26_000, "off"), jump = r(20_000, 35_000, "jump");
    return {
      providers: { ...QUARTET, "feed.g": "up.five", "feed.h": "up.six" }, level: ({ i, subject }) => (subject === TWO && i >= s + 4 ? jump : 0),
      reading: (o, x) => (x.subject === ONE && ["feed.b", "feed.e", "feed.h"].includes(x.provider) && during(x.i, s, e) ? bent(o, off) : o),
      labels: [label(ONE, s, e, "unknown", ["conflict"]), label(TWO, s + 4, s + 10, "legitimate_change", ["market_move"])],
    };
  },
  quiet_three_known_levels: () => ({ providers: TRIO, habit: (o, x) => bent(o, { "feed.a": 0, "feed.b": 5_000, "feed.c": -9_000 }[x.provider]), labels: [] }),

  // 8. Revisions.
  new_model_during_move: ({ s, e, r }) => {
    // Everybody moves. One source changes its model at the same tick and goes back to the old one later.
    const jump = r(25_000, 40_000, "jump"), off = r(8_000, 14_000, "off");
    return {
      providers: QUARTET, level: ({ i }) => (i >= s ? jump : 0), habit: (o) => ({ ...o, model_revision: "model.v7" }),
      reading: (o, x) => (x.provider === "feed.c" && x.subject === ONE && during(x.i, s, e) ? { ...bent(o, off), model_revision: "model.v8" } : o),
      labels: [label(ONE, s, e, "model_revision", ["model_revision", "market_move"]), label(TWO, s, s + 6, "legitimate_change", ["market_move"])],
    };
  },
  one_restates_its_past: ({ s, r }) => {
    // One source moves to a new model and restates everything since tick 0 under it.
    const off = -r(9_000, 16_000, "off"), anew = (o) => ({ ...bent(o, off), model_revision: "model.v4" });
    return {
      providers: TRIO, habit: (o) => ({ ...o, model_revision: "model.v3" }),
      reading: (o, x) => (x.provider !== "feed.b" || x.i < 0 ? o : x.i >= s ? anew(o) : [o, restate(anew(o), o, 1, x.tickTime(s) + 7_000 + x.i * 150)]),
      labels: both(s, TICKS, "model_revision", ["model_revision"]),
    };
  },
  quiet_known_models_alternate: () => ({
    // One source changes between two models every 40 ticks, 500 ppm apart. Both are in calibration.
    calibration: 240, providers: TRIO, habit: (o, x) => (x.provider === "feed.c" && phase(x.i, 80) >= 40 ? { ...bent(o, 500), model_revision: "model.v2" } : { ...o, model_revision: "model.v1" }), labels: [],
  }),
});

/** The usual behaviour first, then the incident. */
function compose({ habit, head_habit: heads, final_habit: finals, level, reading, labels, ...plan }, incident) {
  const chain = (first, then) => { if (!first || !then) return first ?? then; return (o, x) => { const y = first(o, x); return y && then(y, x); }; };
  return { ...plan, heads, finals, level: incident ? level : undefined, reading: chain(habit, incident ? reading : undefined), labels: incident ? labels : [] };
}

/** `incident: false` builds the same tape without what goes wrong on it, and without labels. */
export function fourthScenario({ family, seed, incident = true }) {
  if (!Object.hasOwn(FOURTH, family)) throw new DsiError("usage", "unknown_family");
  const key = `fourth.${family}.${seed}`, r = (lo, hi, ...tag) => between(key, lo, hi, "plan", ...tag);
  // Each case has its own 930 minutes. The longest tape has 760, so no two tapes share a time.
  const slot = FOURTH_CASES.findIndex((c) => c.family === family && c.seed === seed);
  if (slot < 0) throw new DsiError("usage", "unknown_seed");
  const s = r(18, 34, "onset"), e = s + r(14, 30, "length"), start = iso(time("2027-01-04T03:00:00Z") + (slot * 930 + r(0, 160, "start")) * TICK);
  const { calibration = 90, subjects = [ONE, TWO], ...plan } = FOURTH[family]({ s, e, r, incident });
  const out = world({ seed: key, start, ticks: TICKS, calibration, subjects, plan: compose(plan, incident) });
  return { schema: "dsi.anomaly-scenario/1", family, seed, ...out };
}

export const FOURTH_CASES = Object.freeze(Object.keys(FOURTH).flatMap((family) => [9011, 9187, 9341, 9533].map((seed) => Object.freeze({ family, seed }))));
