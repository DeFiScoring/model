// One writer per store. A lock whose process has ended is taken over, so a killed process blocks nobody.
import fs from "node:fs";
import { fail } from "./kit.mjs";

const held = new Set();
const running = (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return e.code === "EPERM"; } };
function claim(file) {
  try { fs.writeFileSync(file, String(process.pid), { flag: "wx", mode: 0o600 }); return true; } catch (e) { if (e.code === "EEXIST") return false; throw e; }
}
/** True when the writer named in the lock is gone. A lock with our own number that we do not hold is from an earlier process. */
function abandoned(file) {
  let text;
  try { text = fs.readFileSync(file, "utf8"); } catch (e) { if (e.code === "ENOENT") return true; throw e; }
  const pid = Number(text);
  // An empty file is a lock that is just being written.
  if (!Number.isSafeInteger(pid) || pid < 1) return false;
  return pid === process.pid ? !held.has(file) : !running(pid);
}
export function withLock(file, fn) {
  if (!claim(file)) {
    // A second lock around the takeover, so that two processes cannot both decide to remove the first one.
    const takeover = `${file}.takeover`;
    if (held.has(file) || !abandoned(file) || !claim(takeover)) fail("store_locked", "another writer is active");
    try { if (!abandoned(file)) fail("store_locked"); fs.rmSync(file, { force: true }); if (!claim(file)) fail("store_locked"); } finally { fs.rmSync(takeover, { force: true }); }
  }
  held.add(file);
  try { return fn(); } finally { held.delete(file); fs.rmSync(file, { force: true }); }
}
