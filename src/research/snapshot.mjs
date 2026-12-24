// Compares two offline snapshots of the sources that we follow. Nothing here fetches anything.
import { canonical, compare, digest } from "../lib/canonical.mjs";
import { DIGEST, fail, hasExactly, isObj, isUtc, normalizeText, PRIVATE_LOCATION, utcMs } from "../intake/kit.mjs";

const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/, id = (x) => typeof x === "string" && x.length <= 128 && ID.test(x);
const date = (x) => x === null || isUtc(x);
const SOURCE = ["id", "record_id", "protocol_id", "title", "url", "first_party", "upstream_group", "version", "digest", "published_at", "retrieved_at", "last_verified_at", "rights", "facts"];
export const RIGHTS = Object.freeze(["cleared", "metadata-only", "unknown", "refused"]);

/** A snapshot: { schema: "dsi.source-snapshot.v1", id, taken_at, sources }. facts: [{ subject, name, value }]. */
export function checkSnapshot(s) {
  const bad = (what) => fail("snapshot_malformed", what), seen = new Set();
  if (!hasExactly(s, ["schema", "id", "taken_at", "sources"]) || s.schema !== "dsi.source-snapshot.v1" || !id(s.id) || !isUtc(s.taken_at) || !Array.isArray(s.sources)) bad("fields");
  for (const [i, x] of s.sources.entries()) {
    const no = (what) => bad(`source ${i}: ${what}`);
    if (!hasExactly(x, SOURCE) || !id(x.id) || seen.has(x.id) || !(x.record_id === null || id(x.record_id)) || !id(x.protocol_id) || !id(x.upstream_group)) no("identity");
    if (typeof x.title !== "string" || typeof x.version !== "string" || !DIGEST.test(x.digest) || typeof x.first_party !== "boolean") no("fields");
    if (x.url !== null && !(typeof x.url === "string" && URL.canParse(x.url) && new URL(x.url).protocol === "https:" && !new URL(x.url).username)) no("url");
    if (x.url !== null && PRIVATE_LOCATION.test(x.url)) no("private location");
    if (!date(x.published_at) || !isUtc(x.retrieved_at) || !date(x.last_verified_at) || utcMs(x.retrieved_at) > utcMs(s.taken_at)) no("dates");
    if (!hasExactly(x.rights, ["status", "expires_at"]) || !RIGHTS.includes(x.rights.status) || !date(x.rights.expires_at)) no("rights");
    if (!Array.isArray(x.facts) || x.facts.some((f) => !hasExactly(f, ["subject", "name", "value"]) || !id(f.subject) || !id(f.name) || isObj(f.value) || f.value === undefined)) no("facts");
    seen.add(x.id);
  }
  return s;
}
export const rightsAt = (source, at) => (source.rights.status !== "cleared" ? source.rights.status : source.rights.expires_at !== null && utcMs(source.rights.expires_at) <= utcMs(at) ? "expired" : "cleared");

/** One document published in several places counts once. */
const originOf = (s) => `${s.upstream_group} ${s.digest}`;

/**
 * Changes between two snapshots. withdrawn: source or record IDs that no longer count.
 * A changed version is only a reason to look. It never replaces the old evidence.
 */
export function diffSnapshots(before, after, { withdrawn = [] } = {}) {
  checkSnapshot(before); checkSnapshot(after);
  if (utcMs(after.taken_at) < utcMs(before.taken_at)) fail("snapshots_out_of_order");
  const gone = new Set(withdrawn), live = (s) => s.sources.filter((x) => !gone.has(x.id) && !gone.has(x.record_id)).sort((a, b) => compare(a.id, b.id));
  const old = live(before), now = live(after), was = new Map(old.map((s) => [s.id, s])), is = new Set(now.map((s) => s.id)), changes = [], reported = new Map();
  const report = (kind, s, extra = {}) => {
    // Mirrors of one origin give one change with several source IDs.
    const key = `${kind} ${originOf(s)}`, first = reported.get(key);
    if (first) { first.source_ids.push(s.id); return; }
    const c = { kind, source_ids: [s.id], upstream_group: s.upstream_group, protocol_id: s.protocol_id, to: { version: s.version, digest: s.digest }, ...extra };
    reported.set(key, c); changes.push(c);
  };
  for (const s of now) {
    const p = was.get(s.id);
    if (!p) {
      const twin = old.find((x) => !is.has(x.id) && (x.digest === s.digest || (x.url !== null && x.url === s.url)));
      if (twin) report("possible_rename", s, { from: { source_id: twin.id, protocol_id: twin.protocol_id } });
      else if (!old.some((x) => originOf(x) === originOf(s))) report("added", s);
      continue;
    }
    // A mirror that catches up with an origin we already have is not news. A first-party source that goes back is.
    const known = !s.first_party && p.digest !== s.digest && old.some((x) => originOf(x) === originOf(s));
    if (!known && (p.digest !== s.digest || p.version !== s.version)) report("changed", s, { from: { version: p.version, digest: p.digest }, facts: factChanges(p, s) });
    if (rightsAt(p, before.taken_at) === "cleared" && !["cleared", "expired"].includes(rightsAt(s, after.taken_at))) report("rights_changed", s, { from: { status: p.rights.status } });
    if (p.upstream_group !== s.upstream_group || (p.published_at !== s.published_at && p.digest === s.digest && p.version === s.version)) report("provenance_changed", s, { from: { upstream_group: p.upstream_group, published_at: p.published_at } });
    if (p.protocol_id !== s.protocol_id || normalizeText(p.title) !== normalizeText(s.title)) report("renamed", s, { from: { source_id: p.id, protocol_id: p.protocol_id } });
  }
  for (const s of old) if (!is.has(s.id) && !changes.some((c) => c.kind === "possible_rename" && c.from.source_id === s.id)) report("missing", s);
  return { schema: "dsi.snapshot-diff.v1", from: digest(before), to: digest(after), changes, conflicts: factConflicts(now) };
}
function factChanges(a, b) {
  const key = (f) => `${f.subject} ${f.name}`, old = new Map(a.facts.map((f) => [key(f), f]));
  return b.facts.filter((f) => !old.has(key(f)) || old.get(key(f)).value !== f.value).map((f) => ({ subject: f.subject, name: f.name }));
}
/** Facts for which sources give different values. One group in independent_groups means two copies of one origin. No value is preferred, and a newer date does not win. */
function factConflicts(sources) {
  const facts = new Map();
  for (const s of sources) for (const f of s.facts) { const k = canonical([f.subject, f.name]); facts.set(k, [...(facts.get(k) ?? []), { source_id: s.id, group: s.upstream_group, value: f.value, protocol_id: s.protocol_id }]); }
  return [...facts].filter(([, v]) => new Set(v.map((x) => canonical(x.value))).size > 1).sort((a, b) => compare(a[0], b[0])).map(([k, v]) => {
    const [subject, name] = JSON.parse(k);
    return { subject, name, protocol_id: v[0].protocol_id, source_ids: v.map((x) => x.source_id), independent_groups: [...new Set(v.map((x) => x.group))].sort(compare), values_digest: digest(v.map((x) => canonical(x.value)).sort(compare)) };
  });
}
