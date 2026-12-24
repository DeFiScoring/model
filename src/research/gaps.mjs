// Turns questions, source changes and dossier problems into research gaps.
// A gap contains IDs, digests and fixed wording. Text from a source is never copied into it, so an instruction
// hidden in a source cannot reach the person or model that works on the gap.
import { compare, digest } from "../lib/canonical.mjs";
import { fail, injectionSuspect, isUtc, shortId, utcMs } from "../intake/kit.mjs";
import { isQuestion, QUESTIONS } from "./questions.mjs";
import { rightsAt } from "./snapshot.mjs";

const DAY = 86_400_000;
/** role: who is accountable. risk and verifiability: 0 to 3, a judgment that a person can change here. days: when the gap itself has to be looked at again. */
export const GAP_TYPES = Object.freeze({
  open_question: { role: "lead-orchestrator", risk: 1, verifiability: 1, days: 90, test: "Write down one measurable statement that would answer the question, and one that would refute it.", closes: "A released record answers the question with a citation.", refutes: "No released record cites evidence for an answer." },
  source_changed: { role: "defi-researcher", risk: 2, verifiability: 3, days: 30, test: "Compare both versions and check every affected claim against the new one.", closes: "Each affected claim is confirmed or replaced by a released record that cites the new digest.", refutes: "One affected claim still cites only the old digest." },
  source_added: { role: "defi-researcher", risk: 1, verifiability: 3, days: 60, test: "Take the source through intake and check its rights and its upstream group.", closes: "The source is admitted or rejected with a reason.", refutes: "The source has no admission decision." },
  source_missing: { role: "documentation-evidence-editor", risk: 2, verifiability: 2, days: 30, test: "Look for the source at its first-party location in an approved export.", closes: "The source is found again with its digest, or its claims have other evidence.", refutes: "A claim rests only on the missing source." },
  identity_changed: { role: "protocol-specialist", risk: 2, verifiability: 2, days: 30, test: "Compare contract identity and first-party statements, and not names.", closes: "A released record states that both identities are one, or that they are two.", refutes: "The only evidence for one identity is a similar name." },
  source_conflict: { role: "independent-code-reviewer", risk: 3, verifiability: 2, days: 14, test: "A reviewer who wrote none of the sources checks each value at its origin.", closes: "A released record names the correct value, its origin and why the other one differs.", refutes: "Two independent origins still differ without an explanation." },
  dossier_conflict: { role: "protocol-specialist", risk: 3, verifiability: 3, days: 14, test: "Check the disputed fact at one stated block.", closes: "One claim is replaced by a claim that cites evidence at that block.", refutes: "The dossier still has two current claims for the fact." },
  review_expired: { role: "protocol-specialist", risk: 2, verifiability: 3, days: 30, test: "Repeat the check that supported the claim.", closes: "A new claim replaces the expired one with a later review date.", refutes: "The claim is still past its review date." },
  evidence_withdrawn: { role: "data-integrity-analyst", risk: 3, verifiability: 2, days: 14, test: "Look for evidence from another upstream group.", closes: "Every affected claim has live evidence or is withdrawn.", refutes: "An affected claim has no live evidence." },
  rights_expired: { role: "human-owner", risk: 2, verifiability: 3, days: 14, test: "Read the current licence terms for the intended use.", closes: "A signed grant covers the use, or the source is removed.", refutes: "The source is in use without a current grant." },
});

const uncertainty = { open_question: 3, source_conflict: 3, dossier_conflict: 3, evidence_withdrawn: 3, identity_changed: 2, source_missing: 2, source_changed: 2, review_expired: 1, source_added: 1, rights_expired: 1 };
const band = (n) => (n === 0 ? 0 : n < 3 ? 1 : n < 10 ? 2 : 3);

/** The key names the problem. The revision names its current evidence. Text from sources is part of neither. */
function gap(type, subject, evidence, { at, affected = [], protocol_id = null, question = null, source_ids = [], record_ids = [], age_days = 0, flags = [] }) {
  const t = GAP_TYPES[type], claims = [...new Set(affected)].sort(compare);
  const factors = { affected: band(claims.length), uncertainty: uncertainty[type], freshness: age_days > 180 ? 3 : age_days > 90 ? 2 : age_days > 30 ? 1 : 0, risk: t.risk, verifiability: t.verifiability };
  return {
    schema: "dsi.research-gap.v1", id: shortId("gap", { type, subject }), revision: digest({ type, subject, evidence }), type, subject, protocol_id, question, accountable_role: t.role, evidence: { source_ids: [...source_ids].sort(compare), record_ids: record_ids.filter(Boolean).sort(compare), digests: evidence }, flags,
    suggested_test: t.test, closure: { closes_when: t.closes, stays_open_when: t.refutes }, invalidation_scope: claims, proposed_expiry: new Date(utcMs(at) + t.days * DAY).toISOString(),
    // Risk and affected claims count double. The number orders the queue and has no other meaning.
    factors, priority: 2 * factors.risk + 2 * factors.affected + factors.uncertainty + factors.freshness + factors.verifiability,
  };
}
export const byPriority = (a, b) => b.priority - a.priority || compare(a.id, b.id);

