// Point-in-time records. Every record carries three times:
//   effective_at    when the source says the fact held
//   collected_at    when our collector read it
//   first_known_at  when this exact revision could first be used here
// A decision at time T may use only records with first_known_at <= T.
//
// Two record types share one tape:
//   observation  one provider's reading of one metric of one subject
//   chain        a head, a finalized mark or a reorganization of a network
import { digest } from "../../lib/canonical.mjs";
import { DsiError } from "../../lib/errors.mjs";

export const STATUSES = Object.freeze(["observed", "observed_zero", "no_activity", "missing", "unavailable"]);
export const FINALITY = Object.freeze(["observed", "safe", "finalized", "unknown"]);
export const CHAIN_EVENTS = Object.freeze(["head", "finalized", "reorg"]);
/** linked: hash-linked headers were replayed. reported: a source says so. */
export const BASIS = Object.freeze(["linked", "reported"]);

const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
const HASH = /^0x[0-9a-f]{8,64}$/;
const DECIMAL = /^-?(?:0|[1-9]\d{0,38})(?:\.\d{1,18})?$/;
const OBSERVATION = ["type", "id", "network", "protocol", "subject", "metric", "provider", "upstream", "block", "effective_at", "collected_at", "first_known_at", "revision", "correction_of", "correction_reason", "status", "value", "unit", "decimals", "missing_reason", "completeness", "schema_revision", "model_revision", "finality"];
const CHAIN = ["type", "id", "network", "event", "source", "upstream", "basis", "block", "ancestor", "orphaned", "effective_at", "collected_at", "first_known_at"];

/** Names that every object already has, such as `constructor`, are refused: names are used as keys. */
const id = (v) => typeof v === "string" && v.length <= 128 && ID.test(v) && !(v in Object.prototype);
const nat = (v) => Number.isSafeInteger(v) && v >= 0;
/**
 * Milliseconds, or NaN. Accepts exactly what the shared `utcMillis` accepts, but
 * reads the digits directly: parsing took half of a long replay.
 */
export function time(v) {
  if (typeof v !== "string" || (v.length !== 20 && v.length !== 24) || v[v.length - 1] !== "Z" || v[4] !== "-" || v[7] !== "-" || v[10] !== "T" || v[13] !== ":" || v[16] !== ":" || (v.length === 24 && v[19] !== ".")) return NaN;
  const num = (from, to) => { let n = 0; for (let i = from; i < to; i++) { const d = v.charCodeAt(i) - 48; if (d < 0 || d > 9) return NaN; n = n * 10 + d; } return n; };
  const y = num(0, 4), mo = num(5, 7), d = num(8, 10), h = num(11, 13), mi = num(14, 16), s = num(17, 19), ms = v.length === 24 ? num(20, 23) : 0;
  if (!(y >= 1000 && mo >= 1 && mo <= 12 && d >= 1 && d <= (mo === 2 ? (y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0) ? 29 : 28) : mo === 4 || mo === 6 || mo === 9 || mo === 11 ? 30 : 31) && h <= 23 && mi <= 59 && s <= 59 && ms >= 0)) return NaN;
  return Date.UTC(y, mo - 1, d, h, mi, s, ms);
}
export const iso = (ms) => new Date(ms).toISOString().replace(".000Z", "Z");

const SCALE = 18;
/** Exact fixed-point integer with 18 decimals. */
export function fixed(text) {
  const neg = text.startsWith("-"), [whole, frac = ""] = (neg ? text.slice(1) : text).split(".");
  const n = BigInt(whole + frac.padEnd(SCALE, "0"));
  return neg ? -n : n;
}
const CLAMP = 1_000_000_000n;
/** Change from b to a in parts per million of b, truncated toward zero. A change from zero has no ratio: it reads as the clamp. For levels that pass near zero, `scale` replaces |b|, so that the distance from a to b is the distance from b to a. */
export function ppm(a, b, scale = 0n) {
  if (a === b) return 0;
  if (b === 0n && scale === 0n) return Number(a > 0n ? CLAMP : -CLAMP);
  const size = b < 0n ? -b : b, r = ((a - b) * 1_000_000n) / (scale || size);
  return Number(r > CLAMP ? CLAMP : r < -CLAMP ? -CLAMP : r);
}

