// Streaming replay with bounded memory.
//
// Records may arrive in any order within `lateness_ms`. They are applied in
// order of first_known_at, and a decision at tick T is made only after the
// buffer has passed T. A record that claims to have been known at a time that
// is already decided is refused: accepting it would rewrite what was known.
import { compare, digest } from "../../lib/canonical.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { assess } from "./classify.mjs";
import { configure } from "./config.mjs";
import { iso, recordDigest, recordProblem, time } from "./observation.mjs";
import { applyRecord, dehydrate, newState, rehydrate } from "./state.mjs";

/** @param onEvent receives { kind: "verdict" | "restatement", ... } in decision order */
export function createEngine({ calibration, config: over, start, onEvent, snapshot = null }) {
  const config = configure(over), { digest: sealed, ...body } = calibration;
  if (digest(body) !== sealed) throw new DsiError("drift", "calibration_altered");
  if (calibration.config_digest !== digest(config)) throw new DsiError("drift", "calibration_used_other_settings");
  let state, decided, seen, ahead, buffer, stats, chainDigest;
  if (snapshot !== null) ({ state, decided, seen, ahead, buffer, stats, chainDigest } = open(snapshot, sealed));
  else {
    decided = time(start);
    if (Number.isNaN(decided) || decided % config.tick_ms) throw new DsiError("usage", "bad_start");
    if (decided < time(calibration.to)) throw new DsiError("refused", "replay_overlaps_calibration");
    state = newState(); seen = decided; ahead = null; buffer = new Map(); chainDigest = digest(null);
    stats = { received: 0, applied: 0, repeats: 0, refused: {}, corrections: 0, verdicts: 0, restatements: 0, peak_buffer: 0 };
  }
  const refuse = (reason) => { stats.refused[reason] = (stats.refused[reason] ?? 0) + 1; return { ok: false, reason }; };
  const emit = (e) => { chainDigest = digest([chainDigest, digest(e)]); onEvent?.(e); };
  const limits = { skew_ms: config.skew_ms, max_subjects: config.max_subjects, tick_ms: config.tick_ms };

  /** A chain source without calibration proves nothing, so it cannot use up memory or work either. */
  const stranger = (r) => r.type === "chain" && r.source !== config.replay_source && !Object.hasOwn(calibration.upstreams, `${r.network}|source:${r.source}`);
  /**
   * The clock follows calibrated sources. One record far ahead does not move it,
   * because everything after it would be refused as too late. It waits until a
   * second independent source is as far, or until the host calls advance().
   */
  function moveClock(r, known) {
    const key = `${r.network}|${r.type === "chain" ? `source:${r.source}` : `provider:${r.provider}`}`;
    if (!Object.hasOwn(calibration.upstreams, key) || known <= seen) return;
    const jump = config.jump_ticks * config.tick_ms, group = calibration.upstreams[key], names = [group, r.upstream].filter((x) => x !== null), same = ahead?.names.some((x) => names.includes(x)) ?? false;
    if (known > seen + jump) {
      if (group === null) return;
      if (ahead === null || same || ahead.known <= seen) { ahead = same ? { names: ahead.names, known: Math.min(ahead.known, known) } : { names, known }; return; }
      seen = Math.min(ahead.known, known); ahead = null;
    } else seen = known;
    advance(seen - config.lateness_ms);
  }
  /** Loads records known before the first decision, for example the calibration window. No verdicts. */
  function prime(records) {
    if (stats.received || stats.verdicts) throw new DsiError("refused", "already_started");
    const known = records.filter((r) => recordProblem(r) === null && !stranger(r) && time(r.first_known_at) <= decided).sort(inOrder);
    for (const r of known) applyRecord(state, r, limits);
    return known.length;
  }
  function push(record) {
    stats.received++;
    const problem = recordProblem(record);
    if (problem) return refuse(`malformed:${problem}`);
    if (stranger(record)) return refuse("source_not_calibrated");
    const known = time(record.first_known_at);
    if (known <= decided) return refuse("time_already_decided");
    if (known > seen + config.max_gap_ticks * config.tick_ms) return refuse("time_too_far_ahead");
    const d = recordDigest(record), key = heldAs(record, d);
    if (buffer.has(key)) { stats.repeats++; return { ok: true, repeat: true }; }
    if (buffer.size >= config.max_buffer) return refuse("buffer_full");
    buffer.set(key, { d, known, record }); stats.peak_buffer = Math.max(stats.peak_buffer, buffer.size);
    moveClock(record, known);
    return { ok: true };
  }
  /** Decides every tick up to `until`. */
  function advance(until) { while (decided + config.tick_ms <= until) tick(decided + config.tick_ms); }

  function tick(T) {
    const due = [...buffer.values()].filter((x) => x.known <= T).sort((a, b) => a.known - b.known || compare(a.record.id, b.record.id) || compare(a.d, b.d)), changes = [], ids = new Set();
    for (const { record: r, d } of due) {
      buffer.delete(heldAs(r, d));
      // Two records with one ID: the first in known order wins, whichever arrived first here.
      if (ids.has(`${r.network}|${r.id}`)) { refuse("id_reused"); continue; }
      ids.add(`${r.network}|${r.id}`);
      const res = applyRecord(state, r, limits, d);
      if (res.result === "refused") { refuse(res.reason); continue; }
      stats.applied++;
      if (res.result === "repeat") stats.repeats++;
      if (res.result === "correction" || res.result === "outside_history") { stats.corrections++; changes.push(res); }
      if (res.result === "reorg") changes.push(res);
    }
    decided = T; seen = Math.max(seen, T);
    const byKey = [...state.subjects.keys()].sort(compare);
    for (const key of byKey) {
      const S = state.subjects.get(key), net = state.networks.get(S.network);
      restate(S, net, T, changes.filter((c) => c.subject === key || (c.result === "reorg" && c.network === S.network && usedAny(S, c.orphaned))));
      const v = assess(S, net, { at: T, calibration, config });
      const { valid_now, ...rest } = v, last_valid = valid_now ? { ...valid_now, confirmed_at: iso(T) } : S.last_valid;
      S.last_valid = last_valid;
      S.recent.push({ at: T, digest: v.digest, category: v.category, cause: v.cause, said: said(v), cites: citesOf(v) });
      if (S.recent.length > config.retain_verdicts) { S.recent.shift(); S.dropped = true; }
      stats.verdicts++;
      emit({ kind: "verdict", ...rest, last_valid: last_valid && { ...last_valid, current: Boolean(valid_now) } });
    }
  }

  /** New contents for old readings: recompute the retained verdicts, and say which can no longer be recomputed. */
  function restate(S, net, T, changes) {
    if (!changes.length) return;
    const from = Math.min(...changes.map((c) => c.eff)), causes = changes.map((c) => c.id).sort(compare);
    const say = (e) => { stats.restatements++; emit({ kind: "restatement", subject: S.key, known_by: iso(T), caused_by: causes.slice(0, 32), causes: causes.length, ...e }); };
    if (S.dropped && from < S.recent[0].at) say({ at: null, before: null, after: null, outcome: "not_recomputed", reason: "older_than_retained_verdicts" });
    for (const old of S.recent) {
      if (old.at < from) continue;
      if (old.lost) continue;
      const gaps = { evicted: false }, v = assess(S, net, { at: old.at, known_by: T, calibration, config, gaps }), before = { digest: old.digest, category: old.category, cause: old.cause };
      // Part of what the first verdict rested on is no longer stored. A new answer would rest on less.
      if (gaps.evicted) { old.lost = true; say({ at: iso(old.at), before, after: null, outcome: "not_recomputed", reason: "history_no_longer_stored" }); continue; }
      const cites = citesOf(v), same = said(v) === old.said;
      if (same && cites.join() === old.cites.join()) continue;
      say({ at: iso(old.at), before, after: { digest: v.digest, category: v.category, cause: v.cause, providers: v.providers, evidence: v.evidence, findings: v.findings }, outcome: same ? "same_outcome_new_evidence" : "changed", reason: null });
      Object.assign(old, { digest: v.digest, category: v.category, cause: v.cause, said: said(v), cites });
    }
  }

  return {
    prime, push, advance: (t) => advance(time(t)),
    stats: () => structuredClone(stats),
    /** Digest over every event so far. Equal digests mean equal output. */
    digest: () => chainDigest,
    decided: () => iso(decided),
    size: () => ({ buffer: buffer.size, subjects: state.subjects.size, slots: [...state.subjects.values()].reduce((a, S) => a + Object.values(S.providers).reduce((b, P) => b + P.slots.length, 0), 0) }),
    snapshot() {
      const data = { schema: "dsi.anomaly-snapshot/2", calibration: sealed, state: dehydrate(state), decided, seen, ahead, buffer: [...buffer.values()], stats, chainDigest };
      const text = JSON.stringify(data);
      return JSON.stringify({ digest: digest(text), text });
    },
  };
}
const heldAs = (r, d) => `${r.network}|${r.id}|${d}`;
const citesOf = (v) => [v, ...v.findings].flatMap((f) => f.evidence.map((e) => e.id));
/** Everything a reader would act on: each finding with its cause and providers. */
const said = (v) => [v, ...v.findings].map((f) => `${f.category}/${f.cause}/${f.providers.join("+")}`).join(";");
const usedAny = (S, hashes) => { const set = new Set(hashes); return Object.values(S.providers).some((P) => P.slots.some((s) => s.revs.some((r) => r.block && set.has(r.block.hash)))); };
const inOrder = (a, b) => time(a.first_known_at) - time(b.first_known_at) || compare(a.id, b.id) || compare(recordDigest(a), recordDigest(b));

function open(text, calibration) {
  let box, data;
  try { box = JSON.parse(text); } catch { throw new DsiError("drift", "snapshot_damaged"); }
  if (typeof box?.text !== "string" || digest(box.text) !== box.digest) throw new DsiError("drift", "snapshot_damaged");
  data = JSON.parse(box.text);
  if (data.schema !== "dsi.anomaly-snapshot/2") throw new DsiError("drift", "snapshot_version");
  if (data.calibration !== calibration) throw new DsiError("drift", "snapshot_of_other_calibration");
  return { ...data, state: rehydrate(data.state), buffer: new Map(data.buffer.map((x) => [heldAs(x.record, x.d), x])) };
}
