// Two small helpers beside the anchor that need no database lock. Neither can
// allow anything: if they fail, order or a log line is lost, never a refusal.
import { randomBytes } from 'node:crypto';
import { closeSync, constants, existsSync, fstatSync, lstatSync, mkdirSync, openSync, readSync, readdirSync, renameSync, rmSync, statSync, utimesSync, writeFileSync, writeSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';

const nap = new Int32Array(new SharedArrayBuffer(4));
/** Everything here is synchronous, like the database that it waits for. */
export const pause = (ms) => { Atomics.wait(nap, 0, 0, ms); };

/** A waiter that has not shown up for this long loses its place, so a crashed or stopped process holds up nobody. */
const TICKET = /^[01]-\d{15}-\d{20,}-[0-9a-f]{8}$/;
const STALE_MS = 400; const BEAT_MS = 50; const PATIENCE_MS = Object.freeze({ urgent: 1000, normal: 4000 });

/**
 * Who asks for the write lock next. SQLite lets waiters sleep longer and longer, so a process that writes without a
 * pause always wins. Here a waiter leaves a ticket, and nobody goes ahead of an older one.
 */
export class Queue {
  #dir;
  constructor(dir) { this.#dir = dir; }
  /** Names of the waiters, first one first. */
  // A link instead of the folder is no queue, and only names in the form of a ticket count or are ever removed.
  #waiting() { try { return lstatSync(this.#dir).isDirectory() ? readdirSync(this.#dir).filter((n) => TICKET.test(n)).sort() : []; } catch { return []; } }
  // A time in the future is stale too: the clock was ahead and its owner may be gone. One who still waits renews it.
  #live(name) { try { return Math.abs(Date.now() - statSync(join(this.#dir, name)).mtimeMs) < STALE_MS; } catch { return false; } }
  #drop(name) { try { rmSync(join(this.#dir, name), { force: true }); } catch { /* it goes stale */ } }

  /**
   * Calls attempt() until it returns true, in turn. urgent goes before everybody who is not. Returns false when `ms`
   * have passed. The clock for the wait is monotonic: the wall clock may be what is broken.
   * The order is a courtesy. After PATIENCE_MS a waiter tries for the lock whatever tickets there are, so neither a
   * forged ticket nor a stream of urgent ones can keep out a withdrawal or anybody else.
   */
  take(attempt, { ms, urgent = false }) {
    if (!this.#waiting().length && attempt()) return true;
    const begin = performance.now(); const end = begin + ms; const patience = begin + (urgent ? PATIENCE_MS.urgent : PATIENCE_MS.normal); const mine = `${urgent ? 0 : 1}-${String(Date.now()).padStart(15, '0')}-${String(process.hrtime.bigint()).padStart(20, '0')}-${randomBytes(4).toString('hex')}`; const file = join(this.#dir, mine);
    let kept = -Infinity;
    try {
      for (;;) {
        const now = performance.now();
        if (now - kept > BEAT_MS) {
          const t = new Date();
          // Without a ticket this one waits as before, only without a place.
          try { if (existsSync(file)) utimesSync(file, t, t); else { mkdirSync(this.#dir, { recursive: true, mode: 0o700 }); if (lstatSync(this.#dir).isDirectory()) writeFileSync(file, '', { flag: 'wx', mode: 0o600 }); } } catch { /* see above */ }
          kept = now;
        }
        let first = true;
        if (now < patience) for (const name of this.#waiting()) { if (name >= mine) break; if (this.#live(name)) { first = false; break; } this.#drop(name); }
        if (first && attempt()) return true;
        if (performance.now() >= end) return false;
        pause(1);
      }
    } finally { this.#drop(mine); }
  }
}

// Never through a link: it could lead to any other file.
const APPEND = constants.O_APPEND | constants.O_CREAT | constants.O_WRONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK;
// The writers look at the size first, so their log ends just behind MAX_LOG. Whatever lies behind MAX_READ is not from them.
const MAX_LOG = 262_144; const MAX_READ = 2 * MAX_LOG; const MAX_MORE = 1_048_576;
const size = (f) => { try { return statSync(f).size; } catch { return 0; } };

/** Opened once, and the open file is what gets checked. The path could lead elsewhere a moment later. A pipe never makes anybody wait. */
function withPlain(file, flags, fn) {
  const fd = openSync(file, flags, 0o600);
  try { const s = fstatSync(fd); if (!s.isFile()) throw new Error('not a log file'); return fn(fd, s.size); } finally { closeSync(fd); }
}
const append = (file, text) => withPlain(file, APPEND, (fd) => { writeSync(fd, text); });
/** The size, and what lies between `from` and `limit`. */
const readPlain = (file, from, limit) => withPlain(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK, (fd, size) => {
  const raw = Buffer.alloc(Math.max(0, Math.min(size, limit) - from)); let n = 0;
  while (n < raw.length) { const got = readSync(fd, raw, n, raw.length - n, from + n); if (!got) break; n += got; }
  return { size, raw: raw.subarray(0, n) };
});
/** JSON accepts 1e400 and any depth. The audit does not, and one such line must not keep the others out. */
const plain = (v, depth = 0) => (typeof v === 'number' ? Number.isFinite(v) : v === null || typeof v !== 'object' || (depth < 8 && Object.values(v).every((x) => plain(x, depth + 1))));

/**
 * Refusals while a stop is announced. They must not wait for the database, so they go to a file first. The next
 * transaction that may write takes them into the audit. Beyond a limit only their number is kept.
 */
export class RefusalLog {
  #file;
  constructor(file) { this.#file = file; }
  note(entry) {
    try {
      if (size(this.#file) < MAX_LOG) append(this.#file, `${JSON.stringify(entry)}\n`);
      else if (size(`${this.#file}.more`) < MAX_MORE) append(`${this.#file}.more`, '.');
    } catch { /* still a refusal */ }
  }
  #dir() { return dirname(this.#file); }
  #is(name) { return name.startsWith(`${basename(this.#file)}.taken-`) || name.startsWith(`${basename(this.#file)}.more.taken-`); }
  #taken() { try { return readdirSync(this.#dir()).filter((n) => this.#is(n)).sort(); } catch { return []; } }
  pending() { return existsSync(this.#file) || existsSync(`${this.#file}.more`) || this.#taken().length > 0; }
  /**
   * Takes both files over, each by itself, so that a crash in between loses neither. record(name, read) has to be durable
   * when it returns. It calls read(from) with the place up to which it already has this file, and returns `until`.
   */
  take(record) {
    for (const f of [this.#file, `${this.#file}.more`]) {
      try { renameSync(f, `${f}.taken-${randomBytes(12).toString('hex')}`); } catch (e) { if (e.code !== 'ENOENT') throw e; /* nothing there, or another process was faster */ }
    }
    let failed = null;
    for (const name of this.#taken()) { try { this.#one(name, record); } catch (e) { failed ??= e; /* one odd file does not keep the others out */ } }
    if (failed) throw failed;
  }
  #one(name, record) {
    const file = join(this.#dir(), name); const counted = name.startsWith(`${basename(this.#file)}.more.`);
    const read = (from) => {
      const { size: length, raw } = readPlain(file, from, counted ? 0 : MAX_READ); const out = { entries: [], unreadable: length > MAX_READ && !counted ? 1 : 0, only_counted: counted ? length - from : 0, exact: counted ? length < MAX_MORE : length <= MAX_READ, until: length };
      if (!counted) for (const line of raw.toString('utf8').split('\n').filter(Boolean)) {
        let e = null; try { e = JSON.parse(line); } catch { /* counted below */ }
        if (e !== null && typeof e === 'object' && !Array.isArray(e) && Number.isSafeInteger(e.at) && typeof e.event === 'string' && plain(e)) out.entries.push(e); else out.unreadable += 1;
      }
      return out;
    };
    // Somebody may have opened the file before it was renamed and write to it only now. So look again before it goes.
    try { while (record(name, read) !== lstatSync(file).size); } catch (e) { if (e.code === 'ENOENT') return; /* another process has finished it */ throw e; }
    rmSync(file, { force: true });
  }
}
