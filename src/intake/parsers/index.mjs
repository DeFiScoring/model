// One entry point: bytes in, inert text out. No I/O.
//
// Every parsed document has one normalized text. A segment is a character range
// of that text, so a citation can be resolved and re-hashed. Spreadsheet rows
// also carry their native tab and range.
import { fail, injectionSuspect, normalizeText, present, secretInPart, secretKind, sha256 } from "../kit.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { readZip } from "../zip.mjs";
import { parseDocx, parseXlsx, colName } from "./ooxml.mjs";
import { parseCsv, isFormulaLike } from "./csv.mjs";

export const PARSER_VERSION = "dsi-parse/5";
export const LIMITS = Object.freeze({ max_text_chars: 20_000_000, max_segments: 200_000, chunk_chars: 2400 });
const TEXT_EXT = new Set(["md", "markdown", "txt", "json", "jsonl", "yaml", "yml", "toml", "js", "mjs", "cjs", "ts", "tsx", "jsx", "sql", "py", "sol", "vy", "rs", "go", "css", "html", "sh"]);
export const extOf = (n) => (/\.([a-z0-9]{1,10})$/i.exec(n)?.[1] ?? "").toLowerCase();
export const mediaOf = (name) => {
  const e = extOf(name);
  return e === "docx" || e === "xlsx" || e === "csv" || e === "pdf" || e === "zip" ? e : TEXT_EXT.has(e) ? "text" : null;
};
const NESTED = Object.freeze({ depth: 3, archives: 1000, bytes: 256 * 1024 * 1024 });
const isArchive = (b) => startsZip(b) && ((b[2] === 3 && b[3] === 4) || (b[2] === 5 && b[3] === 6));
/** A credential in the bytes, in a part of an Office file, or in an archive inside the archive. All nested archives share one budget. */
function secretInside(data, limits, left, depth = 0) {
  if (secretInPart(Buffer.from(data).toString("latin1"))) return true;
  if (!isArchive(data)) return false;
  if (depth === NESTED.depth || --left.archives < 0) fail("archive_nested_over_limits");
  try {
    return readZip(data, limits).some((m) => {
      if (m.name.endsWith("/")) return false;
      const b = m.bytes();
      if ((left.bytes -= b.length) < 0) fail("archive_nested_over_limits");
      return secretInside(b, limits, left, depth + 1);
    });
  } catch (e) {
    // A nested archive that cannot be read is skipped like any other container.
    if (e instanceof DsiError && e.code === "archive_malformed") return false;
    throw e;
  }
}
const startsZip = (b) => b.length > 3 && b[0] === 0x50 && b[1] === 0x4b;
const decode = (bytes) => { let t; try { t = new TextDecoder("utf-8", { fatal: true }).decode(bytes); } catch { fail("text_not_utf8"); } if (t.includes("\u0000")) fail("text_binary"); return t; };

