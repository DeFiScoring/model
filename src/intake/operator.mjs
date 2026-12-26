// What an operator does between a download and an import: find exports, review files, open single ones, and see what changed.
//
// Opening a file only allows this program to read it into the private store. It grants no use. Indexing, embedding,
// redistribution and training each need a grant and an authenticated admission, see src/knowledge/release/prepare.mjs.
import { compare, digest, DIGEST, evaluationPath, fail, hasExactly, isObj, isUtc, present, sameIdentity, sha256, utcMs } from "./kit.mjs";
import { verifyBundle } from "./importer.mjs";
import { ACCESS, checkManifest, MANIFEST_SCHEMA, SOURCE_STATES } from "./manifest.mjs";
import { DsiError } from "../lib/errors.mjs";

const tally = (xs) => { const n = {}; for (const x of xs) n[x] = (n[x] ?? 0) + 1; return n; };

/**
 * found: [{ name, kind: "folder" | "file" | "special", files?: Map(path -> bytes) }] directly below the inbox.
 * index: the index of the intake store. Every entry gets one status and the next step.
 */
export function classifyExports(found, index) {
  const done = new Set(index.snapshots.map((s) => s.snapshot_id)), stored = new Set(Object.values(index.records).flatMap((r) => r.versions.map((v) => v.object_digest)));
  const entries = found.map(({ name, kind, files }) => {
    if (kind === "special") return { name, status: "refused", code: "export_special_file" };
    if (kind === "file") return { name, status: "loose_file", next: /\.xlsx$/i.test(name) ? "register or inventory" : "inventory" };
    if (!files.size) return { name, status: "empty" };
    const manifest = files.get("manifest.json");
    if (!manifest) {
      // A plain download is recognised by its bytes, because its manifest stays in the private store.
      const known = [...files.values()].filter((b) => stored.has(sha256(b))).length;
      return known === files.size ? { name, status: "imported", files: files.size } : { name, status: known ? "changed" : "download", files: files.size, next: "inventory" };
    }
    const snapshot_id = `snp_${sha256(manifest).slice(0, 32)}`;
    try { verifyBundle(manifest, new Map([...files].filter(([p]) => p !== "manifest.json"))); } catch (e) { if (!(e instanceof DsiError)) throw e; return { name, status: "invalid", code: e.code }; }
    if (done.has(snapshot_id)) return { name, status: "imported", snapshot_id };
    return { name, status: "ready", snapshot_id, files: files.size - 1, next: "import" };
  }).sort((a, b) => compare(a.name, b.name));
  return { schema: "dsi.export-discovery.v1", counts: tally(entries.map((e) => e.status)), entries };
}

const ITEM = ["source_key", "sha256", "disposition", "access_class", "source_state", "reason"], OPTIONAL = ["tabs", "attribution", "original_ids", "supersedes", "family", "eval_holdout"];
/**
 * A review names every file by its key and digest. It is stored as given, so that a later question finds who opened
 * what and why. draft: the manifest from the last inventory, in which everything is on hold. log: earlier reviews.
 */
export function checkReview(review, draft, log = []) {
  const bad = (what) => fail("review_malformed", what);
  if (!hasExactly(review, ["schema", "reviewer", "decided_at", "items"]) || review.schema !== "dsi.intake-review.v1" || typeof review.reviewer !== "string" || !review.reviewer.trim() || !isUtc(review.decided_at) || !Array.isArray(review.items) || !review.items.length) bad("fields");
  if (sameIdentity(review.reviewer, draft.exported_by)) fail("self_review", "the exporter cannot open a file");
  const byKey = new Map(draft.members.map((m) => [m.source_key, m])), seen = new Set(), closed = evaluationKeys(log);
  for (const x of review.items) {
    if (!isObj(x) || ITEM.some((k) => !Object.hasOwn(x, k)) || Object.keys(x).some((k) => ![...ITEM, ...OPTIONAL].includes(k))) bad("item fields");
    if (!DIGEST.test(x.sha256) || !["import", "hold"].includes(x.disposition) || !ACCESS.includes(x.access_class) || !SOURCE_STATES.includes(x.source_state) || typeof x.reason !== "string" || !x.reason.trim() || x.reason.length > 500 || (present(x.eval_holdout) && typeof x.eval_holdout !== "boolean")) bad("item");
    if (seen.has(x.source_key)) bad("one file is listed twice");
    seen.add(x.source_key);
    const m = byKey.get(x.source_key);
    if (!m) fail("review_of_unknown_file");
    if (m.sha256 !== x.sha256) fail("review_of_other_bytes", "the file changed after it was reviewed");
    if (x.disposition === "import" && (x.eval_holdout === true || m.eval_holdout === true || closed.has(x.source_key) || evaluationPath(m.path))) fail("evaluation_material", "a file of the evaluation stays closed");
  }
  return review;
}

