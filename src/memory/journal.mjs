// Append-only, hash-chained log in a private directory. Its length and head are also kept in a watermark file
// outside the directory, so a restored backup is recognised as old and refused.
import fs from "node:fs";
import path from "node:path";
import { randomBytes } from "node:crypto";
import { canonical, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { stateRoot } from "../lib/state-dir.mjs";
import { withLock } from "../intake/lock.mjs";

const START = "0".repeat(64);
export function openJournal({ dir, watermark, faults = () => {} }) {
  const root = stateRoot({ DSI_HOME: dir }), mark = stateRoot({ DSI_HOME: watermark });
  if (mark === root || mark.startsWith(root + path.sep)) fail("refused", "watermark_inside_store");
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  fs.mkdirSync(path.dirname(mark), { recursive: true, mode: 0o700 });
  const file = path.join(root, "journal.jsonl");

  function read() {
    const seen = fs.existsSync(mark) ? JSON.parse(fs.readFileSync(mark, "utf8")) : null;
    const raw = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
    // A crash during a write leaves a last line without its newline. That entry was never confirmed.
    const lines = raw.slice(0, raw.lastIndexOf("\n") + 1).split("\n").slice(0, -1), entries = [];
    let head = START;
    for (const [i, line] of lines.entries()) {
      let e;
      try { e = JSON.parse(line); } catch { fail("refused", "journal_corrupt"); }
      if (e.seq !== i || e.prev !== head || digest({ seq: e.seq, prev: e.prev, event: e.event }) !== e.digest) fail("refused", "journal_corrupt");
      head = e.digest;
      entries.push(e.event);
      if (seen && seen.count === i + 1 && seen.head !== head) fail("refused", "journal_forked");
    }
    if (!seen && entries.length) fail("refused", "watermark_missing");
    if (seen && seen.count > entries.length) fail("refused", "journal_behind_watermark", "this copy is older than the last confirmed entry");
    return { entries, head, bytes: Buffer.byteLength(lines.length ? `${lines.join("\n")}\n` : "") };
  }
  function setMark(value) {
    const tmp = `${mark}.${randomBytes(6).toString("hex")}`;
    fs.writeFileSync(tmp, canonical(value), { mode: 0o600 });
    fs.renameSync(tmp, mark);
  }
  return {
    entries: () => read().entries,
    /** guard(entries) sees the log under the lock. It throws, or returns false when there is nothing to add. */
    append(event, guard = () => true) {
      return withLock(path.join(root, "writer.lockdb"), () => {
        const { entries, head, bytes } = read(), body = { seq: entries.length, prev: head, event }, e = { ...body, digest: digest(body) };
        if (guard(entries) === false) return null;
        // The first mark comes before the first entry. A crash between them would otherwise look like a lost mark.
        if (!entries.length && !fs.existsSync(mark)) setMark({ count: 0, head: START });
        const fd = fs.openSync(file, fs.existsSync(file) ? "r+" : "wx", 0o600);
        try { fs.ftruncateSync(fd, bytes); fs.writeSync(fd, `${canonical(e)}\n`, bytes); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
        faults("appended");
        setMark({ count: entries.length + 1, head: e.digest });
        return e.digest;
      });
    },
  };
}