/** A range too long for one chunk becomes consecutive ranges, cut at a line or word where possible. */
function split(text, seg) {
  const { chunk_chars } = LIMITS;
  const out = [];
  let { start } = seg;
  while (seg.end - start > chunk_chars * 1.5) {
    const w = text.slice(start, start + chunk_chars);
    const at = Math.max(w.lastIndexOf("\n"), w.lastIndexOf(" "));
    let n = at > chunk_chars / 2 ? at + 1 : chunk_chars;
    if (/[\ud800-\udbff]/.test(w[n - 1])) n--;
    out.push({ ...seg, start, end: start + n });
    start += n;
  }
  out.push({ ...seg, start });
  return out.length === 1 ? out : out.map((s, i) => ({ ...s, part: i + 1, parts: out.length }));
}
/** Joins units with newlines and groups them into chunk-sized ranges. A heading starts a new range. */
function flow(units) {
  const segments = [];
  let at = 0, start = 0, end = 0;
  const text = units.map((u) => u.text).join("\n");
  const flush = (next) => { if (text.slice(start, end).trim()) segments.push({ start, end }); start = end = next; };
  for (const u of units) {
    const size = end - start;
    if (size && (size + u.text.length > LIMITS.chunk_chars || (size > 200 && u.heading) || (size > LIMITS.chunk_chars * 0.6 && !u.text.trim()))) flush(at);
    end = at + u.text.length;
    at = end + 1;
  }
  flush(at);
  return { text, segments };
}
const lines = (raw) => flow(normalizeText(raw.replace(/^\ufeff/, "")).split("\n").map((l) => ({ text: l, heading: /^#{1,6} /.test(l) })));

/** A JSON file has to be valid. Its strings are checked as a program would read them, so an escape cannot hide a credential or an order. */
function jsonText(raw, ext) {
  const text = raw.replace(/^\ufeff/, ""), strings = [], todo = [];
  try { todo.push(...(ext === "jsonl" ? text.split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l)) : [JSON.parse(text)])); } catch { fail("json_malformed"); }
  while (todo.length) {
    const v = todo.pop();
    if (typeof v === "string") strings.push(v);
    else if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) { if (!Array.isArray(v)) strings.push(k); todo.push(x); }
  }
  if (strings.some((s) => secretKind(s))) fail("secret_like_value");
  return { ...lines(raw), suspect: strings.some((s) => injectionSuspect(s)) };
}
const textDoc = (raw, name) => (["json", "jsonl"].includes(extOf(name)) ? jsonText(raw, extOf(name)) : lines(raw));

/** A row as `header: value` lines. A formula is recorded beside the displayed value. */
const rowText = (header, cells) => cells.filter((c) => c.v !== "" || present(c.f))
  .map((c) => `${header.get(c.c) || colName(c.c)}: ${normalizeText(c.v)}${present(c.f) ? ` [formula ${normalizeText(c.f)}]` : ""}`).join("\n");

function tables(tabs) {
  const segments = [];
  let text = "", hidden_cells = 0;
  for (const { title, rows: all } of tabs) {
    // A reader does not see a hidden row or column, so it is not imported either. It is counted.
    const rows = all.map((r) => { const cells = r.cells.filter((c) => !r.hidden && !c.hidden); hidden_cells += r.cells.length - cells.length; return { ...r, cells }; }).filter((r) => r.cells.length);
    // A hidden first row still names the columns.
    const header = new Map((all[0]?.cells ?? []).map((c) => [c.c, normalizeText(c.v).trim()]));
    for (const r of rows.filter((x) => x.r !== all[0].r)) {
      const t = rowText(header, r.cells);
      if (!t.trim()) continue;
      const start = text ? text.length + 1 : 0;
      text += (text ? "\n" : "") + t;
      segments.push({
        start, end: text.length, range: { tab: title, range: `A${r.r}:${colName(r.cells.at(-1).c)}${r.r}` },
        row: Object.fromEntries(r.cells.map((c) => [header.get(c.c) || colName(c.c), c.v])),
        ...(r.cells.some((c) => present(c.f) || isFormulaLike(c.v)) ? { formula: true } : {}),
      });
    }
  }
  return { text, segments, hidden_cells };
}

/**
 * parseMember({ name, bytes }) -> { media, documents, notes, tabs? }
 * documents: [{ member, sha256, text, segments: [{ start, end, range?, row?, part?, parts? }] }].
 * An archive gives one document per member. Everything else gives one, with member null.
 * A PDF is never parsed here: it is refused unless an isolated parser is configured (see the importer).
 */
export function parseMember({ name, bytes, limits }) {
  const media = mediaOf(name);
  if (!media) fail("unsupported_type");
  if (media === "pdf") fail("isolated_parser_required");
  if (["docx", "xlsx", "zip"].includes(media) !== startsZip(bytes)) fail("type_mismatch", "content does not match the extension");
  const documents = [];
  const add = (doc, member = null, data = bytes) => documents.push({ member, sha256: sha256(data), ...doc });
  // The original is stored too, so a credential in a part that is not imported still refuses the file.
  const left = { archives: NESTED.archives, bytes: NESTED.bytes }, noSecret = (data) => { if (secretInside(data, limits, left)) fail("secret_like_value"); };
  let tabs, notes = {};
  if (media === "text") add(textDoc(decode(bytes), name));
  else if (media === "csv") {
    // The row number is the position in the file. Empty rows count.
    const rows = parseCsv(decode(bytes)).map((r, i) => ({ r: i + 1, cells: r.map((v, j) => ({ c: j + 1, v, f: null })) })).filter((r) => r.cells.some((c) => c.v.trim()));
    tabs = [{ title: "csv", hidden: false, rows }];
    { const { hidden_cells: _none, ...doc } = tables(tabs); add(doc); }
  } else if (media === "docx") {
    const d = parseDocx(bytes, limits);
    notes = { dropped_runs: d.dropped_runs, external_links: d.external_links, unread_notes: d.unread_notes };
    add(flow(d.blocks.map((b) => ({ text: normalizeText(b.text), heading: b.heading }))));
  } else if (media === "xlsx") {
    const w = parseXlsx(bytes, limits);
    tabs = w.tabs;
    if (new Set(tabs.map((t) => t.title)).size !== tabs.length) fail("duplicate_tab_title");
    const { hidden_cells, ...doc } = tables(tabs);
    notes = { external_links: w.external_links, hidden_cells };
    add(doc);
  } else {
    notes = { members: 0, skipped: {} };
    const skip = (r) => { notes.skipped[r] = (notes.skipped[r] ?? 0) + 1; };
    for (const m of readZip(bytes, limits)) {
      if (!m.name.endsWith("/")) noSecret(m.bytes());
      if (/(^|\/)(node_modules|\.git)\//.test(m.name)) { skip("generated_tree"); continue; }
      if (mediaOf(m.name) !== "text") { skip(mediaOf(m.name) ? "nested_container" : "unsupported_type"); continue; }
      const data = m.bytes(); // a corrupt member refuses the archive
      try { add(textDoc(decode(data), m.name), m.name, data); notes.members++; } catch (e) { if (!(e instanceof DsiError)) throw e; skip(e.code); }
    }
  }
  for (const d of documents) {
    d.segments = d.segments.flatMap((s) => split(d.text, s));
    for (const s of d.segments) if (d.suspect || injectionSuspect(d.text.slice(s.start, s.end))) s.injection_suspect = true;
    delete d.suspect;
  }
  const kept = documents.filter((d) => d.segments.length);
  if (kept.reduce((n, d) => n + d.segments.length, 0) > LIMITS.max_segments || kept.reduce((n, d) => n + d.text.length, 0) > LIMITS.max_text_chars) fail("text_over_limits");
  if (!kept.length) fail("no_extractable_text");
  return { media, documents: kept, notes, ...(tabs ? { tabs } : {}) };
}
