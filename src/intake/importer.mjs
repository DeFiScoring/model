// Offline import: verified export in, immutable candidate records out (#7).
//
//   manifest and every byte checked -> each member parsed in the restricted
//   process -> aliases reconciled -> one atomic commit.
//
// A member that is withheld, held, unsupported or corrupt is counted and its
// original is never written where a reader can reach it. A whole-bundle fault
// (missing, extra or altered member, bad manifest) imports nothing.
import { assertContract } from "../contracts/index.mjs";
import fs from "node:fs";
import { canonical, compare, evaluationPath, fail, NORMALIZATION_VERSION, secretKind, sha256, shortId, utcMs } from "./kit.mjs";
import { checkManifest, sourceState } from "./manifest.mjs";
import { PARSER_VERSION } from "./parsers/index.mjs";
import { parseRestricted } from "./restricted.mjs";
import { ZIP_LIMITS } from "./zip.mjs";

export const OUTCOMES = Object.freeze(["candidate", "withheld", "held", "unsupported", "corrupt", "refused"]);
const UNSUPPORTED = new Set(["unsupported_type", "isolated_parser_required", "archive_unsupported"]);
const REFUSED = new Set(["archive_unsafe_path", "archive_special_file", "archive_expansion_ratio", "archive_expansion_total", "archive_member_too_large", "archive_too_many_members", "archive_encrypted", "archive_duplicate_name", "archive_overlapping_members", "xml_doctype_refused", "xml_entity_refused", "ooxml_active_content", "secret_like_value", "text_over_limits", "archive_nested_over_limits", "parser_timeout"]);
const outcomeOf = (code) => (UNSUPPORTED.has(code) ? "unsupported" : REFUSED.has(code) ? "refused" : "corrupt");

const POLICY = JSON.parse(fs.readFileSync(new URL("../../intake/catalog/tab-policy.v1.json", import.meta.url), "utf8"));
/** Why a tab is held although its disposition says import, or null. The public policy and a hidden tab both need more than the export. */
const plainTitle = (s) => s.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase(), PUBLIC_HOLD = new Set(Object.entries(POLICY.tabs).filter(([, d]) => d.disposition !== "import").map(([t]) => plainTitle(t)));
const heldTab = (t, d) => (d?.disposition !== "import" ? "disposition" : PUBLIC_HOLD.has(plainTitle(t.title)) ? "public_policy" : t.hidden && d.hidden_reviewed !== true ? "hidden_tab" : null);

/** files: Map(path -> Uint8Array), with exactly the members the manifest lists. */
export function verifyBundle(manifestBytes, files, { max_member_bytes = ZIP_LIMITS.max_archive_bytes, max_total_bytes = 512 * 1024 * 1024 } = {}) {
  const manifest = checkManifest(manifestBytes);
  let total = 0;
  for (const m of manifest.members) {
    const b = files.get(m.path);
    if (!b) fail("member_missing");
    if (b.byteLength !== m.bytes) fail("member_size_mismatch");
    if (b.byteLength > max_member_bytes || (total += b.byteLength) > max_total_bytes) fail("bundle_too_large");
    if (sha256(b) !== m.sha256) fail("member_digest_mismatch");
  }
  if (files.size !== manifest.members.length) fail("member_unlisted");
  return manifest;
}

