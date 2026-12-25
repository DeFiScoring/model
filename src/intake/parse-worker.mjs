// Runs one parse in a separate process: bytes on stdin, JSON on stdout.
// Started by restricted.mjs with the Node permission model, no environment and
// a heap limit. Input: 4-byte big-endian header length, JSON header, bytes.
import { parseMember } from "./parsers/index.mjs";

const chunks = [];
for await (const c of process.stdin) chunks.push(c);
const b = Buffer.concat(chunks);
const n = b.readUInt32BE(0);
let out;
try {
  const h = JSON.parse(b.subarray(4, 4 + n).toString("utf8"));
  out = { ok: true, result: parseMember({ ...h, bytes: new Uint8Array(b.subarray(4 + n)) }) };
} catch (e) {
  out = { ok: false, code: typeof e?.code === "string" && /^[a-z][a-z0-9_]*$/.test(e.code) ? e.code : "parser_error" };
}
process.stdout.write(JSON.stringify(out));
