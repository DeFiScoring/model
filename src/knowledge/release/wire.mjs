// Release manifest and revocation notice: build, check and succession. Pure.
// Wire-compatible with intel.release-manifest v1 and intel.revocation-notice v1.
import { canonical, compare, fail, hasExactly, sha256, utcMs } from "../../intake/kit.mjs";
import { parseCanonical } from "./envelope.mjs";
import { checkRecord, RECORD_ID, recordId } from "./record.mjs";

const DAY = 86_400_000;
export const LIMITS = Object.freeze({ manifest_validity_ms: 30 * DAY, notice_validity_ms: 2 * DAY, skew_ms: 300_000, objects: 5000, object_bytes: 256 * 1024, total_bytes: 64 * 1024 * 1024, entries: 10_000 });
const REASONS = ["poisoned", "secret-leak", "rights-withdrawn", "incorrect", "superseded", "compromised-key", "other"];
const CHANNEL = /^[a-z][a-z0-9-]{1,63}$/, HEX = /^[0-9a-f]{64}$/, SHA = /^sha256:[0-9a-f]{64}$/;
const pos = (n) => Number.isSafeInteger(n) && n >= 1;
const link = (p) => hasExactly(p, ["generation", "manifest_sha256"]) && pos(p.generation) && HEX.test(p.manifest_sha256);
const ascending = (a) => a.every((x, i) => !i || compare(a[i - 1], x) < 0);

/** Objects are content-addressed, so equal records always give equal bytes. */
export function buildRelease({ channel, generation, previous = null, records, created_at, expires_at, release_id }) {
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
  if (!CHANNEL.test(m.channel) || !pos(m.generation) || !/^rel_[A-Za-z0-9_-]{4,60}$/.test(m.release_id) || canonical(m.record_schema) !== '{"schema":"intel.knowledge-record","version":1}') bad("header");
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
    if (!hasExactly(o, ["admission", "class", "digest", "record_id", "size"]) || !SHA.test(o.digest) || !RECORD_ID.test(o.record_id) || o.class !== "admitted-knowledge" || !hasExactly(o.admission, ["candidate_id", "decision_id"])) bad("object");
    if (!pos(o.size) || o.size > LIMITS.object_bytes || (total += o.size) > LIMITS.total_bytes) bad("object size");
  }
  if (!ascending(m.objects.map((o) => o.digest)) || new Set(m.objects.map((o) => o.record_id)).size !== m.objects.length) bad("objects are not sorted and unique");
  return m;
}

const recordKey = (e) => `${e.record_id}\0${e.digest ?? "*"}`;
export function checkNotice(n, { channel, at }) {
  const bad = (what) => fail("notice_malformed", what);
  if (!hasExactly(n, ["channel", "expires_at", "issued_at", "min_generation", "previous_notice_sha256", "revoked_generations", "revoked_records", "rollback_to", "schema", "sequence", "version"]) || n.schema !== "intel.revocation-notice" || n.version !== 1) bad("fields");
  if (!CHANNEL.test(n.channel) || !pos(n.sequence) || !pos(n.min_generation)) bad("header");
  if (n.channel !== channel) fail("wrong_channel");
  if ((n.sequence === 1) !== (n.previous_notice_sha256 === null) || (n.previous_notice_sha256 !== null && !HEX.test(n.previous_notice_sha256))) bad("previous");
  const from = utcMs(n.issued_at), to = utcMs(n.expires_at);
  if (!(from < to)) bad("dates");
  if (to - from > LIMITS.notice_validity_ms) fail("notice_validity_too_long");
  if (from > at + LIMITS.skew_ms) fail("notice_not_yet_valid");
  if (at >= to) fail("notice_expired");
  if (!Array.isArray(n.revoked_generations) || !Array.isArray(n.revoked_records) || n.revoked_generations.length + n.revoked_records.length > LIMITS.entries) bad("lists");
  if (n.revoked_generations.some((g) => !hasExactly(g, ["generation", "reason_code"]) || !pos(g.generation) || !REASONS.includes(g.reason_code))) bad("generation entry");
  if (n.revoked_records.some((r) => !hasExactly(r, ["digest", "reason_code", "record_id"]) || !RECORD_ID.test(r.record_id) || (r.digest !== null && !SHA.test(r.digest)) || !REASONS.includes(r.reason_code))) bad("record entry");
  if (n.revoked_generations.some((g, i) => i && g.generation <= n.revoked_generations[i - 1].generation) || !ascending(n.revoked_records.map(recordKey))) bad("lists are not sorted and unique");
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
  const has = new Set([...b.revoked_generations.map((g) => g.generation), ...b.revoked_records.map(recordKey)]);
  if (b.min_generation < a.min_generation || ![...a.revoked_generations.map((g) => g.generation), ...a.revoked_records.map(recordKey)].every((k) => has.has(k))) fail("notice_drops_entry");
  return false;
}

/**
 * Records whose passage is no longer current in the source store: corrected, withheld, held or removed.
 * candidates: listCandidates(store). Pass the result to buildNotice() as add.records.
 */
export function outdated(records, candidates) {
  const now = new Set(candidates.filter((c) => c.access_class !== "withheld").map(recordId));
  return records.filter((r) => !now.has(r.record_id)).map((r) => ({ record_id: r.record_id, reason_code: "superseded" }));
}

/**
 * The next notice, for the offline signing ceremony. add: { records: [{ record_id, reason_code }], sources, generations }.
 * A source reaches every record below it. For that, records has to contain every record that was ever released.
 */
export function buildNotice({ previous = null, channel, issued_at, expires_at, add = {}, min_generation = 1, rollback_to = null, records = [] }) {
  const p = previous?.notice;
  const recs = new Map((p?.revoked_records ?? []).map((r) => [recordKey(r), r])), gens = new Map((p?.revoked_generations ?? []).map((g) => [g.generation, g]));
  const revoke = (record_id, reason_code) => { const e = { digest: null, reason_code, record_id }; if (!recs.has(recordKey(e))) recs.set(recordKey(e), e); };
  for (const r of add.records ?? []) revoke(r.record_id, r.reason_code);
  if (add.sources?.length && !records.length) fail("revocation_needs_records", "a source cannot be found without the records");
  for (const s of add.sources ?? []) for (const r of records) if (JSON.parse(r.data.lineage).includes(s.source_id)) revoke(r.record_id, s.reason_code);
  for (const g of add.generations ?? []) if (!gens.has(g.generation)) gens.set(g.generation, { generation: g.generation, reason_code: g.reason_code });
  const n = {
    schema: "intel.revocation-notice", version: 1, channel, sequence: (p?.sequence ?? 0) + 1, previous_notice_sha256: previous?.sha256 ?? null, issued_at, expires_at,
    min_generation: Math.max(p?.min_generation ?? 1, min_generation), revoked_generations: [...gens.values()].sort((a, b) => a.generation - b.generation), revoked_records: [...recs.values()].sort((a, b) => compare(recordKey(a), recordKey(b))), rollback_to,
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