function parseMemberRecord(m, bytes, parse, isolatedPdf) {
  if (m.access_class === "withheld") return { outcome: "withheld", reason: "access_class_withheld" };
  if (m.disposition === "hold") return { outcome: "held", reason: "disposition_hold" };
  let r = parse({ name: m.path, bytes });
  if (!r.ok && r.code === "isolated_parser_required" && isolatedPdf) r = isolatedPdf({ name: m.path, bytes });
  if (!r.ok) return { outcome: outcomeOf(r.code), reason: r.code };
  let documents = r.result.documents;
  const tabs = { import: 0, hold: 0, "out-of-scope": 0 };
  // A CSV is one table. Its member disposition is enough, unless the manifest also describes the table.
  if (r.result.tabs && (r.result.media !== "csv" || m.tabs)) {
    // Every tab needs a disposition from the tab reconciliation (#5). One without is held.
    const allowed = new Set();
    for (const t of r.result.tabs) {
      const d = m.tabs && Object.hasOwn(m.tabs, t.title) ? m.tabs[t.title] : null;
      const head = (t.rows[0]?.cells ?? []).map((c) => c.v.trim());
      if (d?.header && canonical(d.header) !== canonical(head)) return { outcome: "corrupt", reason: "tab_schema_mismatch" };
      if (d?.disposition === "import" && ((d.id_column && !head.includes(d.id_column)) || (d.state_column && !head.includes(d.state_column)))) return { outcome: "corrupt", reason: "tab_schema_mismatch" };
      const held = heldTab(t, d);
      tabs[held ? (d?.disposition === "out-of-scope" ? "out-of-scope" : "hold") : "import"]++;
      if (!held) allowed.add(t.title);
    }
    if (m.tabs && Object.keys(m.tabs).some((t) => !r.result.tabs.some((x) => x.title === t))) return { outcome: "corrupt", reason: "tab_missing" };
    documents = documents.map((d) => keep(d, (x) => allowed.has(x.range.tab)));
    if (!documents[0].segments.length) return { outcome: "held", reason: "no_tab_approved", tabs };
  }
  if (documents.some((d) => secretKind(d.text))) return { outcome: "refused", reason: "secret_like_value" };
  const idOf = (x) => { const spec = x.row ? m.tabs?.[x.range.tab] : null; return spec?.id_column ? String(x.row[spec.id_column] ?? "").trim() : ""; };
  const seen = new Map();
  for (const d of documents) for (const x of d.segments) { const id = idOf(x); if (id && (x.part ?? 1) === 1) seen.set(`${x.range.tab}\0${id}`, (seen.get(`${x.range.tab}\0${id}`) ?? 0) + 1); }
  // Two rows with one id: neither is taken over the other.
  let duplicate_ids = 0;
  documents = documents.map((d) => keep(d, (x) => { const dup = seen.get(`${x.range?.tab}\0${idOf(x)}`) > 1; if (dup) duplicate_ids++; return !dup; }))
    .filter((d) => d.segments.length)
    .map((d) => ({
      member: d.member, object_digest: d.sha256, text: d.text, segments: d.segments.map(({ row, ...x }) => {
        const id = idOf({ ...x, row }), spec = row ? m.tabs?.[x.range.tab] : null;
        return { ...x, original_ids: id ? [id] : [], source_state: spec?.state_column ? sourceState(row[spec.state_column]) : m.source_state };
      }),
    }));
  if (!documents.length) return { outcome: "corrupt", reason: "conflicting_original_ids" };
  return { outcome: "candidate", reason: null, media: r.result.media, notes: r.result.notes, documents, duplicate_ids, ...(r.result.media === "xlsx" ? { tabs } : {}) };
}

/** The document with only the kept ranges. The text is rebuilt, so nothing that was held stays in it. */
function keep(d, test) {
  const segments = d.segments.filter(test);
  if (segments.length === d.segments.length) return d;
  let text = "";
  const moved = segments.map((x) => {
    if (text && (x.part ?? 1) === 1) text += "\n";
    const start = text.length;
    text += d.text.slice(x.start, x.end);
    return { ...x, start, end: text.length };
  });
  return { ...d, text, segments: moved };
}

const ACCESS_ORDER = ["public", "programme-internal", "restricted", "withheld"], STATE_ORDER = ["verified", "proposed", "unclassified", "superseded", "rejected"], SKEW_MS = 300_000;
/** Withheld or held: no text is read, so this always wins over an earlier label. */
const shut = (m) => m.access_class === "withheld" || m.disposition === "hold";
const openTabs = (m) => Object.entries(m.tabs ?? {}).filter(([, t]) => t.disposition === "import").map(([title, t]) => `${title}\0${t.hidden_reviewed === true}`);
/** Two exports with the same time contradict each other. Then only the stricter labels count. */
const looser = (last, m, eval_holdout) => ACCESS_ORDER.indexOf(m.access_class) < ACCESS_ORDER.indexOf(last.access_class) || STATE_ORDER.indexOf(m.source_state) < STATE_ORDER.indexOf(last.source_state) || (last.outcome === "held" && m.disposition !== "hold") || (last.eval_holdout === true && !eval_holdout) || (last.outcome === "candidate" && last.open_tabs !== undefined && openTabs(m).some((t) => !last.open_tabs.includes(t)));