/** Sources that any review ever named as evaluation material. A later review that leaves this out does not open them. */
const evaluationKeys = (log) => new Set(log.flatMap(({ review }) => review.items.filter((i) => i.eval_holdout === true).map((i) => i.source_key)));
/** The last decision about each source, by the time of the decision. log: [{ review, at }] in the order in which it was written. */
function decisions(log) {
  const last = new Map();
  for (const { review, at } of [...log].sort((a, b) => utcMs(a.review.decided_at) - utcMs(b.review.decided_at))) for (const item of review.items) last.set(item.source_key, { ...item, reviewer: review.reviewer, decided_at: review.decided_at, logged_at: at });
  return last;
}
/** Someone who reviewed a file and later exported it has not reviewed that export independently. */
const own = (d, draft) => sameIdentity(d.reviewer, draft.exported_by);
const statusOf = (m, d, draft) => (!d || own(d, draft) ? "to_review" : d.sha256 !== m.sha256 ? "changed_since_review" : d.disposition === "import" ? "opened" : "kept_closed");

/** What a person still has to look at, most useful first. report and change come from the last inventory. */
export function reviewQueue({ draft, report, change, log }) {
  const last = decisions(log), closed = evaluationKeys(log), needed = new Map(report.lines.flatMap((l) => l.paths.map((p) => [p, l.id]))), status = new Map(change.lines.map((l) => [l.path, l.status])), same = new Map(change.duplicates.flatMap((g) => g.map((p) => [p, g.filter((x) => x !== p)])));
  const items = draft.members.map((m) => ({
    source_key: m.source_key, path: m.path, sha256: m.sha256, bytes: m.bytes, status: statusOf(m, last.get(m.source_key), draft), change: status.get(m.path) ?? "added", required_export: needed.get(m.path) ?? null, same_content_as: same.get(m.path) ?? [],
    ...(m.eval_holdout || closed.has(m.source_key) ? { evaluation_material: true } : {}), ...(last.has(m.source_key) ? { last_review: { reviewer: last.get(m.source_key).reviewer, decided_at: last.get(m.source_key).decided_at, disposition: last.get(m.source_key).disposition } } : {}),
  }));
  const rank = (x) => (x.evaluation_material ? 8 : 0) + (x.status === "changed_since_review" ? 0 : x.status === "to_review" ? 2 : 4) + (x.required_export ? 0 : 1);
  items.sort((a, b) => rank(a) - rank(b) || compare(a.path, b.path));
  return { schema: "dsi.review-queue.v1", inventory: digest(draft), counts: tally(items.map((i) => i.status)), duplicate_groups: change.duplicates.length, items };
}
/** A review file to fill in. It keeps everything closed until a person changes a line. */
export const reviewTemplate = (queue) => ({
  schema: "dsi.intake-review.v1", reviewer: "", decided_at: "", items: queue.items.filter((i) => ["to_review", "changed_since_review"].includes(i.status) && !i.evaluation_material).map((i) => ({ source_key: i.source_key, sha256: i.sha256, disposition: "hold", access_class: "restricted", source_state: "unclassified", reason: "" })),
});

