// One writer per store. The lock belongs to the operating system, through the file lock of the built-in SQLite.
// It ends with the process that holds it, so a killed writer blocks nobody. The file stays and holds no data.
// The process that holds it must not read or copy the lock file, because that ends the lock.
// A lock made of a file that is created and deleted cannot do this: whoever removes a stale one can also remove a new one.
import { fail } from "./kit.mjs";

const BUSY = 5, OTHER_FILE = 26;
export function withLock(file, fn) {
  // Loaded here and not at the start, because Node 22 prints a warning that this module is experimental.
  const sqlite = process.getBuiltinModule("node:sqlite");
  if (!sqlite) fail("runtime_unsupported", "the store lock needs Node 22.13 or later");
  const db = new sqlite.DatabaseSync(file, { timeout: 0 });
  try {
    try { db.exec("PRAGMA journal_mode = MEMORY; BEGIN EXCLUSIVE"); } catch (e) { if (e.errcode === BUSY) fail("store_locked", "another writer is active"); if (e.errcode === OTHER_FILE) fail("store_lock_damaged", "delete the lock file while no writer runs"); throw e; }
    return fn();
  } finally { db.close(); }
}
