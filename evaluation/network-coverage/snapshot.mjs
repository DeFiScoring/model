// Validation of a ranked-asset snapshot, and selection of what was known at a point in time.
//
// A row is refused when it cannot support a calculation. A missing market cap
// is a stated fact (`missing` with a reason), never a blank and never a zero.
// Messages name a field and a row number. They never repeat row content,
// because real rows can be licensed data.
import { DsiError } from "../../src/lib/errors.mjs";
import { compare, digest } from "../../src/lib/canonical.mjs";

export const SCHEMA = "dsi.coverage-snapshot/1";
export const NATIVE = Object.freeze(["native_l1", "native_l2_gas"]);
/** A claim represents another asset, so counting both counts the same value twice. */
export const CLAIMS = Object.freeze(["wrapped", "liquid_staking"]);
export const CLASSES = Object.freeze([...NATIVE, ...CLAIMS, "stablecoin", "protocol_token", "unknown"]);
export const RIGHTS = Object.freeze(["synthetic", "public", "unreviewed", "restricted"]);
export const UNKNOWN = "unknown";

const refuse = (code, row = null, field = null) => { throw new DsiError("usage", code, [field, row === null ? null : `row ${row}`].filter(Boolean).join(" at ")); };
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const ID = /^[a-z0-9][a-z0-9._:/-]{0,127}$/; // one spelling per identity: lower case, no spaces
const DECIMAL = /^(?:0|[1-9]\d{0,39})(?:\.\d{1,18})?$/;
const HEX64 = /^[0-9a-f]{64}$/;
const INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;

/** Whole seconds in UTC. Refuses dates that do not exist, such as 30 February. */
export function instant(v, row = null, field = "time") {
  const ms = typeof v === "string" && INSTANT.test(v) ? Date.parse(v) : NaN;
  if (!Number.isFinite(ms) || new Date(ms).toISOString() !== v.replace("Z", ".000Z")) refuse("bad_time", row, field);
  return ms / 1000;
}
const exactKeys = (o, required, optional, row) => {
  for (const k of required) if (!Object.hasOwn(o, k)) refuse("missing_field", row, k);
  for (const k of Object.keys(o)) if (!required.includes(k) && !optional.includes(k)) refuse("unknown_field", row);
};

/** A decimal string as an integer number of 10^-18 units. */
export function units(v, row = null, field = "value") {
  if (typeof v !== "string" || !DECIMAL.test(v)) refuse("bad_decimal", row, field);
  const [i, f = ""] = v.split(".");
  return BigInt(i + f.padEnd(18, "0"));
}

function parseCap(cap, row) {
  if (!isObject(cap)) refuse("bad_market_cap", row, "market_cap");
  if (cap.status === "observed") { exactKeys(cap, ["status", "value"], [], row); return units(cap.value, row, "market_cap"); }
  if (cap.status !== "missing") refuse("bad_market_cap", row, "market_cap");
  exactKeys(cap, ["status", "reason"], [], row);
  if (typeof cap.reason !== "string" || !ID.test(cap.reason)) refuse("missing_needs_reason", row, "market_cap");
  return null;
}

