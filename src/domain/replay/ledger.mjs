// Expected ledger: an independent model of what correct ingestion must leave
// behind. It is bitemporal and append-only.
//
//   observed_at      when the source says the value held
//   known_at         when this ledger learned it (monotonic per ledger)
//   source_revision  the source's own ordering of restatements, which can
//                    arrive out of order
//
// Nothing is overwritten. Corrections, retractions and late rows are new
// facts with their own known_at, so an as-of read can never see them early.
import { canonical, digest, deepFreeze } from "./lib/canonical.mjs";
import { instant, independence } from "./lib/evidence.mjs";
import * as R from "./lib/rational.mjs";

export const STATUSES = Object.freeze(["observed", "observed_zero", "unavailable", "missing", "disputed", "withheld"]);
const VALUED = new Set(["observed", "observed_zero"]);
const ID = ["source_id", "partition", "subject_id", "event_id", "observed_at"];

/** Why an item cannot be stored, or null. A bare zero must be affirmed by status observed_zero. */
export function itemProblem(i) {
  if (!i || typeof i !== "object") return "malformed";
  for (const k of ID) if (typeof i[k] !== "string" || !i[k]) return `missing_${k}`;
  try { instant(i.observed_at); } catch { return "bad_observed_at"; }
  if (!Number.isSafeInteger(i.source_revision) || i.source_revision < 1) return "bad_source_revision";
  if (!STATUSES.includes(i.status)) return "bad_status";
  if (typeof i.raw_digest !== "string" || !/^[0-9a-f]{64}$/.test(i.raw_digest)) return "missing_raw_digest";
  if (VALUED.has(i.status)) {
    let v; try { v = R.parse(i.value); } catch { return "bad_value"; }
    if ((v.n === 0n) !== (i.status === "observed_zero")) return "zero_status_mismatch";
  } else if (i.value !== null) return "value_on_non_observation";
  else if (!i.reason) return "missing_reason";
  return null;
}
const keyOf = (i) => canonical([...ID.map((k) => i[k]), i.chain_ref ?? null]);
const FACT = [...ID, "chain_ref", "source_revision", "status", "value", "reason", "raw_digest", "upstream_group", "licence", "owner"];
/** One moment has one spelling, so ".000Z" and "Z" are the same observation. */
const factOf = (i) => ({ ...Object.fromEntries(FACT.map((k) => [k, i[k] ?? null])), observed_at: new Date(instant(i.observed_at)).toISOString().replace(".000Z", "Z") });

