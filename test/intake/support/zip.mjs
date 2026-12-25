// Test-only ZIP and OOXML writer for synthetic fixtures.
import { deflateRawSync, crc32 } from "node:zlib";
const enc = (s) => (typeof s === "string" ? Buffer.from(s) : Buffer.from(s));
/** entries: [{ name, data, store?, flags?, mode?, lie?: {usize,crc}, localName? }] */
export function makeZip(entries) {
  const locals = [], cens = []; let off = 0;
  for (const e of entries) {
    const name = enc(e.name), lname = enc(e.localName ?? e.name), data = enc(e.data ?? ""), body = e.store ? data : deflateRawSync(data), method = e.store ? 0 : 8;
    const crc = e.lie?.crc ?? crc32(data), usize = e.lie?.usize ?? data.length;
    const l = Buffer.alloc(30); l.writeUInt32LE(0x04034b50, 0); l.writeUInt16LE(20, 4); l.writeUInt16LE(e.flags ?? 0, 6); l.writeUInt16LE(method, 8); l.writeUInt32LE(crc, 14); l.writeUInt32LE(body.length, 18); l.writeUInt32LE(usize, 22); l.writeUInt16LE(lname.length, 26);
    const c = Buffer.alloc(46); c.writeUInt32LE(0x02014b50, 0); c.writeUInt16LE((3 << 8) | 20, 4); c.writeUInt16LE(20, 6); c.writeUInt16LE(e.flags ?? 0, 8); c.writeUInt16LE(method, 10); c.writeUInt32LE(crc, 16); c.writeUInt32LE(body.length, 20); c.writeUInt32LE(usize, 24); c.writeUInt16LE(name.length, 28); c.writeUInt32LE(((e.mode ?? 0o100644) << 16) >>> 0, 38); c.writeUInt32LE(off, 42);
    locals.push(l, lname, body); cens.push(c, name); off += 30 + lname.length + body.length;
  }
  const cen = Buffer.concat(cens); const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(entries.length, 8); end.writeUInt16LE(entries.length, 10); end.writeUInt32LE(cen.length, 12); end.writeUInt32LE(off, 16);
  return new Uint8Array(Buffer.concat([...locals, cen, end]));
}
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const CT = { name: "[Content_Types].xml", data: '<?xml version="1.0"?><Types/>' };
/** paragraphs: string | { text, heading, deleted, hidden } */
export function makeDocx(paragraphs, extra = []) {
  const p = paragraphs.map((x) => (typeof x === "string" ? { text: x } : x)).map((x) => {
    const run = `<w:r>${x.hidden ? "<w:rPr><w:vanish/></w:rPr>" : ""}<w:t xml:space="preserve">${esc(x.text)}</w:t></w:r>`;
    return `<w:p>${x.heading ? '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' : ""}${x.deleted ? `<w:del>${run.replace(/w:t\b/g, "w:delText")}</w:del>` : run}</w:p>`;
  }).join("");
  return makeZip([CT, { name: "word/document.xml", data: `<?xml version="1.0"?><w:document xmlns:w="w"><w:body>${p}</w:body></w:document>` }, ...extra]);
}
const col = (n) => { let s = ""; while (n > 0) { s = String.fromCharCode(65 + (n - 1) % 26) + s; n = Math.floor((n - 1) / 26); } return s; };
/** parts replaces or adds package parts by name. tabs: [{ title, id?, hidden?, rows: [[ string | number | { f, v } ]] }] */
export function makeXlsx(tabs, parts = {}) {
  const cell = (v, r, c) => {
    const ref = `${col(c + 1)}${r + 1}`;
    if (v === "" || v === null || v === undefined) return "";
    if (typeof v === "number") return `<c r="${ref}"><v>${v}</v></c>`;
    if (typeof v === "object") return `<c r="${ref}" t="str"><f>${esc(v.f)}</f><v>${esc(v.v)}</v></c>`;
    return `<c r="${ref}" t="inlineStr"><is><t>${esc(v)}</t></is></c>`;
  };
  const made = [CT,
    { name: "xl/workbook.xml", data: `<workbook xmlns:r="r"><sheets>${tabs.map((t, i) => `<sheet name="${esc(t.title)}" sheetId="${t.id ?? i + 1}"${t.hidden ? ' state="hidden"' : ""} r:id="rId${i + 1}"/>`).join("")}</sheets></workbook>` },
    { name: "xl/_rels/workbook.xml.rels", data: `<Relationships>${tabs.map((_, i) => `<Relationship Id="rId${i + 1}" Target="worksheets/sheet${i + 1}.xml"/>`).join("")}</Relationships>` },
    ...tabs.map((t, i) => ({ name: `xl/worksheets/sheet${i + 1}.xml`, data: `<worksheet><sheetData>${t.rows.map((r, ri) => `<row r="${ri + 1}">${r.map((v, ci) => cell(v, ri, ci)).join("")}</row>`).join("")}</sheetData></worksheet>` })),
  ];
  return makeZip([...made.filter((m) => !Object.hasOwn(parts, m.name)), ...Object.entries(parts).map(([name, data]) => ({ name, data }))]);
}