/** An archive member is a source of its own, below the archive it came from. */
export const memberKey = (sourceKey, member) => (member === null ? sourceKey : `src_${sha256(`${sourceKey}\0${member}`).slice(0, 32)}`);

export function importExport({ store, manifestBytes, files, parse = parseRestricted, isolatedPdf = null, imported_at }) {
  const manifest = verifyBundle(manifestBytes, files);
  const snapshot_id = `snp_${sha256(manifestBytes).slice(0, 32)}`;
  // A wrong date in the future would make every later export look older.
  if (utcMs(manifest.exported_at) > utcMs(imported_at) + SKEW_MS) fail("export_from_future");
  return store.withLock(() => {
    store.sweep();
    const index = store.loadIndex();
    const done = index.snapshots.find((s) => s.snapshot_id === snapshot_id);
    if (done) return { status: "already_imported", snapshot_id, added: 0, counts: done.counts };
    const counts = Object.fromEntries(OUTCOMES.map((o) => [o, 0])); const reasons = {}; const lines = []; const written = [];
    let added = 0, corrected = 0, unchanged = 0;
    // Several revisions of one source go in by date, so that the newest one is current. Without different dates nobody can tell which one that is.
    const members = [...manifest.members].sort((a, b) => compare(a.source_key, b.source_key) || utcMs(a.modified_at ?? "1970-01-01T00:00:00Z") - utcMs(b.modified_at ?? "1970-01-01T00:00:00Z"));
    const dates = new Map();
    for (const m of members) dates.set(m.source_key, [...(dates.get(m.source_key) ?? []), m.modified_at]);
    const unordered = (key) => { const d = dates.get(key); return d.length > 1 && (d.includes(null) || new Set(d.map(utcMs)).size !== d.length); };
    for (const [i, m] of members.entries()) {
      const bytes = files.get(m.path);
      // One logical record per source; its versions are append-only.
      const candidate_id = `cnd_${shortId("c", { source: m.source_key }).slice(2)}`;
      const versions = index.records[candidate_id]?.versions ?? [];
      const last = versions.at(-1), seen = index.records[candidate_id]?.last_exported_at ?? last?.exported_at;
      const refuse = (reason) => { counts.refused++; reasons[reason] = (reasons[reason] ?? 0) + 1; lines.push({ candidate_id, object_digest: m.sha256, outcome: "refused", reason }); };
      // Classification is part of the version: a source that becomes withheld must not keep serving.
      const eval_holdout = m.eval_holdout === true || evaluationPath(m.path);
      const classKey = sha256(JSON.stringify([m.access_class, m.parent_key, m.disposition, m.source_state, m.tabs ?? null, m.original_ids ?? [], eval_holdout, m.family ?? null, PARSER_VERSION, NORMALIZATION_VERSION, ...(m.attribution ? [m.attribution] : [])]));
      const same = (v) => v.object_digest === m.sha256 && v.revision === m.revision && v.class_key === classKey, newest = members[i + 1]?.source_key !== m.source_key;
      const known = !newest ? versions.find(same) : last && same(last) ? last : null;
      if (known && !newest) { unchanged++; counts[known.outcome]++; lines.push({ candidate_id, object_digest: m.sha256, outcome: known.outcome, reason: known.reason, unchanged: true }); continue; }
      if (known) {
        if (utcMs(manifest.exported_at) > utcMs(seen)) index.records[candidate_id].last_exported_at = manifest.exported_at;
        unchanged++; counts[last.outcome]++; lines.push({ candidate_id, object_digest: m.sha256, outcome: last.outcome, reason: last.reason, unchanged: true }); continue;
      }
      const stops = m.eval_holdout === true; // an evaluation label ends the old text, whatever is wrong with the rest
      if (!shut(m) && !stops && unordered(m.source_key)) { refuse("revision_order_unknown"); continue; }
      // An older export must not undo a newer one.
      const age = last && last.snapshot_id !== snapshot_id ? utcMs(manifest.exported_at) - utcMs(seen) : 1;
      if (age < 0) { refuse("older_export"); continue; }
      // An older revision that turns up later must not become the current one.
      const dated = versions.map((v) => v.modified_at).filter(Boolean).map(utcMs), older = last && m.revision !== last.revision && dated.length > 0 && (m.modified_at === null || utcMs(m.modified_at) < Math.max(...dated));
      if (older && !shut(m) && !stops) { refuse("older_revision"); continue; }
      // One revision has one content. The new bytes are refused, but a stricter label still ends the old text.
      const conflict = versions.some((v) => v.revision === m.revision && v.object_digest !== m.sha256 && !["withheld", "held"].includes(v.outcome));
      if (conflict && !shut(m) && !stops) { refuse("revision_content_conflict"); continue; }
      if (age === 0 && !shut(m) && looser(last, m, eval_holdout)) { refuse("older_export"); continue; }
      const unusable = conflict ? "revision_content_conflict" : older ? "older_revision" : unordered(m.source_key) ? "revision_order_unknown" : null;
      const p = unusable && !shut(m) ? { outcome: "refused", reason: unusable } : parseMemberRecord(m, bytes, parse, isolatedPdf);
      counts[p.outcome]++; if (p.reason) reasons[p.reason] = (reasons[p.reason] ?? 0) + 1;
      const v = {
        version: versions.length + 1, revision: m.revision, object_digest: m.sha256, class_key: classKey, outcome: p.outcome, reason: p.reason,
        source_key: m.source_key, parent_key: m.parent_key, modified_at: m.modified_at, access_class: m.access_class, source_state: m.source_state,
        original_ids: m.original_ids ?? [], supersedes_ids: m.supersedes ?? [], aliases: m.aliases ?? [], snapshot_id, imported_at, exported_at: manifest.exported_at, exported_by: manifest.exported_by,
        parser: PARSER_VERSION, normalization: NORMALIZATION_VERSION, ...(m.family ? { family: m.family } : {}), ...(m.attribution ? { attribution: m.attribution } : {}), ...(eval_holdout ? { eval_holdout: true } : {}), ...(m.tabs ? { open_tabs: openTabs(m) } : {}),
      };
      if (p.outcome === "candidate") {
        written.push(m.path); store.putObject(bytes);
        const put = (t) => store.putObject(new TextEncoder().encode(t)).digest;
        const documents = p.documents.map(({ text, ...d }) => ({ ...d, source_key: memberKey(m.source_key, d.member), text_digest: put(text) }));
        const inside = documents.filter((d) => d.member !== null).map((d) => d.source_key);
        Object.assign(v, { ...(inside.length ? { member_keys: inside } : {}), media: p.media, notes: p.notes, ...(p.tabs ? { tabs: p.tabs } : {}), documents_digest: put(canonical(documents)), segment_count: documents.reduce((n, d) => n + d.segments.length, 0), duplicate_ids: p.duplicate_ids });
        for (const id of [...(m.original_ids ?? []), ...p.documents.flatMap((d) => d.segments.flatMap((x) => x.original_ids))]) (index.aliases.find((a) => a.id === id) ?? index.aliases[index.aliases.push({ id, candidates: [] }) - 1]).candidates.push(candidate_id);
      }
      for (const twin of Object.entries(index.records)) if (twin[0] !== candidate_id && twin[1].versions.some((x) => x.object_digest === m.sha256)) (v.same_content_as ??= []).push(twin[0]);
      if (versions.length) corrected++; else added++;
      index.records[candidate_id] = { candidate_id, last_exported_at: manifest.exported_at, versions: [...versions, v] };
      lines.push({ candidate_id, object_digest: m.sha256, outcome: p.outcome, reason: p.reason });
    }
    for (const a of index.aliases) a.candidates = [...new Set(a.candidates)].sort();
    index.aliases.sort((a, b) => compare(a.id, b.id));
    const report = { schema: "dsi.intake-report.v1", snapshot_id, manifest_digest: sha256(manifestBytes), members: manifest.members.length, counts, reasons, added, corrected, unchanged, reconciles: Object.values(counts).reduce((a, b) => a + b, 0) === manifest.members.length };
    store.saveSnapshot(snapshot_id, { ...report, manifest, lines });
    index.snapshots.push({ snapshot_id, counts, imported_at });
    store.commitIndex(index);
    return { status: "imported", ...report };
  });
}