export function createLedger({ maxAgeSeconds, allowedLicences }) {
  if (!Number.isSafeInteger(maxAgeSeconds) || maxAgeSeconds < 0) throw new TypeError("max_age_required");
  if (!Array.isArray(allowedLicences)) throw new TypeError("allowed_licences_required");
  let state = { rows: [], retractions: [], attempts: {}, dead: [], checkpoints: {}, runs: [], clock: null };

  function tick(s, t) { const v = instant(t, "known_at"); if (s.clock !== null && v < s.clock) throw new RangeError("known_at_went_backwards"); s.clock = v; }

  const byKey = new Map(); // key -> its rows. Rows are only ever added, so this never needs repair.

  /** All-or-nothing: everything new is collected first and joined in one step at the end. `interruptAfter` injects a crash after that many writes. */
  function deliver({ attempt_id, known_at, items, checkpoint, interruptAfter = Infinity }) {
    const next = { rows: [], dead: [], clock: state.clock }, added = new Map();
    let writes = 0;
    const wrote = () => { if (++writes > interruptAfter) throw new Error("injected_interruption"); };
    const facts = items.map((i) => (itemProblem(i) ? { bad: itemProblem(i), raw: digest(i ?? null) } : factOf(i)));
    const batch = digest(facts.map(canonical).sort());
    const prior = state.attempts[attempt_id];
    if (prior) return prior.batch === batch ? { result: "replayed", counts: { ...prior.counts } } : { result: "refused", reason: "attempt_id_reused" };
    tick(next, known_at);
    const counts = { new: 0, revision: 0, duplicate: 0, late_revision: 0, dead: 0 };
    // Work in a canonical order, so arrival order inside a batch cannot matter.
    for (const f of [...facts].sort((a, b) => (canonical(a) < canonical(b) ? -1 : 1))) {
      if (f.bad) { counts.dead++; next.dead.push({ attempt_id, known_at, reason: f.bad, raw: f.raw }); wrote(); continue; }
      const key = keyOf(f), revs = [...(byKey.get(key) ?? []), ...(added.get(key) ?? [])];
      const same = revs.find((r) => r.fact.source_revision === f.source_revision);
      if (same) {
        if (canonical(same.fact) === canonical(f)) counts.duplicate++;
        else { counts.dead++; next.dead.push({ attempt_id, known_at, reason: "conflicting_revision", raw: digest(f) }); wrote(); }
        continue;
      }
      const newest = Math.max(0, ...revs.map((r) => r.fact.source_revision));
      if (!revs.length) counts.new++; else if (f.source_revision > newest) counts.revision++; else counts.late_revision++;
      const row = { key, known_at, fact: structuredClone(f), fact_digest: digest(f) }; next.rows.push(row); if (added.has(key)) added.get(key).push(row); else added.set(key, [row]); wrote();
    }
    wrote(); // the attempt
    const cursor = checkpoint && structuredClone(checkpoint.cursor); if (checkpoint) wrote();
    // Nothing below can fail, so a crash above leaves no trace.
    for (const row of next.rows) state.rows.push(row);
    for (const [key, rows] of added) { if (byKey.has(key)) byKey.get(key).push(...rows); else byKey.set(key, rows); }
    for (const d of next.dead) state.dead.push(d);
    state.attempts[attempt_id] = { batch, counts: { ...counts } }; state.clock = next.clock;
    if (checkpoint) state.checkpoints[checkpoint.stream] = cursor;
    return { result: counts.dead ? (counts.dead === facts.length ? "failed" : "partial") : "applied", counts };
  }

  /** Chain references orphaned as known at a time. The latest mark for a reference wins. */
  const goneAt = (now) => { const m = new Map(); for (const r of state.retractions) if (instant(r.known_at) <= now) m.set(canonical(r.chain_ref), r.orphaned); return new Set([...m].filter(([, o]) => o).map(([k]) => k)); };
  function mark({ chain_ref, known_at, reason }, orphaned) {
    const next = structuredClone(state); tick(next, known_at);
    if (goneAt(Infinity).has(canonical(chain_ref)) === orphaned) return { result: "duplicate" };
    next.retractions.push({ chain_ref, known_at, reason, orphaned }); state = next;
    return { result: "applied" };
  }
  /** Mark a chain reference as orphaned from known_at onward. Idempotent. */
  const retract = (r) => mark(r, true);
  /** The same block became canonical again. Its rows count from known_at onward. */
  const restore = (r) => mark(r, false);

  /** Current revision of each observation, as this ledger would have answered at `asOf`. */
  function visible(asOf, filter = () => true) {
    const now = instant(asOf, "as_of"), best = new Map();
    const gone = goneAt(now);
    for (const r of state.rows) {
      if (instant(r.known_at) > now || instant(r.fact.observed_at) > now || !filter(r.fact)) continue;
      if (r.fact.chain_ref && gone.has(canonical(r.fact.chain_ref))) continue;
      const b = best.get(r.key);
      if (!b || r.fact.source_revision > b.fact.source_revision) best.set(r.key, r);
    }
    return [...best.values()];
  }

  /** One source's latest value for a subject. Always says how old it is. */
  function read({ source_id, partition, subject_id, asOf }) {
    const rows = visible(asOf, (f) => f.source_id === source_id && f.partition === partition && f.subject_id === subject_id);
    if (!rows.length) return deepFreeze({ status: "missing", value: null, reason: "never_observed", as_of: asOf });
    rows.sort((a, b) => instant(b.fact.observed_at) - instant(a.fact.observed_at) || (a.key > b.key ? -1 : 1)); // newest first; two events at one instant are decided by the event key
    const latest = rows[0];
    const f = latest.fact, age = Math.floor((instant(asOf) - instant(f.observed_at)) / 1000);
    const head = { as_of: asOf, observed_at: f.observed_at, known_at: latest.known_at, age_seconds: age, source_revision: f.source_revision, evidence: latest.fact_digest, raw_digest: f.raw_digest };
    if (!allowedLicences.includes(f.licence)) return deepFreeze({ status: "withheld", value: null, reason: "licence_not_allowed", ...head });
    if (!VALUED.has(f.status)) {
      // A failed read stays a failure. The last real value is offered beside it, labelled with its own age.
      const prev = rows.find((r) => VALUED.has(r.fact.status));
      return deepFreeze({ status: f.status, value: null, reason: f.reason, ...head, last_known: prev && allowedLicences.includes(prev.fact.licence) ? { value: prev.fact.value, observed_at: prev.fact.observed_at, age_seconds: Math.floor((instant(asOf) - instant(prev.fact.observed_at)) / 1000) } : null });
    }
    if (age > maxAgeSeconds) return deepFreeze({ status: "stale", value: null, reason: "older_than_max_age", ...head, last_known: { value: f.value, observed_at: f.observed_at, age_seconds: age } });
    return deepFreeze({ status: f.status, value: f.value, ...head });
  }

  // ---- cohorts ----
  /**
   * manifest: { partitions: { name: subject ids, or how many subjects } }, or
   * null when it never arrived. A subject is present only if some source
   * currently reads as a value: a failure, a stale or a withheld read is absent.
   */
  function publish({ run_id, known_at, asOf, manifest }) {
    const next = structuredClone(state); tick(next, known_at);
    if (instant(asOf, "as_of") > instant(known_at)) throw new RangeError("as_of_after_known_at");
    const problems = [];
    if (next.runs.some((r) => r.run_id === run_id && r.complete)) return { result: "duplicate" };
    if (!manifest) problems.push("manifest_missing");
    else if (!Object.keys(manifest.partitions).length) problems.push("manifest_empty");
    const members = [];
    for (const [p, want] of Object.entries(manifest?.partitions ?? {})) {
      const named = Array.isArray(want), need = named ? new Set(want).size : want, present = new Set();
      if (!Number.isSafeInteger(need) || need < 1) { problems.push(`partition_expects_nothing:${p}`); continue; }
      const pairs = new Map(visible(asOf, (f) => f.partition === p).map((r) => [canonical([r.fact.source_id, r.fact.subject_id]), r.fact]));
      for (const f of pairs.values()) { const x = read({ source_id: f.source_id, partition: p, subject_id: f.subject_id, asOf }); if (VALUED.has(x.status)) { present.add(f.subject_id); members.push(x.evidence); } }
      const absent = named ? want.filter((w) => !present.has(w)) : [], extra = named ? [...present].filter((x) => !want.includes(x)) : [];
      if (present.size !== need || absent.length || extra.length) problems.push(`partition_incomplete:${p}:${present.size - extra.length}/${need}`);
    }
    next.runs.push({ run_id, known_at, as_of: asOf, complete: !problems.length, problems, members: members.sort(), digest: problems.length ? null : digest(members) }); // sorted first, so the digest does not depend on order
    state = next;
    return { result: problems.length ? "incomplete" : "published", problems };
  }
  /** The last complete cohort known at asOf, its age, and any newer failure. */
  function currentCohort(asOf) {
    const now = instant(asOf), known = state.runs.filter((r) => instant(r.known_at) <= now);
    // The newest data wins, not the newest publication: a backfill of an old period never takes over.
    const done = known.filter((r) => r.complete).reduce((a, r) => (a && instant(a.as_of) > instant(r.as_of) ? a : r), null);
    const failed = known.filter((r) => !r.complete && (!done || instant(r.as_of) > instant(done.as_of) || (instant(r.as_of) === instant(done.as_of) && known.indexOf(r) > known.indexOf(done))));
    const gone = goneAt(now), members = new Set(done?.members), retracted = state.rows.filter((r) => members.has(r.fact_digest) && r.fact.chain_ref && gone.has(canonical(r.fact.chain_ref))).length;
    return deepFreeze({ cohort: done && structuredClone(done), age_seconds: done ? Math.floor((now - instant(done.as_of)) / 1000) : null, retracted_members: retracted, newer_incomplete: failed.map((r) => ({ run_id: r.run_id, problems: [...r.problems] })) });
  }

  return {
    deliver, retract, restore, read, publish, currentCohort, visible,
    checkpoint: (stream) => state.checkpoints[stream] ?? null,
    /** Order-independent digest of facts and retractions; excludes when and by which attempt they came. */
    economicDigest: () => digest({ facts: state.rows.map((r) => r.fact_digest).sort(), retractions: [...goneAt(Infinity)].sort() }),
    counts: () => ({ rows: state.rows.length, dead: state.dead.length, retractions: state.retractions.length }),
    dead: () => structuredClone(state.dead),
  };
}

