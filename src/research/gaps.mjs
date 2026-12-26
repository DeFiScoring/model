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
  source_conflict: { role: "independent-code-reviewer", risk: 3, verifiability: 2, days: 14, test: "A reviewer who wrote none of the sources checks each value at its origin.", closes: "A released record names the correct value, its origin and why the other one differs.", refutes: "Two sources still differ without an explanation." },
  dossier_conflict: { role: "protocol-specialist", risk: 3, verifiability: 3, days: 14, test: "Check the disputed fact at one stated block.", closes: "One claim is replaced by a claim that cites evidence at that block.", refutes: "The dossier still has two current claims for the fact." },
  review_expired: { role: "protocol-specialist", risk: 2, verifiability: 3, days: 30, test: "Repeat the check that supported the claim.", closes: "A new claim replaces the expired one with a later review date.", refutes: "The claim is still past its review date." },
  evidence_withdrawn: { role: "data-integrity-analyst", risk: 3, verifiability: 2, days: 14, test: "Look for evidence from another upstream group.", closes: "Every affected claim has live evidence or is withdrawn.", refutes: "An affected claim has no live evidence." },
  rights_changed: { role: "human-owner", risk: 3, verifiability: 3, days: 14, test: "Read the new terms and list every record that uses the source.", closes: "A signed grant covers the use, or the records are revoked.", refutes: "A released record still uses the source without a grant." },
  provenance_changed: { role: "data-integrity-analyst", risk: 2, verifiability: 2, days: 30, test: "Check the origin and the publication date at the first-party location.", closes: "A released record states the right origin and date.", refutes: "The origin or date differs from the first-party statement." },
  rights_expired: { role: "human-owner", risk: 2, verifiability: 3, days: 14, test: "Read the current licence terms for the intended use.", closes: "A signed grant covers the use, or the source is removed.", refutes: "The source is in use without a current grant." },
  documentation_outdated: { role: "protocol-specialist", risk: 2, verifiability: 3, days: 30, test: "Read the current first-party documentation and compare it with the change.", closes: "A released record cites documentation from after the change.", refutes: "The newest cited documentation is older than the change." },
  audit_superseded: { role: "protocol-specialist", risk: 3, verifiability: 3, days: 14, test: "Look for an audit that names the implementation in use now.", closes: "A released record cites an audit of the current implementation, or states that none exists.", refutes: "Every cited audit covers earlier code or was superseded." },
  claims_contradict: { role: "independent-code-reviewer", risk: 3, verifiability: 2, days: 14, test: "A reviewer who wrote neither source checks both statements at their origin.", closes: "A released record explains the difference, or says that both statements are right.", refutes: "Both statements are still current without an explanation." },
  content_unlicensed: { role: "human-owner", risk: 3, verifiability: 3, days: 14, test: "Read the terms of the source for this exact use.", closes: "A signed grant covers the use, or the record is revoked.", refutes: "The record is in use without a grant that covers it." },
  dependency_unresolved: { role: "protocol-specialist", risk: 2, verifiability: 2, days: 30, test: "Look for first-party or on-chain evidence of the missing dependency.", closes: "A released record names the dependency, or states that there is none.", refutes: "The dependency is still missing or rests on withdrawn evidence." },
  network_uncovered: { role: "defi-researcher", risk: 1, verifiability: 2, days: 90, test: "Collect the missing evidence for this network from a source with clear terms.", closes: "The coverage matrix has a finding with a source for this entry.", refutes: "The entry has no finding, no source or a low confidence." },
  deployment_stale: { role: "protocol-specialist", risk: 2, verifiability: 3, days: 14, test: "Read the deployment again at one stated block.", closes: "A new observation confirms or replaces the old one.", refutes: "The newest observation is still older than the limit." },
  number_unverified: { role: "data-integrity-analyst", risk: 2, verifiability: 2, days: 30, test: "Calculate the number again from its inputs, or find it at an independent origin.", closes: "A second independent origin or a repeated calculation confirms the number.", refutes: "The number rests on one unverified origin." },
  implementation_outdated: { role: "lead-orchestrator", risk: 3, verifiability: 3, days: 14, test: "Compare the code with the current version of the research that it cites.", closes: "The code cites the current record, or the citation is removed.", refutes: "The code and the released research still differ in version." },
});

