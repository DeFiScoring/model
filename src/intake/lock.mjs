// One writer per store. The lock belongs to the operating system, through the file lock of the built-in SQLite.
// It ends with the process that holds it, so a killed writer blocks nobody. The file stays and holds no data.
// A lock made of a file that is created and deleted cannot do this: whoever removes a stale one can also remove a new one.
import { fail } from "./kit.mjs";

const BUSY = 5;
export function withLock(file, fn) {
  // Loaded here and not at the start, because Node 22 prints a warning that this module is experimental.
  const { DatabaseSync } = process.getBuiltinModule("node:sqlite"), db = new DatabaseSync(file, { timeout: 0 });
  try {
    try { db.exec("PRAGMA journal_mode = MEMORY; BEGIN EXCLUSIVE"); } catch (e) { if (e.errcode === BUSY) fail("store_locked", "another writer is active"); throw e; }
    return fn();
  } finally { db.close(); }
}
