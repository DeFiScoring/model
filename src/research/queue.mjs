// The private research queue. It stores gaps and decisions about them. It starts no work, fetches nothing and
// never changes knowledge: an answer has to go through intake and admission like any other source.
import { decisionAllows } from "../contracts/index.mjs";
import { digest } from "../lib/canonical.mjs";
import { fail, isUtc, utcMs } from "../intake/kit.mjs";
import { openJournal } from "../memory/journal.mjs";
import { byPriority } from "./gaps.mjs";

/** What a reviewer signs to close a gap: this revision, answered by these released records. */
export const closureSubject = (gap, record_ids) => ({ schema: "dsi.gap-closure.v1", gap_id: gap.id, revision: gap.revision, record_ids: [...record_ids].sort() });

/** withdrawn: () => IDs of revoked sources and records. released: (record_id) => is it in the active release? */
export function openQueue({ dir, watermark, withdrawn, released = () => false }) {
  if (typeof withdrawn !== "function") fail("revocation_state_missing");
  const log = openJournal({ dir, watermark });
  function load() {
    const items = new Map();
    for (const e of log.entries()) {
      if (e.type === "gap") items.set(e.gap.id, { gap: e.gap, status: "open", first_seen: items.get(e.gap.id)?.first_seen ?? e.at, covered_by: null, reopened: items.get(e.gap.id)?.status === "closed" });
      else Object.assign(items.get(e.gap_id), e.type === "cover" ? { status: "covered", covered_by: e.work_id } : { status: "closed", record_ids: e.record_ids, closed_at: e.at });
    }
    return items;
  }
  const uses = (gap, gone) => [...gap.evidence.source_ids, ...gap.evidence.record_ids].some((x) => gone.has(x));

  return {
    /**
     * Adds what is new. A gap that is already known with the same evidence is left alone, whatever its status.
     * New evidence updates an open gap and opens a closed one again.
     * open_work: [{ id, gap_ids }] is work that already exists elsewhere. It covers the gap instead of repeating it.
     */
    submit(gaps, { at, open_work = [] }) {
      if (!isUtc(at)) fail("as_of_required");
      const items = load(), gone = new Set(withdrawn()), n = { added: 0, updated: 0, unchanged: 0, covered: 0, excluded: 0 };
      for (const gap of gaps) {
        if (uses(gap, gone)) { n.excluded++; continue; }
        const known = items.get(gap.id);
        // The stored copy can name a withdrawn mirror while the gap itself still stands. It then gets a fresh copy.
        const old = known && known.status !== "closed" && uses(known.gap, gone) ? { ...known, gap: { ...known.gap, revision: null } } : known;
        if (old && old.gap.revision === gap.revision) n.unchanged++; else { log.append({ type: "gap", gap, at }); n[old ? "updated" : "added"]++; }
        const work = open_work.find((w) => w.gap_ids.includes(gap.id));
        if (work && !(old && old.gap.revision === gap.revision && old.status !== "open")) { log.append({ type: "cover", gap_id: gap.id, work_id: work.id, at }); n.covered++; }
      }
      return n;
    },
    /** Open gaps, most urgent first. A gap that rests on withdrawn material is left out from the moment of the withdrawal. */
    list({ at, status = "open" }) {
      const gone = new Set(withdrawn());
      return [...load().values()].filter((i) => i.status === status && !uses(i.gap, gone)).map((i) => ({ ...i, overdue: utcMs(i.gap.proposed_expiry) <= utcMs(at) })).sort((a, b) => byPriority(a.gap, b.gap));
    },
    /** Closing needs released evidence and a human reviewer. The gap's own finding cannot close it. */
    close({ gap_id, record_ids, decision, at }) {
      const item = load().get(gap_id), gone = new Set(withdrawn());
      if (!item || item.status === "closed") fail("gap_not_open");
      if (!Array.isArray(record_ids) || !record_ids.length || record_ids.some((r) => gone.has(r) || released(r) !== true)) fail("closure_without_released_evidence");
      if (record_ids.every((r) => item.gap.evidence.record_ids.includes(r))) fail("closure_repeats_the_problem");
      const v = decisionAllows(decision, { kind: "review", subjectKind: "evidence", subject: closureSubject(item.gap, record_ids), at });
      if (!v.ok) fail("closure_not_reviewed", v.reason);
      if (decision.decided_by.kind !== "human") fail("closure_not_reviewed", "a person has to decide");
      log.append({ type: "close", gap_id, record_ids, decision_digest: digest(decision), at });
    },
  };
}
