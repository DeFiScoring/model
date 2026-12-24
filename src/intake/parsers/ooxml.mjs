// DOCX and XLSX to inert text. Formulas are captured as text and never
// evaluated. Macros and embedded objects refuse the file; external links are
// counted and never followed.
import { fail, secretKind } from "../kit.mjs";
import { readZip } from "../zip.mjs";
import { readXml } from "../xml.mjs";

const dec = new TextDecoder("utf-8", { fatal: true });
function pkg(bytes, limits) {
  const members = new Map(readZip(bytes, limits).map((m) => [m.name, m]));
  if (!members.has("[Content_Types].xml")) fail("ooxml_malformed", "no content types");
  const names = [...members.keys()];
  if (names.some((n) => /vbaProject|\/activeX\/|\/embeddings\/|\.bin$/i.test(n) && !/printerSettings\d*\.bin$/i.test(n))) fail("ooxml_active_content");
  // Comments, notes and hidden parts are not imported, but the stored original has them.
  for (const m of members.values()) { const raw = Buffer.from(m.bytes()).toString("latin1"); if (secretKind(raw) || secretKind(raw.replace(/<[^>]*>/g, ""))) fail("secret_like_value"); } // a value can be split over several runs
  let external = 0;
  const read = (n) => { const m = members.get(n); if (!m) return null; try { return dec.decode(m.bytes()); } catch (e) { if (e.code) throw e; fail("ooxml_malformed", "part is not UTF-8"); } };
  for (const n of names.filter((x) => x.endsWith(".rels"))) readXml(read(n), { open(t, a) { if (t === "Relationship" && a.TargetMode === "External") external++; } });
  return { names, read, external };
}

const off = (v) => ["0", "false", "off"].includes(v);
/** Whether a style hides text: by itself, through the style it is based on, or through the document defaults. No style means the default one. */
function hiddenStyles(xml) {
  const styles = new Map();
  let id = null, normal = null, defaults = null;
  if (xml) readXml(xml, {
    open(t, a) {
      if (t === "style") { styles.set(id = a["w:styleId"] ?? "", { base: null, hidden: null }); if (a["w:type"] === "paragraph" && ["1", "true", "on"].includes(a["w:default"])) normal = id; }
      else if (t === "docDefaults") defaults = false;
      else if (id === null && defaults !== null && t === "vanish") defaults = !off(a["w:val"]);
      else if (id !== null && t === "basedOn") styles.get(id).base = a["w:val"] ?? null;
      else if (id !== null && t === "vanish") styles.get(id).hidden = !off(a["w:val"]);
    },
    close(t) { if (t === "style") id = null; }, text() {},
  });
  const hides = (s, seen = new Set()) => { const x = styles.get(s); if (!x || seen.has(s)) return defaults ?? false; return x.hidden ?? hides(x.base, seen.add(s)); };
  return { paragraph: (s) => hides(s ?? normal), character: (s) => styles.has(s) && (styles.get(s).hidden ?? hides(styles.get(s).base)) };
}

/** Paragraph blocks in reading order. Deleted and hidden text is dropped and counted. References to notes and comments are counted. */
export function parseDocx(bytes, limits) {
  const p = pkg(bytes, limits);
  const xml = p.read("word/document.xml") ?? fail("ooxml_malformed", "no document part");
  const blocks = []; let paras = []; let skip = 0, hiddenRun = false, inText = 0, dropped = 0, unread_notes = 0;
  const hidden = hiddenStyles(p.read("word/styles.xml"));
  readXml(xml, {
    open(t, a) {
      const cur = paras.at(-1);
      if (t === "p") paras.push({ text: "", style: null });
      else if (t === "del" || t === "moveFrom" || t === "instrText" || t === "Fallback") skip++;
      else if (t === "r") hiddenRun = hidden.paragraph(cur?.style);
      else if (t === "rStyle") hiddenRun ||= hidden.character(a["w:val"]);
      else if (t === "vanish") hiddenRun = !off(a["w:val"]);
      else if (["footnoteReference", "endnoteReference", "commentReference"].includes(t)) unread_notes++;
      else if (t === "t" || t === "delText") inText++;
      else if (!cur) return;
      else if (t === "pStyle") cur.style = a["w:val"] ?? null;
      else if ((t === "tab" || t === "br" || t === "cr") && !skip) cur.text += t === "tab" ? "\t" : "\n";
    },
    close(t) {
      if (t === "del" || t === "moveFrom" || t === "instrText" || t === "Fallback") skip--;
      else if (t === "t" || t === "delText") inText--;
      else if (t === "p") { const x = paras.pop(); if (x.text.trim()) blocks.push({ text: x.text, heading: /^(Heading|Title)/i.test(x.style ?? "") }); }
    },
    text(s) { if (!inText || !paras.length) return; if (skip || hiddenRun) { dropped++; return; } paras.at(-1).text += s; },
  });
  return { blocks, dropped_runs: dropped, unread_notes, external_links: p.external };
}

const colNum = (s) => [...s].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0);
export const colName = (n) => { let s = ""; while (n > 0) { s = String.fromCharCode(65 + (n - 1) % 26) + s; n = Math.floor((n - 1) / 26); } return s; };

