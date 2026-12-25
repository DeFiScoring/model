// Inventory of a downloaded research folder: what is there, what changed since the last time, and which exports
// that the issues name are still missing. Pure: the caller reads the files and keeps the result private.
import { compare, digest, evaluationPath, fail, isUtc, sha256 } from "../../src/intake/kit.mjs";
import { checkManifest, MANIFEST_SCHEMA } from "../../src/intake/manifest.mjs";
import { unsafePath } from "../../src/intake/zip.mjs";
import { sourceKey } from "./snapshot.mjs";

/** A download can change punctuation and add an extension, so only letters and digits of the title count. */
const plain = (s) => s.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const EXT = /\.(?:docx|xlsx|csv|md|markdown|txt|pdf|json|jsonl|zip)$/i, KIND = { xlsx: ["xlsx"], csv: ["csv"], zip: ["zip"], text: ["md", "markdown", "txt"], document: ["docx", "md", "markdown", "txt"] };
const fileName = (p) => p.split("/").at(-1), titleOf = (p) => plain(fileName(p).replace(EXT, "")), extOf = (p) => (EXT.exec(p)?.[0] ?? "").slice(1).toLowerCase();

/** files: Map(path -> bytes). */
export function takeInventory(files, { captured_at }) {
  if (!isUtc(captured_at)) fail("captured_at", "UTC time required");
  const entries = [...files].map(([path, b]) => ({ path, bytes: b.byteLength, sha256: sha256(b) })).sort((a, b) => compare(a.path, b.path));
  return { schema: "dsi.folder-inventory.v1", captured_at, entries, digest: digest(entries) };
}

/** Every file of both inventories gets exactly one status. A moved file is a proposal for a reviewer and is never assumed. */
export function compareInventories(before, now) {
  const old = new Map((before?.entries ?? []).map((e) => [e.path, e])), is = new Map(now.entries.map((e) => [e.path, e])), gone = [...old.values()].filter((e) => !is.has(e.path));
  const lines = now.entries.map((e) => {
    const was = old.get(e.path);
    if (was) return { path: e.path, status: was.sha256 === e.sha256 ? "unchanged" : "changed" };
    const at = gone.findIndex((g) => g.sha256 === e.sha256);
    return at < 0 ? { path: e.path, status: "added" } : { path: e.path, status: "possible_rename", from: gone.splice(at, 1)[0].path };
  });
  lines.push(...gone.map((e) => ({ path: e.path, status: "missing" })));
  const by = new Map();
  for (const e of now.entries) by.set(e.sha256, [...(by.get(e.sha256) ?? []), e.path]);
  const counts = {};
  for (const l of lines) counts[l.status] = (counts[l.status] ?? 0) + 1;
  return { lines, counts, duplicates: [...by.values()].filter((p) => p.length > 1) };
}

/**
 * One line for each export that the issues name. A file with the right title proves the title only. Whether it is the
 * revision that the issue means stays open, because a download carries no Drive revision.
 */
export function checkRequired(required, inventory) {
  const lines = required.exports.map((r) => {
    const want = titleOf(r.title), hits = inventory.entries.filter((e) => titleOf(e.path) === want), usable = hits.filter((e) => KIND[r.kind].includes(extOf(e.path)));
    const status = !hits.length ? "missing" : !usable.length ? "unusable_format" : new Set(usable.map((e) => e.sha256)).size > 1 ? "ambiguous" : "found_revision_unconfirmed";
    return { id: r.id, title: r.title, kind: r.kind, modified_on: r.modified_on, issues: r.issues, status, paths: usable.map((e) => e.path) };
  });
  const topics = required.topics.map((t) => { const ids = required.exports.filter((r) => r.topics.includes(t)).map((r) => r.id), found = lines.filter((l) => ids.includes(l.id) && l.status === "found_revision_unconfirmed").length; return { topic: t, named: ids.length, found, status: !ids.length ? "no_title_known" : found === ids.length ? "found" : found ? "partial" : "missing" }; });
  const claimed = new Set(lines.flatMap((l) => l.paths));
  return { schema: "dsi.required-exports-report.v1", lines, topics, other_files: inventory.entries.filter((e) => !claimed.has(e.path)).length, complete: lines.every((l) => l.status === "found_revision_unconfirmed") };
}
/** For the terminal and for a public issue: public titles and counts, no path and no digest. */
export const redactedInventory = (report, change) => ({ schema: report.schema, complete: report.complete, required: report.lines.map(({ paths: _p, ...l }) => l), topics: report.topics, other_files: report.other_files, files: change.counts, duplicate_groups: change.duplicates.length });

/**
 * A manifest in which every file is on hold and restricted. Importing it stores nothing that a search could find.
 * A person then opens single files. The inventory cannot do that, because it only knows that a file can be read.
 */
export function draftManifest(inventory, { hmacKey, export_id, exported_at, exported_by }) {
  const refused = inventory.entries.filter((e) => unsafePath(e.path)), members = inventory.entries.filter((e) => !unsafePath(e.path)).map((e) => ({
    path: e.path, bytes: e.bytes, sha256: e.sha256, source_key: sourceKey(hmacKey, `folder:${e.path.normalize("NFC")}`), revision: e.sha256, modified_at: null, parent_key: null,
    access_class: "restricted", disposition: "hold", source_state: "unclassified", ...(evaluationPath(e.path) ? { eval_holdout: true } : {}),
  }));
  const manifest = { schema: MANIFEST_SCHEMA, version: 1, export_id, exported_at, exported_by, members };
  checkManifest(new TextEncoder().encode(JSON.stringify(manifest)));
  return { manifest, unsafe_paths: refused.length };
}
