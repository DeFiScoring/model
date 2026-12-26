// Release manifest and revocation notice: build, check and succession. Pure.
// Wire-compatible with intel.release-manifest v1 and intel.revocation-notice v1.
import { canonical, compare, fail, hasExactly, sha256, utcMs } from "../../intake/kit.mjs";
import { parseCanonical } from "./envelope.mjs";
import { checkRecord, matches, RECORD_ID, recordId } from "./record.mjs";

const DAY = 86_400_000;
export const LIMITS = Object.freeze({ manifest_validity_ms: 30 * DAY, notice_validity_ms: 2 * DAY, skew_ms: 300_000, objects: 5000, object_bytes: 256 * 1024, total_bytes: 64 * 1024 * 1024, entries: 10_000 });
const REASONS = ["poisoned", "secret-leak", "rights-withdrawn", "incorrect", "superseded", "compromised-key", "other"];
const CHANNEL = /^[a-z][a-z0-9-]{1,63}$/, HEX = /^[0-9a-f]{64}$/, SHA = /^sha256:[0-9a-f]{64}$/;
const pos = (n) => Number.isSafeInteger(n) && n >= 1;
const link = (p) => hasExactly(p, ["generation", "manifest_sha256"]) && pos(p.generation) && matches(HEX, p.manifest_sha256);
const ascending = (a) => a.every((x, i) => !i || compare(a[i - 1], x) < 0);

/**
 * A release for tests. It asks nobody whether the records were admitted, so it exists only in the channel "synthetic".
 * Every other release comes from buildProvenRelease() in gate.mjs.
 */
export function buildRelease({ simulated = false, ...release }) {
  if (simulated !== true || release.channel !== "synthetic") fail("admission_not_proven", "use buildProvenRelease()");
  return assembleRelease(release);
}
/** Objects are content-addressed, so equal records always give equal bytes. Only for buildRelease() and gate.mjs: it checks no admission. */
export function assembleRelease({ channel, generation, previous = null, records, created_at, expires_at, release_id }) {
  const objects = new Map(), entries = [];
  const ids = new Set(records.map((r) => r.record_id));
  for (const r of records) {
    checkRecord(r);
    if (r.depends_on.some((d) => !ids.has(d))) fail("release_dangling_dependency");
    const bytes = new TextEncoder().encode(canonical(r));
    parseCanonical(bytes, "record_malformed"); // found here, and not after the generation number is used
    const hex = sha256(bytes);
    objects.set(hex, bytes);
    entries.push({ admission: { ...r.provenance }, class: r.class, digest: `sha256:${hex}`, record_id: r.record_id, size: bytes.length });
  }
  const manifest = { schema: "intel.release-manifest", version: 1, channel, generation, release_id, previous, record_schema: { schema: "intel.knowledge-record", version: 1 }, created_at, expires_at, objects: entries.sort((a, b) => compare(a.digest, b.digest)) };
  return { manifest: checkManifest(manifest, { channel, at: utcMs(created_at) }), objects };
}

export function checkManifest(m, { channel, at }) {
  const bad = (what) => fail("manifest_malformed", what);
  if (!hasExactly(m, ["channel", "created_at", "expires_at", "generation", "objects", "previous", "record_schema", "release_id", "schema", "version"]) || m.schema !== "intel.release-manifest" || m.version !== 1) bad("fields");
  if (!matches(CHANNEL, m.channel) || !pos(m.generation) || !matches(/^rel_[A-Za-z0-9_-]{4,60}$/, m.release_id) || canonical(m.record_schema) !== '{"schema":"intel.knowledge-record","version":1}') bad("header");
  if (m.channel !== channel) fail("wrong_channel");
  if (m.previous !== null && !(link(m.previous) && m.previous.generation < m.generation)) bad("previous");
  const from = utcMs(m.created_at), to = utcMs(m.expires_at);
  if (!(from < to)) bad("dates");
  if (to - from > LIMITS.manifest_validity_ms) fail("manifest_validity_too_long");
  if (from > at + LIMITS.skew_ms) fail("manifest_not_yet_valid");
  if (at >= to) fail("manifest_expired");
  if (!Array.isArray(m.objects) || m.objects.length > LIMITS.objects) bad("objects");
  let total = 0;
  for (const o of m.objects) {
    if (!hasExactly(o, ["admission", "class", "digest", "record_id", "size"]) || !matches(SHA, o.digest) || !matches(RECORD_ID, o.record_id) || o.class !== "admitted-knowledge" || !hasExactly(o.admission, ["candidate_id", "decision_id"])) bad("object");
    if (!pos(o.size) || o.size > LIMITS.object_bytes || (total += o.size) > LIMITS.total_bytes) bad("object size");
  }
  if (!ascending(m.objects.map((o) => o.digest)) || new Set(m.objects.map((o) => o.record_id)).size !== m.objects.length) bad("objects are not sorted and unique");
  return m;
}

