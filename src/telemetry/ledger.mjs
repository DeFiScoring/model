/* Append-only, hash-chained task ledger (#11).
 *
 * One JSON object per line. Every field is checked against an allowlist of
 * names and shapes, so a prompt, an answer, an absolute path or a free-text
 * message has no field it could be written to. An event_id seen before with
 * the same content is a no-op; with other content it is an error.
 */
import fs from "node:fs";
import { canonical, sha256 as sha } from "../lib/canonical.mjs";
import { DsiError } from "../lib/errors.mjs";

export const LEDGER_SCHEMA = "dsi.ledger.v1";
export const KINDS = Object.freeze(["reserve", "settle", "memory_released", "breach", "halt", "resume", "review"]);
export const OUTCOMES = Object.freeze(["completed", "failed", "cancelled", "timeout", "halted", "refused", "orphaned"]);
export const DECISIONS = Object.freeze(["accepted", "rejected"]);

const ID = /^[A-Za-z0-9][A-Za-z0-9._:@#-]{0,127}(\/[A-Za-z0-9][A-Za-z0-9._:@#-]{0,127})?$/;
const CODE = /^[a-z][a-z0-9_]{0,79}$/;
const id = (v) => typeof v === "string" && ID.test(v);
const code = (v) => typeof v === "string" && CODE.test(v);
const count = (v) => Number.isSafeInteger(v) && v >= 0;
const measure = (v) => typeof v === "number" && Number.isFinite(v) && v >= 0;
const orNull = (f) => (v) => v === null || f(v);
const oneOf = (xs) => (v) => xs.includes(v);

export const FIELDS = Object.freeze({
  event_id: id, kind: oneOf(KINDS), at: (v) => typeof v === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(v),
  task_id: id, attempt: count, span_id: id, reservation_id: id, owner: id, actor: id,
  pool: code, model_id: id, backend: id, synthetic: (v) => typeof v === "boolean",
  context_tokens: count, tokens_reserved: count, tokens_in: orNull(count), tokens_out: orNull(count), tokens_charged: count, tokens_basis: oneOf(["actual", "reserved", "none"]),
  steps: count, wall_reserved_ms: count, wall_ms: measure, queue_ms: orNull(measure), cold_load_ms: orNull(measure), ttft_ms: orNull(measure), decode_ms: orNull(measure),
  shared_bytes: count, own_bytes: count, peak_bytes: orNull(count), energy_wh: orNull(measure),
  currency: (v) => typeof v === "string" && /^[A-Z]{3}$/.test(v), review_minutes: orNull(measure),
  outcome: oneOf(OUTCOMES), decision: oneOf(DECISIONS), error_code: orNull(code), reason: code, limit: code, retry: (v) => typeof v === "boolean",
});
const REQUIRED = Object.freeze({
  reserve: ["task_id", "attempt", "reservation_id", "pool", "owner", "tokens_reserved", "wall_reserved_ms", "steps", "shared_bytes", "own_bytes"],
  settle: ["task_id", "attempt", "reservation_id", "outcome", "tokens_charged", "tokens_basis", "wall_ms"],
  "memory_released": ["reservation_id"], breach: ["task_id", "reason", "limit"], halt: ["reason"], resume: ["actor", "reason"],
  review: ["task_id", "actor", "decision", "review_minutes"],
});

export class LedgerError extends DsiError {
  constructor(code, detail) {
    super(code === "ledger_unavailable" ? "unavailable" : code === "ledger_corrupt" ? "drift" : "usage", code, detail);
    this.name = "LedgerError";
  }
}

export function validateEvent(e) {
  /* Name the field, never its value: the value may be what must not be logged. */
  for (const [k, v] of Object.entries(e)) {
    if (!Object.hasOwn(FIELDS, k)) throw new LedgerError("field_not_allowed", /^[a-z_]{1,32}$/.test(k) ? k : "unnamed");
    if (!FIELDS[k](v)) throw new LedgerError("field_invalid", k);
  }
  for (const k of ["event_id", "kind", "at", ...(REQUIRED[e.kind] ?? [])]) if (!Object.hasOwn(e, k)) throw new LedgerError("field_missing", k);
}

function parse(text) {
  const out = []; let prev = "0".repeat(64), end = 0;
  const lines = text.split("\n");
  for (let i = 0; i < lines.length - 1; i++) {
    let r; try { r = JSON.parse(lines[i]); } catch { throw new LedgerError("ledger_corrupt", `line ${i + 1}`); }
    if (r.seq !== i || r.prev !== prev || r.hash !== sha(prev + canonical(r.event) + r.seq)) throw new LedgerError("ledger_corrupt", `line ${i + 1}`);
    validateEvent(r.event);
    prev = r.hash; out.push(r.event); end += Buffer.byteLength(lines[i]) + 1;
  }
  /* Text after the last newline is an append cut short by a crash. */
  return { events: out, prev, end, torn: lines.at(-1) !== "" };
}

/* file omitted: in memory. io is injectable to test disk failure. */
export function openLedger({ file, io = fs, now = Date.now } = {}) {
  let fd = null, state = { events: [], prev: "0".repeat(64), end: 0, torn: false };
  if (file) {
    fd = io.openSync(file, "a+", 0o600);
    state = parse(io.readFileSync(file, "utf8"));
    if (state.torn) io.ftruncateSync(fd, state.end);
  }
  const events = state.events, byId = new Map(events.map((e) => [e.event_id, e]));
  let prev = state.prev, size = state.end, broken = false;
  return {
    recovered_torn_line: state.torn,
    events: () => events.slice(),
    append(input) {
      if (broken) throw new LedgerError("ledger_unavailable");
      const e = Object.freeze({ at: new Date(now()).toISOString(), ...input });
      validateEvent(e);
      const old = byId.get(e.event_id);
      if (old) {
        const strip = ({ at: _at, ...r }) => canonical(r);
        if (strip(old) !== strip(e)) throw new LedgerError("event_conflict", e.event_id);
        return { duplicate: true, event: old };
      }
      const seq = events.length, hash = sha(prev + canonical(e) + seq);
      if (fd !== null) {
        const line = JSON.stringify({ seq, prev, hash, event: e }) + "\n";
        try { io.writeSync(fd, line); io.fsyncSync(fd); size += Buffer.byteLength(line); }
        catch {
          /* Disk full or gone. Drop a half-written line and take no more events. */
          broken = true;
          try { io.ftruncateSync(fd, size); } catch { /* parse() drops it on the next open */ }
          throw new LedgerError("ledger_unavailable");
        }
      }
      events.push(e); byId.set(e.event_id, e); prev = hash;
      return { duplicate: false, event: e };
    },
    available: () => !broken,
    close() { if (fd !== null) { io.closeSync(fd); fd = null; broken = true; } },
  };
}
