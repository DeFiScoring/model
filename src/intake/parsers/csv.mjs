// CSV as RFC 4180 describes it: a record is a list of fields, and a field is either quoted or plain.
import { fail } from "../kit.mjs";

const PLAIN = /[^",\r\n]*/y, BREAK = /\r\n|\r|\n/y;
/** Records in file order, empty ones included, so that a position in the result is the row number in a spreadsheet. */
export function parseCsv(input) {
  const text = input.replace(/^\ufeff/, ""), records = [];
  let at = 0, record = [];
  const take = (re) => { re.lastIndex = at; const m = re.exec(text); if (m) at = re.lastIndex; return m; };
  /** The quoted field at this place, or null. A loop, because a pattern runs out of stack on a very long field. */
  const quoted = () => {
    if (text[at] !== '"') return null;
    let end = text.indexOf('"', at + 1);
    while (end >= 0 && text[end + 1] === '"') end = text.indexOf('"', end + 2);
    if (end < 0) return null;
    const v = text.slice(at + 1, end).replaceAll('""', '"');
    at = end + 1;
    return v;
  };
  while (at < text.length || record.length) {
    record.push(quoted() ?? take(PLAIN)[0]);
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