/** Types that reliability.mjs reports. */
export const RELIABILITY_TYPES = Object.freeze(["documentation_outdated", "audit_superseded", "claims_contradict", "content_unlicensed", "dependency_unresolved", "network_uncovered", "deployment_stale", "number_unverified", "implementation_outdated"]);
const uncertainty = { documentation_outdated: 1, audit_superseded: 2, claims_contradict: 3, content_unlicensed: 2, dependency_unresolved: 2, network_uncovered: 2, deployment_stale: 2, number_unverified: 2, implementation_outdated: 1, open_question: 3, source_conflict: 3, dossier_conflict: 3, evidence_withdrawn: 3, identity_changed: 2, source_missing: 2, source_changed: 2, review_expired: 1, source_added: 1, rights_expired: 1, rights_changed: 2, provenance_changed: 2 };
const band = (n) => (n === 0 ? 0 : n < 3 ? 1 : n < 10 ? 2 : 3);

/** The key names the problem. The revision names its current evidence. Text from sources is part of neither. */
function gap(type, subject, evidence, { at, affected = [], protocol_id = null, question = null, source_ids = [], record_ids = [], withdrawn_ids = [], age_days = 0, flags = [] }) {
  const uniq = (xs) => [...new Set(xs.filter(Boolean))].sort(compare), t = GAP_TYPES[type], claims = [...new Set(affected)].sort(compare);
  const factors = { affected: band(claims.length), uncertainty: uncertainty[type], freshness: age_days > 180 ? 3 : age_days > 90 ? 2 : age_days > 30 ? 1 : 0, risk: t.risk, verifiability: t.verifiability };
  return {
    schema: "dsi.research-gap.v1", id: shortId("gap", { type, subject }), revision: digest({ type, subject, evidence }), type, subject, protocol_id, question, accountable_role: t.role, evidence: { source_ids: uniq(source_ids), record_ids: uniq(record_ids), digests: evidence, ...(withdrawn_ids.length ? { withdrawn_ids: uniq(withdrawn_ids) } : {}) }, flags: uniq(flags),
    suggested_test: t.test, closure: { closes_when: t.closes, stays_open_when: t.refutes }, invalidation_scope: claims, proposed_expiry: new Date(utcMs(at) + t.days * DAY).toISOString(),
    // Risk and affected claims count double. The number orders the queue and has no other meaning.
    factors, priority: 2 * factors.risk + 2 * factors.affected + factors.uncertainty + factors.freshness + factors.verifiability,
  };
}
export const byPriority = (a, b) => b.priority - a.priority || compare(a.id, b.id);

/**
 * diff and snapshot come from snapshot.mjs. views: dossier views from src/domain/protocols/asof.mjs.
 * findings: from reliabilityFindings() in reliability.mjs.
 * invalidations: events from registry.invalidate(). answered: question IDs that a released record already answers.
 */