function blockProblem(b) {
  if (b === null || typeof b !== "object" || Object.keys(b).sort().join() !== "hash,number,time") return "block";
  return nat(b.number) && HASH.test(b.hash) && !Number.isNaN(time(b.time)) ? null : "block";
}
function shape(r, fields) {
  for (const f of fields) if (!Object.hasOwn(r, f)) return `missing_field:${f}`;
  return Object.keys(r).length === fields.length ? null : "unknown_field";
}

/** Why a record cannot be used, or null. Names only the field, never its content. */
export function recordProblem(r) {
  if (r === null || typeof r !== "object" || Array.isArray(r)) return "malformed";
  if (r.type !== "observation" && r.type !== "chain") return "type";
  const bad = shape(r, r.type === "chain" ? CHAIN : OBSERVATION);
  if (bad) return bad;
  for (const f of ["id", "network"]) if (!id(r[f])) return f;
  if (r.upstream !== null && !id(r.upstream)) return "upstream";
  const e = time(r.effective_at), c = time(r.collected_at), k = time(r.first_known_at);
  if (Number.isNaN(e)) return "effective_at";
  if (Number.isNaN(c)) return "collected_at";
  if (Number.isNaN(k)) return "first_known_at";
  if (k < c) return "known_before_collected";
  return r.type === "chain" ? chainProblem(r) : observationProblem(r);
}
function chainProblem(r) {
  if (!CHAIN_EVENTS.includes(r.event)) return "event";
  if (!id(r.source)) return "source";
  if (!BASIS.includes(r.basis)) return "basis";
  if (blockProblem(r.block)) return "block";
  if (!Array.isArray(r.orphaned) || r.orphaned.length > 256 || !r.orphaned.every((h) => typeof h === "string" && HASH.test(h)) || new Set(r.orphaned).size !== r.orphaned.length) return "orphaned";
  if ((r.event === "reorg") !== (r.orphaned.length > 0)) return "orphaned";
  if (r.event === "reorg" ? !nat(r.ancestor) || r.ancestor >= r.block.number || r.orphaned.includes(r.block.hash) : r.ancestor !== null) return "ancestor";
  return null;
}
function observationProblem(r) {
  for (const f of ["subject", "metric", "provider", "unit", "schema_revision"]) if (!id(r[f])) return f;
  if (r.protocol !== null && !id(r.protocol)) return "protocol";
  if (r.model_revision !== null && !id(r.model_revision)) return "model_revision";
  if (r.block !== null && blockProblem(r.block)) return "block";
  if (!nat(r.revision)) return "revision";
  if (r.revision === 0 ? r.correction_of !== null || r.correction_reason !== null : !id(r.correction_of) || !id(r.correction_reason) || r.correction_of === r.id) return "correction";
  if (!FINALITY.includes(r.finality)) return "finality";
  if (!STATUSES.includes(r.status)) return "status";
  if (!nat(r.decimals) || r.decimals > SCALE) return "decimals";
  const c = r.completeness;
  if (c !== null && (typeof c !== "object" || Object.keys(c).sort().join() !== "expected,received" || !nat(c.received) || !nat(c.expected) || c.expected < 1 || c.received > c.expected)) return "completeness";
  if (r.status === "observed" || r.status === "observed_zero") {
    if (typeof r.value !== "string" || !DECIMAL.test(r.value)) return "value";
    if ((r.value.split(".")[1]?.length ?? 0) > r.decimals) return "decimals";
    if ((fixed(r.value) === 0n) !== (r.status === "observed_zero")) return "zero_not_affirmed";
    return r.missing_reason === null ? null : "missing_reason";
  }
  if (r.value !== null) return "value_on_non_observation";
  return id(r.missing_reason) ? null : "missing_reason";
}
export function assertRecord(r) {
  const p = recordProblem(r);
  if (p) throw new DsiError("usage", "bad_anomaly_record", p);
  return r;
}

export const recordDigest = (r) => digest(r);
/** What a reading says, without when or under which ID it was delivered. Equal facts are repeats. */
export const factDigest = (r) => digest(Object.fromEntries(OBSERVATION.filter((f) => !["id", "collected_at", "first_known_at", "finality"].includes(f)).map((f) => [f, r[f]])));
export const subjectKey = (r) => `${r.network}|${r.subject}|${r.metric}`;
