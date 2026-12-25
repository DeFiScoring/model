// Read-only capture of a workbook or folder into a private snapshot (#5).
//
// This module holds no credentials and makes no request. The caller supplies a
// port backed by a separately authorized read-only exporter, or by an XLSX
// file the owner downloaded. Only the named read methods are ever called.
//
//   workbook port: revision() -> string, modifiedAt() -> ISO,
//                  listTabs(token|null) -> { tabs: [{ tab_id, title, index, hidden }], next }, tabCount() -> n
//                  readTab(tab_id) -> { rows: [{ r, cells: [{ c, v, f, t }] }], complete }
//   folder port:   listChildren(folder_id, token|null) -> { items: [{ id, name, kind, mime, revision, modified_at, bytes, sha256|null }], next }
import { createHmac } from "node:crypto";
import { compare, digest, fail, isUtc, present } from "../../src/intake/kit.mjs";
import { colName } from "../../src/intake/parsers/ooxml.mjs";

export const SNAPSHOT_SCHEMA = "dsi.drive-snapshot.v1";
export const ACCESS_CLASSES = Object.freeze(["programme-internal", "restricted", "withheld", "public"]);

/** Opaque, stable key for a Drive object. The HMAC key stays in the private store, so a known id cannot be confirmed from a key. */
export function sourceKey(hmacKey, id) {
  if (!(hmacKey instanceof Uint8Array) || hmacKey.length < 32) fail("source_key_secret", "a private key of 32 bytes or more is required");
  return `src_${createHmac("sha256", hmacKey).update(`dsi-source\0${id}`).digest("hex").slice(0, 32)}`;
}

const trimmed = (v) => v.normalize("NFC").trim();
/** Typed header, value digest and formula digest of one tab, each separate. */
export function describeTab({ tab_id = null, title, index, hidden = false }, rows) {
  const head = rows[0]?.cells ?? [];
  const body = rows.slice(1);
  const header = head.map((c) => ({ column: colName(c.c), name: trimmed(c.v), types: [...new Set(body.map((r) => r.cells.find((x) => x.c === c.c)).filter(Boolean).map((x) => (present(x.f) ? "formula" : x.t)))].sort() }));
  const cells = rows.flatMap((r) => r.cells.map((c) => [r.r, c.c, c.v, c.f]));
  const width = Math.max(1, ...rows.map((r) => r.cells.at(-1)?.c ?? 1));
  return {
    tab_id, title, index, hidden,
    range: rows.length ? `A1:${colName(width)}${rows.at(-1).r}` : null,
    header, header_digest: digest(header.map((h) => h.name)),
    header_types_digest: digest(header),
    values_digest: digest(cells.map(([r, c, v]) => [r, c, v])),
    formulas_digest: digest(cells.filter((x) => present(x[3])).map(([r, c, , f]) => [r, c, f])),
    formula_count: cells.filter((x) => present(x[3])).length,
    data_rows: body.filter((r) => r.cells.some((c) => c.v.trim())).length,
  };
}

async function pages(read, max, code) {
  const out = []; const seen = new Set(); let token = null;
  for (let i = 0; i < max; i++) {
    const p = await read(token);
    if (!p || !Array.isArray(p.items)) fail(code, "malformed page");
    out.push(...p.items);
    if (!present(p.next)) return out;
    if (seen.has(p.next)) fail(code, "page token repeated");
    seen.add(p.next); token = p.next;
  }
  return fail(code, "page limit reached before the end");
}

/** Capture every tab, then prove nothing moved while reading. Returns { snapshot, rows: Map(index -> rows) }. */
export async function captureWorkbook(port, { source_key, captured_at, access_class = "programme-internal", parent_key = null, maxPages = 100 }) {
  if (!isUtc(captured_at)) fail("captured_at", "UTC time required");
  if (!ACCESS_CLASSES.includes(access_class)) fail("access_class");
  const list = () => pages(async (t) => { const p = await port.listTabs(t); return { items: p?.tabs, next: p?.next ?? null }; }, maxPages, "partial_snapshot");
  const revision = await port.revision(), modified_at = await port.modifiedAt();
  const tabs = await list();
  const expected = await port.tabCount();
  if (expected !== tabs.length) fail("partial_snapshot", "tab count differs from the tabs listed");
  const described = []; const rows = new Map();
  for (const t of tabs) {
    const r = await port.readTab(t.tab_id ?? t.title);
    if (!r || r.complete !== true || !Array.isArray(r.rows)) fail("partial_snapshot", "a tab was not read to the end");
    described.push(describeTab(t, r.rows)); rows.set(t.index, r.rows);
  }
  if (await port.revision() !== revision || digest(await list()) !== digest(tabs)) fail("mixed_snapshot", "the workbook changed during the read");
  const body = { schema: SNAPSHOT_SCHEMA, version: 1, kind: "workbook", source_key, revision, modified_at, access_class, parent_key, tab_count: described.length, tabs: described };
  // captured_at is outside the content digest: the same bytes read twice are one snapshot.
  return { snapshot: { ...body, content_digest: digest(body), captured_at }, rows };
}

/** Port over an XLSX the owner downloaded, already parsed by src/intake/restricted.mjs. */
export function xlsxPort({ tabs, digest, modified_at }) {
  const by = new Map(tabs.map((t) => [t.title, t]));
  return {
    revision: async () => digest, modifiedAt: async () => modified_at, tabCount: async () => tabs.length,
    // sheetId is reassigned by an export, so it is not an identity. Titles are, and renames need review.
    listTabs: async () => ({ tabs: tabs.map((t) => ({ tab_id: null, title: t.title, index: t.index, hidden: t.hidden })), next: null }),
    readTab: async (k) => ({ rows: by.get(k)?.rows ?? [], complete: by.has(k) }),
  };
}

/** Inventory a folder tree. Listing twice detects an edit in between. */
export async function captureFolder(port, rootId, { hmacKey, captured_at, classify = () => "programme-internal", maxDepth = 12, maxPages = 200 }) {
  if (!isUtc(captured_at)) fail("captured_at", "UTC time required");
  const walk = async () => {
    const out = []; const seen = new Set([rootId]);
    const queue = [[rootId, []]];
    while (queue.length) {
      const [id, lineage] = queue.shift();
      if (lineage.length > maxDepth) fail("partial_snapshot", "folder depth limit");
      const parent = sourceKey(hmacKey, id);
      for (const f of await pages((t) => port.listChildren(id, t), maxPages, "partial_snapshot")) {
        const key = sourceKey(hmacKey, f.id);
        out.push({ source_key: key, name: f.name, kind: f.kind, mime: f.mime ?? null, revision: f.revision ?? null, modified_at: f.modified_at ?? null, bytes: f.bytes ?? null, sha256: f.sha256 ?? null, parent_key: parent, lineage: [...lineage, parent] });
        if (f.kind === "folder" && !seen.has(f.id)) { seen.add(f.id); queue.push([f.id, [...lineage, parent]]); }
      }
    }
    return out.sort((a, b) => compare(a.source_key + a.parent_key, b.source_key + b.parent_key));
  };
  const first = await walk();
  if (digest(await walk()) !== digest(first)) fail("mixed_snapshot", "the folder changed during the read");
  const files = first.map((f) => {
    const access_class = classify(f);
    if (!ACCESS_CLASSES.includes(access_class)) fail("access_class");
    return { ...f, access_class };
  });
  const body = { schema: SNAPSHOT_SCHEMA, version: 1, kind: "folder", root_key: sourceKey(hmacKey, rootId), file_count: files.length, files };
  return { ...body, content_digest: digest(body), captured_at };
}