/** Order and identity of revoked records: by ID, and the entry for all versions before those for one version. */
const byRecord = (a, b) => compare(a.record_id, b.record_id) || compare(a.digest ?? "", b.digest ?? "");
const entriesOf = (n) => new Set([...n.revoked_generations.map((g) => canonical(g.generation)), ...n.revoked_records.map((r) => canonical([r.record_id, r.digest]))]);
export function checkNotice(n, { channel, at }) {
  const bad = (what) => fail("notice_malformed", what);
  if (!hasExactly(n, ["channel", "expires_at", "issued_at", "min_generation", "previous_notice_sha256", "revoked_generations", "revoked_records", "rollback_to", "schema", "sequence", "version"]) || n.schema !== "intel.revocation-notice" || n.version !== 1) bad("fields");
  if (!matches(CHANNEL, n.channel) || !pos(n.sequence) || !pos(n.min_generation)) bad("header");
  if (n.channel !== channel) fail("wrong_channel");
  if ((n.sequence === 1) !== (n.previous_notice_sha256 === null) || (n.previous_notice_sha256 !== null && !matches(HEX, n.previous_notice_sha256))) bad("previous");
  const from = utcMs(n.issued_at), to = utcMs(n.expires_at);
  if (!(from < to)) bad("dates");
  if (to - from > LIMITS.notice_validity_ms) fail("notice_validity_too_long");
  if (from > at + LIMITS.skew_ms) fail("notice_not_yet_valid");
  if (at >= to) fail("notice_expired");
  if (!Array.isArray(n.revoked_generations) || !Array.isArray(n.revoked_records) || n.revoked_generations.length + n.revoked_records.length > LIMITS.entries) bad("lists");
  if (n.revoked_generations.some((g) => !hasExactly(g, ["generation", "reason_code"]) || !pos(g.generation) || !REASONS.includes(g.reason_code))) bad("generation entry");
  if (n.revoked_records.some((r) => !hasExactly(r, ["digest", "reason_code", "record_id"]) || !matches(RECORD_ID, r.record_id) || (r.digest !== null && !matches(SHA, r.digest)) || !REASONS.includes(r.reason_code))) bad("record entry");
  if (n.revoked_generations.some((g, i) => i && g.generation <= n.revoked_generations[i - 1].generation) || n.revoked_records.some((r, i) => i && byRecord(n.revoked_records[i - 1], r) >= 0)) bad("lists are not sorted and unique");
  if (n.rollback_to !== null && !(link(n.rollback_to) && !generationRevoked(n, n.rollback_to.generation))) bad("rollback target");
  return n;
}
export const generationRevoked = (n, g) => g < n.min_generation || n.revoked_generations.some((x) => x.generation === g);

/** Notices are cumulative. A successor may add entries and never drops one. Returns true when it is the same notice. */
export function checkSuccession(prev, next) {
  if (!prev) return false;
  const a = prev.notice, b = next.notice;
  if (b.sequence < a.sequence) fail("notice_rollback");
  if (b.sequence === a.sequence) return prev.sha256 === next.sha256 || fail("notice_equivocation");
  if (b.sequence === a.sequence + 1 && b.previous_notice_sha256 !== prev.sha256) fail("notice_chain_mismatch");
  const has = entriesOf(b);
  if (b.min_generation < a.min_generation || [...entriesOf(a)].some((k) => !has.has(k))) fail("notice_drops_entry");
  return false;
}

/**
 * Records that no longer match the source store. The passage was corrected, withheld, held or removed, or it has
 * another access class, source state, parent or evaluation label. For new labels only this version of the record is
 * revoked, so the passage can be admitted again under the same ID.
 * candidates: listCandidates(store). Pass the result to buildNotice() as add.records.
 */
