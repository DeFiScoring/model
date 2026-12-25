// Independent reference for "how much market value sits on networks we can read".
//
// Every ratio is an exact fraction of integers. Decimals are for display. The
// result is research evidence: it is not a score, and it admits no network.
import { DsiError } from "../../src/lib/errors.mjs";
import { compare, digest } from "../../src/lib/canonical.mjs";
import { CLAIMS, NATIVE, UNKNOWN, asKnown, parseSnapshot } from "./snapshot.mjs";

export const VERSION = "dsi.network-coverage/1";
const refuse = (code) => { throw new DsiError("usage", code); };
const gcd = (a, b) => { while (b) [a, b] = [b, a % b]; return a; };
const sum = (rows) => rows.reduce((a, r) => a + r.cap, 0n);

/** n/d as a lowest-terms string plus twelve decimals, rounded half to even. */
export function ratio(n, d) {
  const g = gcd(n, d) || 1n, scale = 10n ** 12n;
  let q = (n * scale) / d;
  const twice = 2n * ((n * scale) % d);
  if (twice > d || (twice === d && q % 2n === 1n)) q++;
  const t = q.toString().padStart(13, "0");
  return { exact: `${n / g}/${d / g}`, decimal: `${t.slice(0, -12)}.${t.slice(-12)}` };
}

export const COHORTS = Object.freeze({
  native: (r) => NATIVE.includes(r.class),
  all: () => true,
  without_claims: (r) => !CLAIMS.includes(r.class), // wrapped and staked assets repeat the value of what they represent
});

function parseScenarios(list, families) {
  if (!Array.isArray(list) || !list.length) refuse("no_scenarios");
  const ids = new Set(), known = new Set(families.values());
  return Array.from(list, (s) => {
    const nets = s?.networks, fams = s?.families;
    if (typeof s?.id !== "string" || !s.id || ids.has(s.id) || !Array.isArray(nets) || !Array.isArray(fams) || [...nets, ...fams].some((x) => typeof x !== "string" || !x || x === UNKNOWN) || Object.keys(s).length !== 3) refuse("bad_scenario");
    ids.add(s.id);
    // A misspelled name would silently cover nothing, so it is reported.
    return { id: s.id, nets: new Set(nets), fams: new Set(fams), absent: [...nets.filter((n) => !families.has(n)), ...fams.filter((f) => !known.has(f))].sort(compare) };
  });
}

function cohortResult(rows, scenarios, { top_n }) {
  const withheld = (reason, ids = []) => ({ status: "withheld", reason, ids: [...ids].sort(compare) });
  if (!rows.length) return withheld("empty_cohort");
  const missing = rows.filter((r) => r.cap === null);
  let members = rows;
  if (top_n !== null) {
    if (missing.length) return withheld("rank_needs_every_cap", missing.map((r) => r.id));
    if (rows.length < top_n) return withheld("fewer_assets_than_requested");
    const ranked = [...rows].sort((a, b) => (a.cap === b.cap ? compare(a.id, b.id) : a.cap > b.cap ? -1 : 1));
    const last = ranked[top_n - 1].cap;
    if (ranked.length > top_n && ranked[top_n].cap === last) return withheld("tie_at_cutoff", ranked.filter((r) => r.cap === last).map((r) => r.id));
    members = ranked.slice(0, top_n);
  }
  const covers = (s, r) => s.nets.has(r.network) || s.fams.has(r.family); // a scenario cannot name `unknown`
  const counts = scenarios.map((s) => ({ id: s.id, assets: members.filter((r) => covers(s, r)).length, absent_names: s.absent }));
  const base = { assets: members.length, unknown_home: members.filter((r) => r.network === UNKNOWN).map((r) => r.id).sort(compare), observed_zero: members.filter((r) => r.cap === 0n).map((r) => r.id).sort(compare) };
  if (missing.length) return { ...withheld("missing_market_cap", missing.map((r) => r.id)), ...base, gaps: missing.map((r) => ({ id: r.id, reason: r.gap })).sort((a, b) => compare(a.id, b.id)), scenarios: counts };
  const total = sum(members);
  if (total === 0n) return { ...withheld("zero_denominator"), ...base, scenarios: counts };
  const unknown = sum(members.filter((r) => r.network === UNKNOWN)), byFamily = new Map();
  for (const r of members) byFamily.set(r.family, (byFamily.get(r.family) ?? 0n) + r.cap);
  return {
    status: "computed", ...base,
    scenarios: scenarios.map((s, i) => {
      const got = sum(members.filter((r) => covers(s, r)));
      // An unknown home could be a covered network, so the share is a range until it is resolved.
      return { ...counts[i], share: ratio(got, total), at_most: ratio(got + unknown, total) };
    }),
    families: [...byFamily].sort((a, b) => (a[1] === b[1] ? compare(a[0], b[0]) : a[1] > b[1] ? -1 : 1)).map(([family, cap]) => ({ family, share: ratio(cap, total) })),
  };
}

