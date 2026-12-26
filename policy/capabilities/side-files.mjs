// Two small helpers beside the anchor that need no database lock. Neither can
// allow anything: if they fail, order or a log line is lost, never a refusal.
import { randomBytes } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, utimesSync, writeFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';

const nap = new Int32Array(new SharedArrayBuffer(4));
/** Everything here is synchronous, like the database that it waits for. */
export const pause = (ms) => { Atomics.wait(nap, 0, 0, ms); };

/** A waiter that has not shown up for this long loses its place, so a crashed or stopped process holds up nobody. */
const STALE_MS = 400; const BEAT_MS = 50; const PATIENCE_MS = Object.freeze({ urgent: 1000, normal: 4000 });

/**
 * Who asks for the write lock next. SQLite lets waiters sleep longer and longer, so a process that writes without a
 * pause always wins. Here a waiter leaves a ticket, and nobody goes ahead of an older one.
 */
export class Queue {
  #dir;
  constructor(dir) { this.#dir = dir; }
  /** Names of the waiters, first one first. */
  #waiting() { try { return readdirSync(this.#dir).sort(); } catch { return []; } }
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
          try { if (existsSync(file)) utimesSync(file, t, t); else { mkdirSync(this.#dir, { recursive: true, mode: 0o700 }); writeFileSync(file, '', { mode: 0o600 }); } } catch { /* see above */ }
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

const MAX_LOG = 262_144; const MAX_MORE = 1_048_576;
const size = (f) => { try { return statSync(f).size; } catch { return 0; } };

/**
 * Refusals while a stop is announced. They must not wait for the database, so they go to a file first. The next
 * transaction that may write takes them into the audit. Beyond a limit only their number is kept.
 */
export class RefusalLog {
  #file;
  constructor(file) { this.#file = file; }
  note(entry) {
    try {
      if (size(this.#file) < MAX_LOG) appendFileSync(this.#file, `${JSON.stringify(entry)}\n`, { mode: 0o600 });
      else if (size(`${this.#file}.more`) < MAX_MORE) appendFileSync(`${this.#file}.more`, '.', { mode: 0o600 });
    } catch { /* still a refusal */ }
  }
  #taken() { const dir = dirname(this.#file); const start = `${basename(this.#file)}.taken-`; try { return readdirSync(dir).filter((n) => n.startsWith(start) && !n.endsWith('.more')).sort().map((n) => join(dir, n)); } catch { return []; } }
  pending() { return existsSync(this.#file) || this.#taken().length > 0; }
  /**
   * record({ batch, entries, unreadable, more, more_is_exact }) has to be durable when it returns, and has to ignore a
   * batch that it has seen. Files that a crash left behind, or that another process is taking right now, come first.
   */
  take(record) {
    if (existsSync(this.#file)) {
      const taken = `${this.#file}.taken-${randomBytes(12).toString('hex')}`;
      try {
        if (existsSync(`${this.#file}.more`)) renameSync(`${this.#file}.more`, `${taken}.more`);
        renameSync(this.#file, taken);
      } catch (e) { if (e.code !== 'ENOENT') throw e; /* another process was faster */ }
    }
    for (const taken of this.#taken()) {
      let done = 0;
      // Somebody may have opened the file before it was renamed and write to it only now. So look again before it goes.
      for (;;) {
        let raw; try { raw = readFileSync(taken); } catch (e) { if (e.code === 'ENOENT') break; throw e; }
        if (raw.length === done) { rmSync(`${taken}.more`, { force: true }); rmSync(taken, { force: true }); break; }
        const entries = []; let unreadable = 0; const more = done ? 0 : size(`${taken}.more`);
        for (const line of raw.subarray(done).toString('utf8').split('\n').filter(Boolean)) {
          let e = null; try { e = JSON.parse(line); } catch { /* counted below */ }
          if (e !== null && typeof e === 'object' && !Array.isArray(e) && Number.isSafeInteger(e.at) && typeof e.event === 'string') entries.push(e); else unreadable += 1;
        }
        record({ batch: `${basename(taken).split('-').at(-1)}-${done}`, entries, unreadable, more, more_is_exact: more < MAX_MORE });
        done = raw.length;
      }
    }
  }
}