/**
 * The manifest for the import. A file is open only when its last review opened these exact bytes. Everything else
 * stays on hold, so a changed file closes itself. The date moves with the newest review, because the importer refuses to
 * loosen a label for a second export of the same time.
 */
export function approvedManifest({ draft, log }) {
  const last = decisions(log), closed = evaluationKeys(log), used = [];
  const members = draft.members.map((m) => {
    const d = last.get(m.source_key);
    if (closed.has(m.source_key)) return { ...m, eval_holdout: true };
    if (!d || d.sha256 !== m.sha256 || own(d, draft)) return m;
    used.push(d);
    return { ...m, disposition: d.disposition, access_class: d.access_class, source_state: d.source_state, ...Object.fromEntries(OPTIONAL.filter((k) => present(d[k])).map((k) => [k, d[k]])) };
  });
  const exported_at = [draft.exported_at, ...used.map((d) => d.logged_at)].reduce((a, b) => (utcMs(b) > utcMs(a) ? b : a));
  const manifest = { schema: MANIFEST_SCHEMA, version: 1, export_id: `reviewed-${digest([draft, used]).slice(0, 16)}`, exported_at, exported_by: draft.exported_by, members };
  checkManifest(new TextEncoder().encode(JSON.stringify(manifest)));
  return manifest;
}

const brief = (v) => ({ version: v.version, revision: v.revision, object_digest: v.object_digest, outcome: v.outcome, reason: v.reason, access_class: v.access_class, source_state: v.source_state, snapshot_id: v.snapshot_id, imported_at: v.imported_at });
/** Every version of one source, oldest first, without its text. */
export function sourceHistory(index, candidate_id) {
  const r = index.records[candidate_id];
  if (!r) fail("unknown_candidate");
  return r.versions.map((v, i) => ({ ...brief(v), change: i === 0 ? "added" : v.object_digest !== r.versions[i - 1].object_digest ? "corrected" : "reclassified" }));
}
/** What the last import changed, and the state of the whole store. absent: sources that the newest export did not list. It does not remove them. */
export function storeStatus(store) {
  const index = store.loadIndex(), records = Object.values(index.records), last = index.snapshots.at(-1) ?? null, lines = last ? store.readSnapshot(last.snapshot_id).lines : [], listed = new Set(lines.map((l) => l.candidate_id));
  const changed = records.filter((r) => last && r.versions.at(-1).snapshot_id === last.snapshot_id).map((r) => ({ candidate_id: r.candidate_id, ...sourceHistory(index, r.candidate_id).at(-1), before: r.versions.length > 1 ? r.versions.at(-2).outcome : null }));
  const now = records.map((r) => r.versions.at(-1)), refused = lines.filter((l) => l.outcome === "refused").map(({ candidate_id, reason }) => ({ candidate_id, reason }));
  const detail = { changed, refused, absent: last ? records.filter((r) => !listed.has(r.candidate_id)).map((r) => r.candidate_id).sort(compare) : [], quarantined: records.filter((r) => ["corrupt", "refused", "unsupported"].includes(r.versions.at(-1).outcome)).map((r) => ({ candidate_id: r.candidate_id, reason: r.versions.at(-1).reason })), ambiguous_ids: index.aliases.filter((a) => a.candidates.length > 1) };
  return {
    summary: {
      schema: "dsi.intake-status.v1", imports: index.snapshots.length, sources: records.length, by_outcome: tally(now.map((v) => v.outcome)), reasons: tally(now.map((v) => v.reason).filter(Boolean)), versions: records.reduce((n, r) => n + r.versions.length, 0), corrected_sources: records.filter((r) => r.versions.length > 1).length,
      duplicate_content: now.filter((v) => v.same_content_as?.length).length, ambiguous_ids: detail.ambiguous_ids.length, last_import: last && { snapshot_id: last.snapshot_id, changes: tally(changed.map((c) => c.change)), refused: refused.length, absent: detail.absent.length },
    }, detail,
  };
}
