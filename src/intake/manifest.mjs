// The versioned export manifest (dsi.export-manifest.v1). Checked completely
// before any member is opened.
import { DIGEST, fail, hasExactly, isObj, isUtc, looksLikeDriveId, PRIVATE_LOCATION, sameIdentity, secretKind, SOURCE_KEY, unknownKeys } from "./kit.mjs";
import { unsafePath } from "./zip.mjs";

export const MANIFEST_SCHEMA = "dsi.export-manifest.v1";
export const SOURCE_STATES = Object.freeze(["proposed", "verified", "rejected", "superseded", "unclassified"]);
export const ACCESS = Object.freeze(["programme-internal", "restricted", "withheld", "public"]);
const MEMBER_REQUIRED = ["path", "bytes", "sha256", "source_key", "revision", "modified_at", "parent_key", "access_class", "disposition", "source_state"];
const MEMBER_OPTIONAL = ["original_ids", "supersedes", "aliases", "tabs", "family", "eval_holdout", "attribution"];
const TOP = ["schema", "version", "export_id", "exported_at", "exported_by", "members"];
/** Names of fields that hold a credential in common formats, in any spelling: apiKey, api_key, API-KEY. */
const CREDENTIAL_WORDS = ["token", "secret", "password", "passwd", "credential", "privatekey", "apikey", "clientid"];
function credentialName(key) {
  const parts = key.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z]+/), joined = parts.join("");
  return parts.includes("auth") || CREDENTIAL_WORDS.some((w) => joined.includes(w));
}
/** What the source says about itself. `licence` is a statement by the source. Only a reviewed grant permits a use. */
const ATTRIBUTION = ["author", "publisher", "published_at", "licence"];
const attribution = (a) => a === undefined || (hasExactly(a, ATTRIBUTION) && ATTRIBUTION.every((k) => a[k] === null || (k === "published_at" ? isUtc(a[k]) : typeof a[k] === "string" && a[k].trim() !== "" && a[k].length <= 200)));
const ids = (a) => a === undefined || (Array.isArray(a) && a.length <= 200 && a.every((x) => typeof x === "string" && x && x.length <= 200));

function walk(v, visit, depth = 0) {
  if (depth > 12) fail("manifest_malformed", "too deep");
  if (typeof v === "string") visit(v, false);
  else if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) { if (!Array.isArray(v)) visit(k, true); walk(x, visit, depth + 1); }
}
export function checkManifest(bytes) {
  let m;
  try { m = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)); } catch { fail("manifest_malformed", "not UTF-8 JSON"); }
  walk(m, (s, isKey) => { if (secretKind(s) || (isKey && credentialName(s))) fail("manifest_credential"); });
  if (!hasExactly(m, TOP) || m.schema !== MANIFEST_SCHEMA || m.version !== 1) fail("manifest_malformed", "fields");
  if (!/^[a-z0-9][a-z0-9._-]{2,80}$/.test(m.export_id) || !isUtc(m.exported_at) || typeof m.exported_by !== "string" || !m.exported_by.trim()) fail("manifest_malformed", "header");
  if (!Array.isArray(m.members) || !m.members.length || m.members.length > 5000) fail("manifest_malformed", "members");
  const paths = new Set(); const versions = new Set();
  for (const x of m.members) {
    if (!isObj(x) || MEMBER_REQUIRED.some((k) => !Object.hasOwn(x, k)) || unknownKeys(x, [...MEMBER_REQUIRED, ...MEMBER_OPTIONAL]).length) fail("manifest_malformed", "member fields");
    if (unsafePath(x.path) || x.path.endsWith("/")) fail("member_unsafe_path");
    const p = x.path.normalize("NFC").toLowerCase();
    if (paths.has(p)) fail("member_duplicate_path");
    paths.add(p);
    if (!Number.isSafeInteger(x.bytes) || x.bytes < 0 || !DIGEST.test(x.sha256)) fail("manifest_malformed", "member size or digest");
    if (!SOURCE_KEY.test(x.source_key) || (x.parent_key !== null && !SOURCE_KEY.test(x.parent_key))) fail("manifest_malformed", "source key");
    if (!(DIGEST.test(x.revision) || (/^rev_[A-Za-z0-9_-]{1,80}$/.test(x.revision) && !looksLikeDriveId(x.revision.slice(4))))) fail("manifest_malformed", "revision must be opaque");
    if (x.modified_at !== null && !isUtc(x.modified_at)) fail("manifest_malformed", "modified_at");
    if (!ACCESS.includes(x.access_class) || !["import", "hold"].includes(x.disposition) || !SOURCE_STATES.includes(x.source_state)) fail("manifest_malformed", "classification");
    if (![x.original_ids, x.aliases, x.supersedes].every(ids)) fail("manifest_malformed", "identifiers");
    if (!attribution(x.attribution)) fail("manifest_malformed", "attribution");
    if (x.tabs !== undefined && !(isObj(x.tabs) && Object.values(x.tabs).every((t) => isObj(t) && ["import", "hold", "out-of-scope"].includes(t.disposition) && unknownKeys(t, ["disposition", "id_column", "state_column", "header", "reviewer", "reviewed_at", "hidden_reviewed"]).length === 0))) fail("manifest_malformed", "tabs");
    // The exporter cannot release a tab alone. A second person decides, by name and date.
    for (const t of Object.values(x.tabs ?? {})) if (t.disposition === "import") {
      if (typeof t.reviewer !== "string" || !t.reviewer.trim() || !isUtc(t.reviewed_at)) fail("tab_not_reviewed");
      if (sameIdentity(t.reviewer, m.exported_by)) fail("self_review", "a tab disposition");
    }
    const v = `${x.source_key} ${x.revision}`;
    if (versions.has(v)) fail("member_duplicate_source", "one source revision listed twice");
    versions.add(v);
  }
  walk(m.members.map(({ path, original_ids, aliases, attribution: a }) => ({ path, original_ids, aliases, attribution: a ?? null })), (s) => { if (PRIVATE_LOCATION.test(s)) fail("manifest_private_location"); });
  return m;
}

const STATE_WORDS = Object.freeze({
  verified: ["verified", "confirmed", "validated", "independently verified", "pass", "passed"],
  rejected: ["rejected", "refuted", "disproved", "invalid", "fail", "failed"],
  superseded: ["superseded", "replaced", "obsolete", "withdrawn", "deprecated"],
  proposed: ["proposed", "open", "candidate", "draft", "pending", "in progress", "unverified", "not verified", "partially verified", "provisional"],
});
/** Exact words only. "Not verified" is proposed, and anything unlisted stays unclassified. */
export function sourceState(text) {
  const t = String(text ?? "").normalize("NFKC").trim().toLowerCase().replace(/\s+/g, " ").replace(/[.!]$/, "");
  for (const [state, words] of Object.entries(STATE_WORDS)) if (words.includes(t)) return state;
  return "unclassified";
}