const decode = (b) => new TextDecoder().decode(b);
const documentsOf = (store, v) => (v.outcome === "candidate" ? JSON.parse(decode(store.readObject(v.documents_digest))) : []);

/**
 * Current candidate passages, for the release builder. The latest version
 * decides: when it is withheld, held or corrupt, an older one does not stand in.
 */
export function listCandidates(store, { candidate_id } = {}) {
  const out = [], index = store.loadIndex(), bySource = new Map(Object.values(index.records).map((r) => [r.versions.at(-1).source_key, r.versions.at(-1)]));
  const container = new Map(Object.values(index.records).flatMap((r) => r.versions.flatMap((v) => (v.member_keys ?? []).map((k) => [k, v.source_key]))));
  /** Every source above this one. Revoking any of them has to reach this passage. */
  const above = (v) => { const keys = new Set([v.source_key]); for (let p = v.parent_key; p && !keys.has(p); p = container.get(p) ?? bySource.get(p)?.parent_key) keys.add(p); return [...keys]; };
  for (const r of Object.values(index.records)) {
    if (candidate_id !== undefined && r.candidate_id !== candidate_id) continue;
    const v = r.versions.at(-1), ancestors = above(v), parents = ancestors.map((k) => bySource.get(k)).filter(Boolean);
    // What was derived from a withheld source is withheld with it.
    if (parents.some((x) => x.outcome === "withheld")) continue;
    for (const d of documentsOf(store, v)) {
      const text = decode(store.readObject(d.text_digest));
      for (const s of d.segments) {
        const passage = text.slice(s.start, s.end);
        out.push({
          candidate_id: r.candidate_id, version: v.version, text: passage, passage_digest: sha256(passage), part: s.part ?? 1, parts: s.parts ?? 1,
          citation: assertContract("citation", {
            schema: "dsi.citation.v1", kind: "document", source_id: d.source_key, revision: v.revision, object_digest: d.object_digest, text_digest: d.text_digest,
            locator: s.range && !s.part ? { ...s.range } : { start_char: s.start, end_char: s.end },
          }),
          ...(s.range ? { range: s.range } : {}), ...(d.member === null ? {} : { member: d.member, parent_source_id: v.source_key }), lineage: [...new Set([d.source_key, ...ancestors])].sort(compare),
          original_ids: s.original_ids.length ? s.original_ids : v.original_ids, source_state: s.source_state, access_class: v.access_class,
          modified_at: v.modified_at, imported_at: v.imported_at, exported_by: v.exported_by, normalization: v.normalization,
          ...(v.family ? { family: v.family } : {}), ...(v.attribution ? { attribution: v.attribution } : {}), ...(parents.some((x) => x.eval_holdout) || evaluationPath(d.member) ? { eval_holdout: true } : {}), ...(s.injection_suspect ? { injection_suspect: true } : {}),
        });
      }
    }
  }
  return out;
}