/**
 * Compare one quantity across sources. Feeds with a common upstream count
 * once. Agreement needs two independent groups; tolerance is relative, exact.
 */
export function corroborate(readings, { tolerance }) {
  const usable = readings.filter((r) => VALUED.has(r.status));
  const ind = independence(usable.map((r) => ({ id: r.source_id, upstream_group: r.upstream_group })));
  if (!usable.length) return { status: "missing", ...ind };
  const vs = usable.map((r) => R.parse(r.value)), lo = vs.reduce(R.min), hi = vs.reduce(R.max);
  const scale = R.max(R.absr(lo), R.absr(hi));
  const spread = scale.n === 0n ? R.ZERO : R.div(R.sub(hi, lo), scale);
  const agree = R.cmp(spread, R.parse(tolerance)) <= 0;
  return { status: !agree ? "disputed" : ind.independent_groups >= 2 ? "corroborated" : "single_source", relative_spread: R.toString(spread), low: R.toString(lo), high: R.toString(hi), ...ind };
}

/** Follow normalized evidence back to its raw bytes. */
export function traceLineage(row, rawStore) {
  const raw = rawStore.get(row.fact.raw_digest);
  if (raw === undefined) return { intact: false, reason: "raw_missing" };
  return digest(raw) === row.fact.raw_digest ? { intact: true } : { intact: false, reason: "raw_altered" };
}