/** Supplied ranks that contradict the caps. They never enter a share; they show that the input disagrees with itself. */
function rankConflicts(rows) {
  const r = rows.filter((x) => x.rank !== null && x.cap !== null).sort((a, b) => a.rank - b.rank || compare(a.id, b.id)), out = new Set();
  let floor = null, group = null; // floor: the lowest cap among all better ranks
  for (const x of r) {
    if (group === null || x.rank !== group.rank) { if (group !== null && (floor === null || group.low < floor)) floor = group.low; group = { rank: x.rank, cap: x.cap, low: x.cap }; }
    if (x.cap < group.low) group.low = x.cap;
    if ((floor !== null && x.cap > floor) || x.cap !== group.cap) out.add(x.id);
  }
  return [...out].sort(compare);
}

/**
 * query: { as_of, known_by, max_age_s, top_n, scenarios: [{ id, networks, families }] }
 * as_of is the time the figures describe; known_by is when they were available.
 */
export function coverage(snapshot, query) {
  const parsed = parseSnapshot(snapshot);
  if (query === null || typeof query !== "object" || Array.isArray(query)) refuse("bad_query");
  if (Object.keys(query).some((k) => !["as_of", "known_by", "max_age_s", "top_n", "scenarios"].includes(k))) refuse("unknown_query_field"); // a misspelled option would be ignored
  const { top_n = null } = query;
  if (top_n !== null && (!Number.isSafeInteger(top_n) || top_n < 1)) refuse("bad_top_n");
  const { rows, families, not_yet_known } = asKnown(parsed, query), scenarios = parseScenarios(query.scenarios, families);
  // A row of unknown class may or may not be native. Guessing would move the denominator.
  const unclassified = rows.filter((r) => r.class === UNKNOWN).map((r) => r.id).sort(compare), cohorts = {};
  for (const [name, member] of Object.entries(COHORTS)) {
    cohorts[name] = name !== "all" && unclassified.length ? { status: "withheld", reason: "unknown_asset_class", ids: unclassified } : cohortResult(rows.filter(member), scenarios, { top_n });
  }
  const present = new Set(rows.map((r) => r.id));
  const used = [...new Set(rows.map((r) => r.source))].sort(compare).map((id) => { const { raw_sha256, retrieved_at, rights } = parsed.sources.get(id); return { id, raw_sha256, retrieved_at, rights }; });
  const body = {
    schema: VERSION, purpose: "research", admits_network: false,
    query: { as_of: query.as_of, known_by: query.known_by, max_age_s: query.max_age_s, top_n, scenarios: digest(query.scenarios) },
    snapshot_digest: parsed.digest, rows_digest: digest(rows.map((r) => r.digest)), sources: used,
    may_publish_figures: used.length > 0 && used.every((s) => s.rights === "synthetic" || s.rights === "public"),
    not_yet_known, rank_conflicts: rankConflicts(rows),
    // `without_claims` drops these although the asset behind them is not in the snapshot, so it understates value.
    claims_without_underlying: rows.filter((r) => r.represents !== null && !present.has(r.represents)).map((r) => r.id).sort(compare), cohorts,
  };
  return { ...body, digest: digest(body) };
}