export function outdated(records, candidates) {
  const now = new Map(candidates.filter((c) => c.access_class !== "withheld").map((c) => [recordId(c), c])), labels = (x, lineage) => canonical([x.access_class, x.source_state, lineage]);
  return records.flatMap((r) => {
    const c = now.get(r.record_id);
    if (!c) return [{ record_id: r.record_id, reason_code: "superseded" }];
    return !c.eval_holdout && labels(c, c.lineage) === labels(r.data, JSON.parse(r.data.lineage)) ? [] : [{ record_id: r.record_id, digest: `sha256:${sha256(canonical(r))}`, reason_code: "superseded" }];
  });
}

/**
 * The next notice, for the offline signing ceremony. add: { records: [{ record_id, reason_code, digest? }], sources, generations }.
 * Without add the notice only renews the earlier ones, because each expires after two days at most.
 * Pass records for single IDs too: only then is an ID that no release holds refused.
 * A source reaches every record below it. For that, records has to contain every record that was ever released.
 */
export function buildNotice({ previous = null, channel, issued_at, expires_at, add = {}, min_generation = 1, rollback_to = null, records = [], ...rest }) {
  const p = previous?.notice, listed = { records: "record_id", sources: "source_id", generations: "generation" };
  // A misspelled field would give a valid notice that revokes nothing.
  if (Object.keys(rest).length || add === null || typeof add !== "object" || Object.entries(add).some(([k, xs]) => !Object.hasOwn(listed, k) || !Array.isArray(xs) || xs.some((x) => x?.[listed[k]] === undefined || x.reason_code === undefined))) fail("revocation_malformed");
  // An entry that was made once keeps its first reason.
  const revoked_records = [...(p?.revoked_records ?? [])], revoked_generations = [...(p?.revoked_generations ?? [])];
  const revoke = (record_id, reason_code, one = null) => { if (!revoked_records.some((r) => r.record_id === record_id && r.digest === one)) revoked_records.push({ digest: one, reason_code, record_id }); };
  // With the released records at hand, an ID that none of them has is a typing error.
  if (records.length && add.records?.some((r) => !records.some((x) => x.record_id === r.record_id))) fail("revocation_matches_nothing", "no released record has this ID");
  for (const r of add.records ?? []) revoke(r.record_id, r.reason_code, r.digest);
  if (add.sources?.length && !records.length) fail("revocation_needs_records", "a source cannot be found without the records");
  for (const { source_id, reason_code } of add.sources ?? []) {
    const below = records.filter((r) => JSON.parse(r.data.lineage).includes(source_id));
    if (!below.length) fail("revocation_matches_nothing", "no released record comes from this source");
    for (const r of below) revoke(r.record_id, reason_code);
  }
  for (const { generation, reason_code } of add.generations ?? []) if (!revoked_generations.some((g) => g.generation === generation)) revoked_generations.push({ generation, reason_code });
  const n = {
    schema: "intel.revocation-notice", version: 1, channel, sequence: (p?.sequence ?? 0) + 1, previous_notice_sha256: previous?.sha256 ?? null, issued_at, expires_at,
    min_generation: Math.max(p?.min_generation ?? 1, min_generation), revoked_generations: revoked_generations.sort((a, b) => a.generation - b.generation), revoked_records: revoked_records.sort(byRecord), rollback_to,
  };
  return checkNotice(n, { channel, at: utcMs(issued_at) });
}

/** IDs that must not be served: revoked records, and everything that depends on a revoked or missing record. `also` adds other roots. */
export function deadRecords(items, notice, also = new Set()) {
  const ids = new Set(notice.revoked_records.filter((r) => r.digest === null).map((r) => r.record_id)), digests = new Set(notice.revoked_records.map((r) => r.digest));
  const present = new Set(items.map((x) => x.record.record_id));
  const dead = new Set(items.filter((x) => ids.has(x.record.record_id) || digests.has(x.digest) || also.has(x.record.record_id)).map((x) => x.record.record_id));
  for (let grew = true; grew;) {
    grew = false;
    for (const { record: r } of items) if (!dead.has(r.record_id) && r.depends_on.some((d) => dead.has(d) || ids.has(d) || !present.has(d))) { dead.add(r.record_id); grew = true; }
  }
  return dead;
}
