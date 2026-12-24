// Bounded ZIP reader (#7). Reads the central directory only, refuses
// anything ambiguous, and inflates under a hard output limit. Never writes.
import { inflateRawSync, crc32 } from "node:zlib";
import { fail } from "./kit.mjs";

export const ZIP_LIMITS = Object.freeze({ max_members: 5000, max_member_bytes: 32 * 1024 * 1024, max_total_bytes: 128 * 1024 * 1024, max_ratio: 200, max_archive_bytes: 64 * 1024 * 1024 });
const EOCD = 0x06054b50, CEN = 0x02014b50, LOC = 0x04034b50;
const utf8 = new TextDecoder("utf-8", { fatal: true });

/** A member name must be a plain relative path on every system: no root, drive, backslash, control or dot segment. */
export function unsafePath(p) {
  if (typeof p !== "string" || p === "" || p.length > 512 || p.includes("\\") || /\p{Cc}/u.test(p) || /^[a-z]:/i.test(p)) return true;
  const parts = p.split("/");
  if (parts.at(-1) === "") parts.pop(); // a directory entry
  // Windows drops a trailing dot or space, which would also turn "x." into "x".
  return parts.length === 0 || parts.some((s) => s === "" || s.endsWith(".") || s.endsWith(" "));
}

/** Returns [{ name, bytes() }] in archive order. Every size and offset is checked before any inflation. */
export function readZip(input, limits = {}) {
  const lim = { ...ZIP_LIMITS, ...limits };
  const buf = Buffer.from(input.buffer, input.byteOffset, input.byteLength);
  if (buf.length > lim.max_archive_bytes) fail("archive_too_large");
  if (buf.length < 22) fail("archive_malformed", "too short");
  let e = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 22 - 65535); i--) {
    if (buf.readUInt32LE(i) === EOCD && i + 22 + buf.readUInt16LE(i + 20) === buf.length) { e = i; break; }
  }
  if (e < 0) fail("archive_malformed", "no end record");
  const count = buf.readUInt16LE(e + 10), cenSize = buf.readUInt32LE(e + 12), cenOff = buf.readUInt32LE(e + 16);
  if (buf.readUInt16LE(e + 4) !== 0 || buf.readUInt16LE(e + 6) !== 0 || buf.readUInt16LE(e + 8) !== count) fail("archive_unsupported", "multi-disk");
  if (count === 0xffff || cenOff === 0xffffffff || cenSize === 0xffffffff) fail("archive_unsupported", "zip64");
  if (cenOff + cenSize !== e) fail("archive_malformed", "directory bounds");
  if (count > lim.max_members) fail("archive_too_many_members");
  const out = []; const seen = new Set(); const spans = [];
  let p = cenOff, total = 0;
  for (let i = 0; i < count; i++) {
    if (p + 46 > e || buf.readUInt32LE(p) !== CEN) fail("archive_malformed", "directory entry");
    const madeBy = buf.readUInt16LE(p + 4) >> 8, flags = buf.readUInt16LE(p + 8), method = buf.readUInt16LE(p + 10);
    const crc = buf.readUInt32LE(p + 16), csize = buf.readUInt32LE(p + 20), usize = buf.readUInt32LE(p + 24);
    const nlen = buf.readUInt16LE(p + 28), xlen = buf.readUInt16LE(p + 30), clen = buf.readUInt16LE(p + 32);
    const mode = buf.readUInt32LE(p + 38) >>> 16, off = buf.readUInt32LE(p + 42);
    if (p + 46 + nlen + xlen + clen > e) fail("archive_malformed", "directory entry bounds");
    const rawName = buf.subarray(p + 46, p + 46 + nlen);
    let name;
    try { name = utf8.decode(rawName); } catch { fail("archive_unsafe_path", "name is not UTF-8"); }
    p += 46 + nlen + xlen + clen;
    if (flags & 0x2041) fail("archive_encrypted");
    if (unsafePath(name)) fail("archive_unsafe_path");
    if (madeBy === 3 && (mode & 0xf000) !== 0 && ![0x8000, 0x4000].includes(mode & 0xf000)) fail("archive_special_file", "symlink or device");
    const key = name.normalize("NFC").toLowerCase().replace(/\/$/, "");
    if (seen.has(key)) fail("archive_duplicate_name");
    seen.add(key);
    if (method !== 0 && method !== 8) fail("archive_unsupported", "compression method");
    if (method === 0 && csize !== usize) fail("archive_malformed", "stored size");
    if (usize > lim.max_member_bytes) fail("archive_member_too_large");
    if (usize > 1024 * 1024 && usize > csize * lim.max_ratio) fail("archive_expansion_ratio");
    total += usize;
    if (total > lim.max_total_bytes) fail("archive_expansion_total");
    if (off + 30 > cenOff || buf.readUInt32LE(off) !== LOC) fail("archive_malformed", "local header");
    const lnlen = buf.readUInt16LE(off + 26), start = off + 30 + lnlen + buf.readUInt16LE(off + 28);
    // Two parsers must not see two names for one member.
    if (!buf.subarray(off + 30, off + 30 + lnlen).equals(rawName) || buf.readUInt16LE(off + 8) !== method) fail("archive_malformed", "local and central headers differ");
    if (start + csize > cenOff) fail("archive_malformed", "member bounds");
    spans.push([off, start + csize]);
    if (name.endsWith("/")) { if (usize) fail("archive_malformed", "directory with data"); continue; }
    out.push({ name, size: usize, bytes() {
      const raw = buf.subarray(start, start + csize);
      let data;
      try { data = method === 0 ? Buffer.from(raw) : inflateRawSync(raw, { maxOutputLength: Math.max(usize, 1) }); } catch { fail("archive_corrupt_member"); }
      if (data.length !== usize || crc32(data) !== crc) fail("archive_corrupt_member");
      return new Uint8Array(data);
    } });
  }
  if (p !== e) fail("archive_malformed", "directory size");
  spans.sort((a, b) => a[0] - b[0]);
  if (spans.some((s, i) => i && s[0] < spans[i - 1][1])) fail("archive_overlapping_members");
  return out;
}
