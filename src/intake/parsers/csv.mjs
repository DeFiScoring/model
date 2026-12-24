// RFC 4180 CSV with line numbers. Same refusals as the upstream register importer.
import { fail } from "../kit.mjs";

export function parseCsv(text) {
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const rows = []; let row = [], field = "", quoted = false, started = false, line = 1, first = 1;
  const endField = () => { row.push(field); field = ""; started = false; };
  const endRow = () => { endField(); rows.push({ line: first, cells: row }); row = []; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i++; continue; }
        quoted = false;
        const n = text[i + 1];
        if (n !== undefined && n !== "," && n !== "\r" && n !== "\n") fail("csv_malformed", `text after a closing quote on line ${line}`);
      } else { if (c === "\n") line++; field += c; }
    } else if (c === '"') { if (started) fail("csv_malformed", `quote inside a field on line ${line}`); quoted = started = true; }
    else if (c === ",") endField();
    else if (c === "\r" || c === "\n") { if (c === "\r" && text[i + 1] === "\n") i++; endRow(); line++; first = line; }
    else { field += c; started = true; }
  }
  if (quoted) fail("csv_malformed", "unterminated quoted field");
  if (field || row.length || started) endRow();
  return rows;
}
/** Text a spreadsheet would run as a formula. Kept as text, only flagged. */
export const isFormulaLike = (v) => /^[=@\t\r]/.test(v) || (/^[+-]/.test(v) && !/^[+-]?\d+(\.\d+)?$/.test(v));
export const toCsv = (rows) => rows.map((r) => r.map((v) => (/[",\r\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v)).join(",")).join("\r\n") + "\r\n";
