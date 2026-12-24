// CSV as RFC 4180 describes it: a record is a list of fields, and a field is either quoted or plain.
import { fail } from "../kit.mjs";

const QUOTED = /"([^"]*(?:""[^"]*)*)"/y, PLAIN = /[^",\r\n]*/y, BREAK = /\r\n|\r|\n/y;
/** Records in file order, empty ones included, so that a position in the result is the row number in a spreadsheet. */
export function parseCsv(input) {
  const text = input.replace(/^\ufeff/, ""), records = [];
  let at = 0, record = [];
  const take = (re) => { re.lastIndex = at; const m = re.exec(text); if (m) at = re.lastIndex; return m; };
  while (at < text.length || record.length) {
    const quoted = take(QUOTED);
    record.push(quoted ? quoted[1].replaceAll('""', '"') : take(PLAIN)[0]);
    if (text[at] === ",") { at++; continue; }
    if (at < text.length && !take(BREAK)) fail("csv_malformed", `record ${records.length + 1}`);
    records.push(record);
    record = [];
  }
  return records;
}
/** A spreadsheet runs a cell that starts with one of these characters, unless it is a number. It is kept as text and flagged. */
export const isFormulaLike = (v) => v !== "" && "=+-@\t\r".includes(v[0]) && !(v.trim() && Number.isFinite(Number(v)));
const field = (v) => (["\"", ",", "\r", "\n"].some((c) => v.includes(c)) ? `"${v.replaceAll('"', '""')}"` : v);
export const toCsv = (rows) => rows.map((r) => `${r.map(field).join(",")}\r\n`).join("");