export function findGaps({ diff = null, snapshot = null, views = [], invalidations = [], findings = [], answered = [], withdrawn = [], at }) {
  if (!isUtc(at)) fail("as_of_required");
  if (answered.some((q) => !isQuestion(q))) fail("unknown_question");
  const out = new Map(), gone = new Set(withdrawn), sources = new Map((snapshot?.sources ?? []).filter((s) => !gone.has(s.id) && !gone.has(s.record_id)).map((s) => [s.id, s]));
  // Two events can concern one problem. They become one gap with the evidence of both.
  const add = (type, subject, evidence, o) => {
    const key = `${type} ${subject}`, old = out.get(key), join = (k) => [...(old.o[k] ?? []), ...(o[k] ?? [])];
    out.set(key, old ? { type, subject, evidence: [...new Set([...old.evidence, ...evidence])].sort(compare), o: { ...old.o, ...Object.fromEntries(["affected", "source_ids", "record_ids", "withdrawn_ids", "flags"].map((k) => [k, join(k)])), age_days: Math.max(old.o.age_days ?? 0, o.age_days ?? 0) } } : { type, subject, evidence, o });
  };
  const recordsOf = (ids) => ids.map((id) => sources.get(id)?.record_id);
  /** Claims in the dossiers that cite one of these sources. Records link the two worlds, and equal IDs do too. */
  const citing = (ids) => { const want = new Set([...ids, ...recordsOf(ids)].filter(Boolean)); return views.flatMap((v) => v.claims.filter((c) => c.sources.some((s) => want.has(s.id) || want.has(s.record_id))).map((c) => c.id)); };
  const age = (ids) => Math.max(0, ...ids.map((id) => sources.get(id)).filter(Boolean).map((s) => (utcMs(at) - utcMs(s.last_verified_at ?? s.published_at ?? s.retrieved_at)) / DAY));
  const flagsOf = (ids) => (ids.some((id) => { const s = sources.get(id); return s && injectionSuspect([s.title, s.version, ...s.facts.map((f) => String(f.value))].join("\n")); }) ? ["contains_instruction_like_text"] : []);
  const about = (source_ids, o = {}) => ({ at, source_ids, record_ids: recordsOf(source_ids), affected: citing(source_ids), age_days: age(source_ids), flags: flagsOf(source_ids), ...o });

  for (const q of QUESTIONS) if (!answered.includes(q.id)) add("open_question", q.id, [digest(q)], { at, question: q.id });
  for (const c of diff?.changes ?? []) {
    const type = { changed: "source_changed", added: "source_added", missing: "source_missing", renamed: "identity_changed", possible_rename: "identity_changed", rights_changed: "rights_changed", provenance_changed: "provenance_changed" }[c.kind], ids = [...c.source_ids, ...(c.from?.source_id ? [c.from.source_id] : [])];
    // The first-party source names the gap, so that a mirror which joins later does not open a second one.
    // Claims that cite another copy from the same upstream are affected too.
    const main = [...c.source_ids].sort(compare), first = main.find((id) => sources.get(id)?.first_party) ?? main[0], group = [...sources.values()].filter((s) => s.upstream_group === c.upstream_group).map((s) => s.id);
    add(type, `${c.upstream_group} ${first}`, [c.to.digest, digest(c.from ?? null)], about([...new Set(ids)], { protocol_id: c.protocol_id, affected: citing([...ids, ...group]) }));
  }
  for (const c of diff?.conflicts ?? []) add("source_conflict", `${c.subject} ${c.name}`, [c.values_digest], about(c.source_ids, { protocol_id: c.protocol_id, flags: [...flagsOf(c.source_ids), ...(c.independent_groups.length < 2 ? ["copies_of_one_origin"] : [])] }));
  for (const s of sources.values()) if (rightsAt(s, at) === "expired") add("rights_expired", s.id, [s.digest, s.rights.expires_at], about([s.id], { protocol_id: s.protocol_id }));
  for (const v of views) {
    const scope = (slot) => `${v.dossier_id} ${slot}`;
    // A claim is lost when no source is left under it. While one is left, the gap stays and names only that one.
    const left = (sids, rids) => sids.map((s, i) => [s, rids.length === sids.length ? rids[i] : null]).filter((pair) => !pair.some((x) => gone.has(x)));
    const under = (sids, rids) => ({ source_ids: left(sids, rids).map(([s]) => s), record_ids: rids.length === sids.length ? left(sids, rids).map(([, r]) => r) : rids.filter((x) => !gone.has(x)) }), dossier = (o) => ({ at, protocol_id: v.protocol_id, ...o });
    const isLost = (sids, rids) => sids.length > 0 && !left(sids, rids).length;
    for (const c of v.conflicts) {
      const cs = v.claims.filter((x) => c.claim_ids.includes(x.id));
      if (!cs.some((x) => isLost(x.root_source_ids, x.root_record_ids))) add("dossier_conflict", scope(c.slot), [digest(c.claim_ids)], dossier({ affected: c.claim_ids, ...under(cs.flatMap((x) => x.root_source_ids), cs.flatMap((x) => x.root_record_ids)) }));
    }
    for (const e of v.excluded) if (e.reason === "review_expired" && !isLost(e.source_ids, e.record_ids)) add("review_expired", scope(e.claim_id), [digest(e.claim_id)], dossier({ affected: [e.claim_id], ...under(e.source_ids, e.record_ids) }));
  }
  for (const e of invalidations) for (const d of e.affected_dossier_ids) add("evidence_withdrawn", `${d} ${e.claim_id}`, [digest([e.cause, e.effective_at])], { at, affected: [e.claim_id], withdrawn_ids: e.source_ids ?? [] });
  // A subject is made of IDs. Anything that looks like a sentence is refused, so no source text gets in this way.
  for (const f of findings) {
    if (!RELIABILITY_TYPES.includes(f.type) || typeof f.subject !== "string" || !/^[\w.:/@-]+(?: [\w.:/@-]+)?$/.test(f.subject) || !f.evidence.every((e) => /^[0-9a-f]{64}$/.test(e)) || !f.affected.every((a) => typeof a === "string" && a.length <= 300 && !/[\r\n]/.test(a))) fail("finding_malformed");
    const left = (ids) => ids.filter((x) => !gone.has(x));
    // Everything that this finding rests on was withdrawn. The withdrawal has its own gap.
    if (f.source_ids.length + f.record_ids.length && !left([...f.source_ids, ...f.record_ids]).length) continue;
    add(f.type, f.subject, f.evidence, { at, source_ids: left(f.source_ids), record_ids: left(f.record_ids), withdrawn_ids: f.withdrawn_ids ?? [], affected: f.affected, age_days: f.age_days });
  }
  return [...out.values()].map((x) => gap(x.type, x.subject, x.evidence, x.o)).sort(byPriority);
}