/**
 * diff and snapshot come from snapshot.mjs. views: dossier views from src/domain/protocols/asof.mjs.
 * invalidations: events from registry.invalidate(). answered: question IDs that a released record already answers.
 */
export function findGaps({ diff = null, snapshot = null, views = [], invalidations = [], answered = [], withdrawn = [], at }) {
  if (!isUtc(at)) fail("as_of_required");
  if (answered.some((q) => !isQuestion(q))) fail("unknown_question");
  const out = new Map(), gone = new Set(withdrawn), sources = new Map((snapshot?.sources ?? []).filter((s) => !gone.has(s.id) && !gone.has(s.record_id)).map((s) => [s.id, s]));
  const add = (g) => { const old = out.get(g.id); if (old && old.revision !== g.revision) fail("gap_collision"); out.set(g.id, g); };
  const recordsOf = (ids) => ids.map((id) => sources.get(id)?.record_id);
  /** Claims in the dossiers that cite one of these sources. Records link the two worlds, and equal IDs do too. */
  const citing = (ids) => { const want = new Set([...ids, ...recordsOf(ids)].filter(Boolean)); return views.flatMap((v) => v.claims.filter((c) => c.sources.some((s) => want.has(s.id) || want.has(s.record_id))).map((c) => c.id)); };
  const age = (ids) => Math.max(0, ...ids.map((id) => sources.get(id)).filter(Boolean).map((s) => (utcMs(at) - utcMs(s.last_verified_at ?? s.published_at ?? s.retrieved_at)) / DAY));
  const flagsOf = (ids) => (ids.some((id) => { const s = sources.get(id); return s && injectionSuspect([s.title, s.version, ...s.facts.map((f) => String(f.value))].join("\n")); }) ? ["contains_instruction_like_text"] : []);
  const about = (source_ids, o = {}) => ({ at, source_ids, record_ids: recordsOf(source_ids), affected: citing(source_ids), age_days: age(source_ids), flags: flagsOf(source_ids), ...o });

  for (const q of QUESTIONS) if (!answered.includes(q.id)) add(gap("open_question", q.id, [], { at, question: q.id }));
  for (const c of diff?.changes ?? []) {
    const type = { changed: "source_changed", added: "source_added", missing: "source_missing", renamed: "identity_changed", possible_rename: "identity_changed" }[c.kind], ids = [...c.source_ids, ...(c.from?.source_id ? [c.from.source_id] : [])];
    // The first-party source names the gap, so that a mirror which joins later does not open a second one.
    // Claims that cite another copy from the same upstream are affected too.
    const main = [...c.source_ids].sort(compare), first = main.find((id) => sources.get(id)?.first_party) ?? main[0], group = [...sources.values()].filter((s) => s.upstream_group === c.upstream_group).map((s) => s.id);
    add(gap(type, `${c.upstream_group} ${first}`, [c.to.digest, digest(c.from ?? null)], about([...new Set(ids)], { protocol_id: c.protocol_id, affected: citing([...ids, ...group]) })));
  }
  for (const c of diff?.conflicts ?? []) add(gap("source_conflict", `${c.subject} ${c.name}`, [c.values_digest], about(c.source_ids, { protocol_id: c.protocol_id })));
  for (const s of sources.values()) if (rightsAt(s, at) === "expired") add(gap("rights_expired", s.id, [s.digest, s.rights.expires_at], about([s.id], { protocol_id: s.protocol_id })));
  for (const v of views) {
    const scope = (slot) => `${v.dossier_id} ${slot}`;
    for (const c of v.conflicts) add(gap("dossier_conflict", scope(c.slot), [digest(c.claim_ids)], { at, protocol_id: v.protocol_id, affected: c.claim_ids }));
    for (const e of v.excluded) if (e.reason === "review_expired") add(gap("review_expired", scope(e.claim_id), [digest(e.claim_id)], { at, protocol_id: v.protocol_id, affected: [e.claim_id] }));
  }
  for (const e of invalidations) for (const d of e.affected_dossier_ids) add(gap("evidence_withdrawn", `${d} ${e.claim_id}`, [digest([e.cause, e.effective_at])], { at, affected: [e.claim_id] }));
  return [...out.values()].sort(byPriority);
}