export function parseSnapshot(s) {
  if (!isObject(s) || s.schema !== SCHEMA) refuse("bad_schema");
  exactKeys(s, ["schema", "currency", "sources", "rows"], [], null);
  if (s.currency !== "USD") refuse("bad_currency");
  if (!Array.isArray(s.sources) || !s.sources.length || !Array.isArray(s.rows) || !s.rows.length) refuse("empty_snapshot");
  const sources = new Map();
  Array.from(s.sources).forEach((x, i) => {
    if (!isObject(x)) refuse("bad_source", i, "sources");
    exactKeys(x, ["id", "raw_sha256", "retrieved_at", "rights"], [], i);
    if (typeof x.id !== "string" || !ID.test(x.id) || typeof x.raw_sha256 !== "string" || !HEX64.test(x.raw_sha256) || !RIGHTS.includes(x.rights)) refuse("bad_source", i, "sources");
    if (sources.has(x.id)) refuse("duplicate_source", i, "sources");
    sources.set(x.id, { ...x, retrieved: instant(x.retrieved_at, i, "retrieved_at") });
  });
  const seen = new Set();
  const rows = Array.from(s.rows, (r, i) => { // Array.from also visits holes
    if (!isObject(r)) refuse("bad_row", i);
    exactKeys(r, ["asset_id", "asset_class", "home_network", "family", "market_cap", "effective_at", "first_known_at", "revision", "source_id"], ["rank", "represents"], i);
    for (const k of ["asset_id", "home_network", "family"]) if (typeof r[k] !== "string" || !ID.test(r[k])) refuse("bad_identity", i, k);
    if (!CLASSES.includes(r.asset_class)) refuse("bad_asset_class", i, "asset_class");
    if (!Number.isSafeInteger(r.revision) || r.revision < 1) refuse("bad_revision", i, "revision");
    if (Object.hasOwn(r, "rank") && (!Number.isSafeInteger(r.rank) || r.rank < 1)) refuse("bad_rank", i, "rank");
    if (CLAIMS.includes(r.asset_class)) { if (typeof r.represents !== "string" || !ID.test(r.represents) || r.represents === r.asset_id) refuse("claim_needs_underlying", i, "represents"); }
    else if (Object.hasOwn(r, "represents")) refuse("unexpected_underlying", i, "represents");
    const src = typeof r.source_id === "string" ? sources.get(r.source_id) : null;
    if (!src) refuse("unknown_source", i, "source_id");
    const effective = instant(r.effective_at, i, "effective_at"), known = instant(r.first_known_at, i, "first_known_at");
    if (known < effective) refuse("known_before_effective", i, "first_known_at");
    if (known < src.retrieved) refuse("known_before_retrieved", i, "first_known_at");
    const key = `${r.asset_id}|${effective}|${r.revision}`;
    if (seen.has(key)) refuse("duplicate_observation", i, "asset_id");
    seen.add(key);
    if (r.home_network === UNKNOWN && r.family !== UNKNOWN) refuse("family_without_network", i, "family");
    return { at: i, id: r.asset_id, class: r.asset_class, network: r.home_network, family: r.family, cap: parseCap(r.market_cap, i), gap: r.market_cap.reason ?? null, effective, known, revision: r.revision, source: r.source_id, rank: r.rank ?? null, represents: r.represents ?? null, digest: digest(r) };
  });
  rows.sort((a, b) => compare(a.id, b.id) || a.effective - b.effective || a.revision - b.revision);
  return { sources, rows, digest: digest([...rows.map((r) => r.digest), ...s.sources.map(digest).sort(compare)]) };
}

/**
 * One row per asset as it was known at `known_by`, for the state at `as_of`.
 * The newest effective time wins, then the highest source revision. Arrival
 * order never decides, so an old revision that arrives late changes nothing.
 */
export function asKnown(parsed, { as_of, known_by, max_age_s }) {
  const at = instant(as_of, null, "as_of"), by = instant(known_by, null, "known_by");
  if (!Number.isSafeInteger(max_age_s) || max_age_s < 0) refuse("bad_max_age");
  if (by < at) refuse("known_by_before_as_of");
  const pick = new Map();
  for (const r of parsed.rows) if (r.effective <= at && r.known <= by) pick.set(r.id, r); // rows are sorted, so the last one wins
  const rows = [...pick.values()].map((r) => (at - r.effective > max_age_s && r.cap !== null ? { ...r, cap: null, gap: "stale" } : r));
  // One network has one family, among the rows in use. Two would let an asset be covered or not by
  // accident. A row that nobody knew yet must not decide this either.
  const families = new Map();
  for (const r of rows) {
    if (r.network === UNKNOWN) continue;
    if (families.has(r.network) && families.get(r.network) !== r.family) refuse("network_has_two_families", r.at, "family");
    families.set(r.network, r.family);
  }
  const never = [...new Set(parsed.rows.map((r) => r.id))].filter((id) => !pick.has(id));
  return { rows, families, not_yet_known: never };
}