/** For each cell format, whether it shows a number as a date. An elapsed time such as [h]:mm is a number. */
function dateFormats(xml) {
  const custom = new Map(), out = [];
  let inCells = false;
  if (xml) readXml(xml, {
    open(t, a) {
      if (t === "numFmt") custom.set(a.numFmtId, a.formatCode ?? "");
      else if (t === "cellXfs") inCells = true;
      else if (t === "xf" && inCells) { const n = Number(a.numFmtId ?? 0), format = (custom.get(a.numFmtId) ?? "").replace(/"[^"]*"|\\.|[_*]./g, ""), elapsed = /\[[hms]+\]/i.test(format) || (n === 46 && !custom.has(a.numFmtId)), code = format.replace(/\[[^\]]*\]/g, ""); out.push(elapsed ? false : custom.has(a.numFmtId) ? /[ymdhs]/i.test(code) && !/general/i.test(code) : (n >= 14 && n <= 22) || (n >= 45 && n <= 47)); }
    },
    close(t) { if (t === "cellXfs") inCells = false; }, text() {},
  });
  return out;
}
/** A date serial as ISO text. Serials below 61 lie before a leap day that never existed, so they stay as they are. */
function serialDate(v, date1904) {
  const n = Number(v);
  if (!Number.isFinite(n) || n < (date1904 ? 0 : 61) || n > 2_958_465) return null;
  const s = new Date(Math.round((n - (date1904 ? 24_107 : 25_569)) * 86_400) * 1000).toISOString();
  return Number.isInteger(n) ? s.slice(0, 10) : s.replace(".000Z", "");
}

/** [{ tab_id, title, index, hidden, rows: [{ r, cells: [{ c, v, f, t }] }] }] */
export function parseXlsx(bytes, limits) {
  const p = pkg(bytes, limits);
  const rels = new Map();
  readXml(p.read("xl/_rels/workbook.xml.rels") ?? fail("ooxml_malformed", "no workbook relationships"), { open(t, a) { if (t === "Relationship" && a.TargetMode !== "External") rels.set(a.Id, a.Target); } });
  const sheets = [], dates = dateFormats(p.read("xl/styles.xml"));
  let date1904 = false;
  readXml(p.read("xl/workbook.xml") ?? fail("ooxml_malformed", "no workbook part"), { open(t, a) { if (t === "workbookPr") date1904 = ["1", "true"].includes(a.date1904); else if (t === "sheet") sheets.push({ title: a.name, tab_id: a.sheetId, rel: a["r:id"], hidden: (a.state ?? "visible") !== "visible" }); } });
  const shared = [];
  const ss = p.read("xl/sharedStrings.xml");
  if (ss) { let cur = null, on = 0, ph = 0; readXml(ss, { open(t) { if (t === "si") cur = ""; else if (t === "rPh") ph++; else if (t === "t") on++; }, close(t) { if (t === "si") { shared.push(cur); cur = null; } else if (t === "rPh") ph--; else if (t === "t") on--; }, text(s) { if (cur !== null && on && !ph) cur += s; } }); }
  return {
    external_links: p.external,
    tabs: sheets.map((s, index) => {
      const target = rels.get(s.rel);
      const xml = target ? p.read(target.startsWith("/") ? target.slice(1) : `xl/${target}`) : null;
      if (xml === null) fail("ooxml_malformed", "a sheet part is missing");
      const rows = []; let row = null, cell = null, into = null, phonetic = 0;
      const hiddenCols = [], on = (v) => v === "1" || v === "true";
      readXml(xml, {
        open(t, a) {
          if (t === "col" && on(a.hidden)) hiddenCols.push([Number(a.min), Number(a.max)]);
          else if (t === "row") { row = { r: a.r ? Number(a.r) : (rows.at(-1)?.r ?? 0) + 1, cells: [], ...(on(a.hidden) ? { hidden: true } : {}) }; if (!Number.isSafeInteger(row.r) || row.r <= (rows.at(-1)?.r ?? 0)) fail("ooxml_malformed", "row order"); }
          else if (t === "c" && row) {
            const m = a.r ? /^([A-Z]{1,3})([0-9]+)$/.exec(a.r) : null;
            const c = m ? colNum(m[1]) : (row.cells.at(-1)?.c ?? 0) + 1;
            if ((a.r && (!m || Number(m[2]) !== row.r)) || c <= (row.cells.at(-1)?.c ?? 0)) fail("ooxml_malformed", "cell reference");
            cell = { c, v: "", f: null, t: a.t ?? "n", ...(hiddenCols.some(([x, y]) => c >= x && c <= y) ? { hidden: true } : {}) };
            if (cell.t === "n" && dates[Number(a.s ?? 0)]) cell.t = "serial";
          } else if (t === "rPh") phonetic++;
          else if (cell && !phonetic && (t === "v" || t === "f" || t === "t")) { into = t; if (t === "f") cell.f = ""; }
        },
        close(t) {
          if (t === "row") { if (row.cells.length) rows.push(row); row = null; }
          else if (t === "c" && cell) {
            if (cell.t === "s") { const v = cell.v === "" ? "" : /^\d+$/.test(cell.v) ? shared[Number(cell.v)] : undefined; if (v === undefined) fail("ooxml_malformed", "shared string"); cell.v = v; cell.t = "text"; }
            else if (cell.t === "serial") { const d = cell.v === "" ? null : serialDate(cell.v, date1904); cell.t = d ? "date" : "number"; cell.v = d ?? cell.v; }
            else cell.t = { inlineStr: "text", str: "text", b: "boolean", e: "error", d: "date" }[cell.t] ?? "number";
            if (cell.v !== "" || cell.f !== null) row.cells.push(cell);
            cell = null;
          } else if (t === "rPh") phonetic--;
          else if (t === "v" || t === "f" || t === "t") into = null;
        },
        text(x) { if (cell && into === "f") cell.f += x; else if (cell && (into === "v" || into === "t")) cell.v += x; },
      });
      return { tab_id: String(s.tab_id), title: s.title, index, hidden: s.hidden, rows };
    }),
  };
}