/** The candidate as the store has it now, or null when it was corrected, withheld or removed. */
export const currentCandidate = (store, c) => listCandidates(store, { candidate_id: c.candidate_id }).find((x) => canonical(x.citation) === canonical(c.citation)) ?? null;

/**
 * The exact text a document citation points to, in any stored version, or null.
 * All of source, revision, original bytes and normalized text must match.
 */
export function resolveCitation(store, citation) {
  const c = assertContract("citation", citation);
  if (c.kind !== "document") fail("citation_not_a_document");
  for (const r of Object.values(store.loadIndex().records)) for (const v of r.versions) {
    if (v.revision !== c.revision) continue;
    const d = documentsOf(store, v).find((x) => x.source_key === c.source_id && x.object_digest === c.object_digest && x.text_digest === c.text_digest);
    if (!d) continue;
    const text = decode(store.readObject(d.text_digest));
    if ("start_char" in c.locator) return c.locator.end_char <= text.length ? text.slice(c.locator.start_char, c.locator.end_char) : null;
    const hits = d.segments.filter((s) => s.range && s.range.tab === c.locator.tab && s.range.range === c.locator.range);
    return hits.length ? text.slice(hits[0].start, hits.at(-1).end) : null;
  }
  return null;
}
/** An original research id: resolved to one record, ambiguous (split alias) or unknown. Never a guess. */
export function resolveOriginalId(store, id) {
  const a = store.loadIndex().aliases.find((x) => x.id === id);
  if (!a) return { status: "unknown" };
  return a.candidates.length === 1 ? { status: "resolved", candidate_id: a.candidates[0] } : { status: "ambiguous", candidates: a.candidates };
}
