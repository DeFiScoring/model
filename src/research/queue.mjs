// The private research queue. It stores gaps and decisions about them. It starts no work, fetches nothing and
// never changes knowledge: an answer has to go through intake and admission like any other source.
import { decisionAllows } from "../contracts/index.mjs";
import { digest } from "../lib/canonical.mjs";
import { decisionFrom, fail, isUtc, utcMs } from "../intake/kit.mjs";
import { openJournal } from "../memory/journal.mjs";
import { byPriority } from "./gaps.mjs";

/** What a reviewer signs to close a gap: this revision, answered by these released records. */
export const closureSubject = (gap, record_ids) => ({ schema: "dsi.gap-closure.v1", gap_id: gap.id, revision: gap.revision, record_ids: [...record_ids].sort() });

/** withdrawn: () => IDs of revoked sources and records. released: (record_id) => does the
 * release store serve it now, so is it in the passages of view()? A record that a notice revoked is still in the
 * active release, but it is not served. authenticate: checks who made a decision, see decisionFrom().
 * Without it no gap can be closed, except with simulated: true, which is for tests. */
export function openQueue({ dir, watermark, withdrawn, released = () => false, authenticate = null, simulated = false }) {
  if (typeof withdrawn !== "function") fail("revocation_state_missing");
  const log = openJournal({ dir, watermark });
  /**
   * Everything that was ever withdrawn. A later call that forgets the list does not bring material back. A record
   * comes back only when it is no longer listed and the active release serves it.
   */
  function withdrawnNow() {
    const now = withdrawn();
    if (!Array.isArray(now) || now.some((x) => typeof x !== "string")) fail("revocation_state_missing");
    return new Set([...remembered().filter((x) => released(x) !== true), ...now]);
  }
  const remembered = () => log.entries().filter((e) => e.type === "withdrawn").flatMap((e) => e.ids);
  /** The same, and writes down what is new. A reader does not wait for another writer: the next call writes it down. */
  function remember(at, { reading = false } = {}) {
    if (!isUtc(at)) fail("as_of_required");
    const gone = withdrawnNow(), had = new Set(remembered()), fresh = [...gone].filter((x) => !had.has(x)).sort();
    if (fresh.length) try { log.append({ type: "withdrawn", ids: fresh, at }); } catch (e) { if (!reading || e.code !== "store_locked") throw e; }
    return gone;
  }
  function load(gone) {
    const items = new Map();
    for (const e of log.entries()) {
      if (e.type === "withdrawn") continue;
      if (e.type === "gap") items.set(e.gap.id, { gap: e.gap, status: "open", first_seen: items.get(e.gap.id)?.first_seen ?? e.at, covered_by: null, reopened: items.get(e.gap.id)?.status === "closed" });
      else Object.assign(items.get(e.gap_id), e.type === "cover" ? { status: "covered", covered_by: e.work_id } : { status: "closed", record_ids: e.record_ids, closed_at: e.at, authenticated: e.authenticated === true });
    }
    // An answer that was withdrawn is no answer any more.
    for (const i of items.values()) if (i.status === "closed" && i.record_ids.some((r) => gone.has(r))) Object.assign(i, { status: "open", covered_by: null, reopened: true });
    return items;
  }
  /** What a reader of an open gap would see change. Its age is left out, because that changes by itself. */
  const shown = (g) => digest([g.revision, g.evidence, g.invalidation_scope, g.flags]);
  function unchanged(old, gap) {
    if (old.gap.revision !== gap.revision) return false;
    // After a closure the affected claims get fewer. Only a claim that was not known before opens the gap again.
    return old.status === "closed" ? gap.invalidation_scope.every((c) => old.gap.invalidation_scope.includes(c)) : shown(old.gap) === shown(gap);
  }
  const uses = (gap, gone) => [...gap.evidence.source_ids, ...gap.evidence.record_ids].some((x) => gone.has(x));

  return {
    /**
     * Adds what is new. A gap that is already known with the same evidence is left alone, whatever its status.
     * New evidence updates an open gap and opens a closed one again.
     * With dry_run, nothing is written, and the counts say what would be.
     * open_work: [{ id, gap_ids }] is work that already exists elsewhere. It covers the gap instead of repeating it.
     */
    submit(gaps, { at, open_work = [], dry_run = false }) {
      if (!isUtc(at)) fail("as_of_required");
      const gone = dry_run ? withdrawnNow() : remember(at), items = load(gone), put = (e) => { if (!dry_run) log.append(e); }, n = { added: 0, updated: 0, unchanged: 0, covered: 0, excluded: 0 };
      for (const gap of gaps) {
        if (uses(gap, gone)) { n.excluded++; continue; }
        const old = items.get(gap.id), same = old !== undefined && unchanged(old, gap);
        // The same problem keeps its expiry date, so that repeated runs cannot postpone it for ever.
        if (same) n.unchanged++; else { put({ type: "gap", gap: old && old.status !== "closed" && old.gap.revision === gap.revision ? { ...gap, proposed_expiry: old.gap.proposed_expiry } : gap, at }); n[old ? "updated" : "added"]++; }
        const work = open_work.find((w) => w.gap_ids.includes(gap.id));
        if (work && !(same && old.status !== "open")) { put({ type: "cover", gap_id: gap.id, work_id: work.id, at }); n.covered++; }
      }
      return n;
    },
    withdrawn: () => [...withdrawnNow()].sort(),
    /** Open gaps, most urgent first. A gap that rests on withdrawn material is left out from the moment of the withdrawal. */
    list({ at, status = "open" }) {
      const gone = remember(at, { reading: true });
      return [...load(gone).values()].filter((i) => i.status === status && !uses(i.gap, gone)).map((i) => ({ ...i, overdue: utcMs(i.gap.proposed_expiry) <= utcMs(at) })).sort((a, b) => byPriority(a.gap, b.gap));
    },
    /** Closing needs released evidence and a human reviewer. The gap's own finding cannot close it. */
    close({ gap_id, record_ids, decision, at }) {
      const gone = remember(at), item = load(gone).get(gap_id);
      if (!item || item.status === "closed") fail("gap_not_open");
      if (!Array.isArray(record_ids) || !record_ids.length || record_ids.some((r) => gone.has(r) || released(r) !== true)) fail("closure_without_released_evidence");
      if (record_ids.every((r) => item.gap.evidence.record_ids.includes(r))) fail("closure_repeats_the_problem");
      if (authenticate === null && simulated !== true) fail("authentication_required");
      const subject = closureSubject(item.gap, record_ids);
      decision = decisionFrom(authenticate, decision, { purpose: "gap_close", subject, at });
      const v = decisionAllows(decision, { kind: "review", subjectKind: "evidence", subject, at });
      if (!v.ok) fail("closure_not_reviewed", v.reason);
      if (decision.decided_by.kind !== "human") fail("closure_not_reviewed", "a person has to decide");
      log.append({ type: "close", gap_id, record_ids, decision_digest: digest(decision), authenticated: authenticate !== null, at });
    },
  };
}
