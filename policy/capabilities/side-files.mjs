// Two small helpers beside the anchor that need no database lock. Neither can
// allow anything: if they fail, order or a log line is lost, never a refusal.
import { randomBytes } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, utimesSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const nap = new Int32Array(new SharedArrayBuffer(4));
/** Everything here is synchronous, like the database that it waits for. */
export const pause = (ms) => { Atomics.wait(nap, 0, 0, ms); };

/** A waiter that has not shown up for this long loses its place, so a crashed or stopped process holds up nobody. */
const STALE_MS = 400; const BEAT_MS = 50;

/**
 * Who asks for the write lock next. SQLite lets waiters sleep longer and longer, so a process that writes without a
 * pause always wins. Here a waiter leaves a ticket, and nobody goes ahead of an older one.
 */
export class Queue {
  #dir;
  constructor(dir) { this.#dir = dir; }
  /** Names of the waiters, first one first. */
  #waiting() { try { return readdirSync(this.#dir).sort(); } catch { return []; } }
  #live(name) { try { return Date.now() - statSync(join(this.#dir, name)).mtimeMs < STALE_MS; } catch { return false; } }
  #drop(name) { try { rmSync(join(this.#dir, name), { force: true }); } catch { /* it goes stale */ } }

  /**
   * Calls attempt() until it returns true, in turn. urgent goes before everybody who is not. Returns false when `ms`
   * have passed. The clock for the wait is monotonic: the wall clock may be what is broken.
   */
  take(attempt, { ms, urgent = false }) {
    if (!this.#waiting().length && attempt()) return true;
    const end = performance.now() + ms; const mine = `${urgent ? 0 : 1}-${String(Date.now()).padStart(15, '0')}-${String(process.hrtime.bigint()).padStart(20, '0')}-${randomBytes(4).toString('hex')}`; const file = join(this.#dir, mine);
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
        for (const name of this.#waiting()) { if (name >= mine) break; if (this.#live(name)) { first = false; break; } this.#drop(name); }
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
  pending() { return [this.#file, `${this.#file}.taken`].some((f) => existsSync(f)); }
  /**
   * record({ entries, unreadable, more, more_is_exact }, text) has to be durable when it returns. Files that a crash left
   * behind come first; record() sees the same text again then.
   */
  take(record) {
    const taken = `${this.#file}.taken`;
    for (let round = 0; round < 2; round++) {
      if (!existsSync(taken)) {
        if (!existsSync(this.#file)) return;
        if (existsSync(`${this.#file}.more`)) renameSync(`${this.#file}.more`, `${taken}.more`);
        renameSync(this.#file, taken);
      }
      const text = readFileSync(taken, 'utf8'); const entries = []; let unreadable = 0;
      for (const line of text.split('\n').filter(Boolean)) { try { entries.push(JSON.parse(line)); } catch { unreadable += 1; } }
      const more = size(`${taken}.more`);
      record({ entries, unreadable, more, more_is_exact: more < MAX_MORE }, text);
      rmSync(`${taken}.more`, { force: true }); rmSync(taken, { force: true });
    }
  }
}
