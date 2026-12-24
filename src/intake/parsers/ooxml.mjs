// DOCX and XLSX to inert text. Formulas are captured as text and never
// evaluated. Macros and embedded objects refuse the file; external links are
// counted and never followed.
import { fail } from "../kit.mjs";
import { readZip } from "../zip.mjs";
import { readXml } from "../xml.mjs";

const dec = new TextDecoder("utf-8", { fatal: true });
function pkg(bytes, limits) {
  const members = new Map(readZip(bytes, limits).map((m) => [m.name, m]));
  if (!members.has("[Content_Types].xml")) fail("ooxml_malformed", "no content types");
  const names = [...members.keys()];
  if (names.some((n) => /vbaProject|\/activeX\/|\/embeddings\/|\.bin$/i.test(n) && !/printerSettings\d*\.bin$/i.test(n))) fail("ooxml_active_content");
  let external = 0;
  const read = (n) => { const m = members.get(n); if (!m) return null; try { return dec.decode(m.bytes()); } catch (e) { if (e.code) throw e; fail("ooxml_malformed", "part is not UTF-8"); } };
  for (const n of names.filter((x) => x.endsWith(".rels"))) readXml(read(n), { open(t, a) { if (t === "Relationship" && a.TargetMode === "External") external++; } });
  return { names, read, external };
}

/** Paragraph blocks in reading order. Deleted and hidden text is dropped and counted. */
export function parseDocx(bytes, limits) {
  const p = pkg(bytes, limits);
  const xml = p.read("word/document.xml") ?? fail("ooxml_malformed", "no document part");
  const blocks = []; let paras = []; let skip = 0, hiddenRun = false, inText = 0, dropped = 0;
  readXml(xml, {
    open(t, a) {
      const cur = paras.at(-1);
      if (t === "p") paras.push({ text: "", style: null });
      else if (t === "del" || t === "moveFrom" || t === "instrText" || t === "Fallback") skip++;
      else if (t === "r") hiddenRun = false;
      else if (t === "vanish" && a["w:val"] !== "0" && a["w:val"] !== "false") hiddenRun = true;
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
  return { blocks, dropped_runs: dropped, external_links: p.external };
}

const colNum = (s) => [...s].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0);
export const colName = (n) => { let s = ""; while (n > 0) { s = String.fromCharCode(65 + (n - 1) % 26) + s; n = Math.floor((n - 1) / 26); } return s; };

/** [{ tab_id, title, index, hidden, rows: [{ r, cells: [{ c, v, f, t }] }] }] */
export function parseXlsx(bytes, limits) {
  const p = pkg(bytes, limits);
  const rels = new Map();
  readXml(p.read("xl/_rels/workbook.xml.rels") ?? fail("ooxml_malformed", "no workbook relationships"), { open(t, a) { if (t === "Relationship" && a.TargetMode !== "External") rels.set(a.Id, a.Target); } });
  const sheets = [];
  readXml(p.read("xl/workbook.xml") ?? fail("ooxml_malformed", "no workbook part"), { open(t, a) { if (t === "sheet") sheets.push({ title: a.name, tab_id: a.sheetId, rel: a["r:id"], hidden: (a.state ?? "visible") !== "visible" }); } });
  const shared = [];
  const ss = p.read("xl/sharedStrings.xml");
  if (ss) { let cur = null, on = 0, ph = 0; readXml(ss, { open(t) { if (t === "si") cur = ""; else if (t === "rPh") ph++; else if (t === "t") on++; }, close(t) { if (t === "si") { shared.push(cur); cur = null; } else if (t === "rPh") ph--; else if (t === "t") on--; }, text(s) { if (cur !== null && on && !ph) cur += s; } }); }
  return {
    external_links: p.external,
    tabs: sheets.map((s, index) => {
      const target = rels.get(s.rel);
      const xml = target ? p.read(target.startsWith("/") ? target.slice(1) : `xl/${target}`) : null;
      if (xml === null) fail("ooxml_malformed", "a sheet part is missing");
      const rows = []; let row = null, cell = null, into = null;
      readXml(xml, {
        open(t, a) {
          if (t === "row") { row = { r: a.r ? Number(a.r) : (rows.at(-1)?.r ?? 0) + 1, cells: [] }; if (!Number.isSafeInteger(row.r) || row.r <= (rows.at(-1)?.r ?? 0)) fail("ooxml_malformed", "row order"); }
          else if (t === "c" && row) {
            const m = a.r ? /^([A-Z]{1,3})([0-9]+)$/.exec(a.r) : null;
            const c = m ? colNum(m[1]) : (row.cells.at(-1)?.c ?? 0) + 1;
            if ((a.r && (!m || Number(m[2]) !== row.r)) || c <= (row.cells.at(-1)?.c ?? 0)) fail("ooxml_malformed", "cell reference");
            cell = { c, v: "", f: null, t: a.t ?? "n" };
          } else if (cell && (t === "v" || t === "f" || t === "t")) { into = t; if (t === "f") cell.f = ""; }
          else if (t === "rPh") into = "skip";
        },
        close(t) {
          if (t === "row") { if (row.cells.length) rows.push(row); row = null; }
          else if (t === "c" && cell) {
            if (cell.t === "s") { const v = shared[Number(cell.v)]; if (v === undefined) fail("ooxml_malformed", "shared string"); cell.v = v; cell.t = "text"; }
            else cell.t = { inlineStr: "text", str: "text", b: "boolean", e: "error", d: "date" }[cell.t] ?? "number";
            if (cell.v !== "" || cell.f !== null) row.cells.push(cell);
            cell = null;
          } else if (t === "v" || t === "f" || t === "t" || t === "rPh") into = null;
        },
        text(x) { if (cell && into === "f") cell.f += x; else if (cell && (into === "v" || into === "t")) cell.v += x; },
      });
      return { tab_id: String(s.tab_id), title: s.title, index, hidden: s.hidden, rows };
    }),
  };
}
