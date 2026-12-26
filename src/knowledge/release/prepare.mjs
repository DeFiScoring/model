// Prepares a release for the people who decide: what each source permits, what each passage still needs, and what an
// admitted record lost since. It decides nothing, admits nothing and signs nothing.
import { canonical, compare, digest, fail, isUtc, utcMs, sameIdentity } from "../../intake/kit.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { decisionVersion } from "./admissions.mjs";
import { excluded } from "./exclusion.mjs";
import { admissionSubject, checkGrant, grantAllows, recordId, subjectOfRecord, USES } from "./record.mjs";

const codeOf = (fn) => { try { fn(); return null; } catch (e) { if (e instanceof DsiError) return e.code; throw e; } };
const tally = (xs) => { const n = {}; for (const x of xs) n[x] = (n[x] ?? 0) + 1; return n; };
const sourcesOf = (c) => [c.citation.source_id, c.parent_source_id].filter(Boolean);

/**
 * One line for each source with a state for every use. "unknown" means that nobody recorded a permission. That the file
 * could be read, or that it states a licence, changes nothing about it.
 */
export function rightsReport({ candidates, grants, purpose, audience, at }) {
  if (!isUtc(at)) fail("as_of_required");
  const sources = new Map(candidates.map((c) => [c.citation.source_id, c]));
  const lines = [...sources].sort((a, b) => compare(a[0], b[0])).map(([source_id, c]) => {
    const own = grants.filter((g) => sourcesOf(c).includes(g?.source_id)), valid = own.filter((g) => codeOf(() => checkGrant(g)) === null);
    const uses = Object.fromEntries(USES.map((use) => {
      const why = valid.map((g) => grantAllows(g, { use, purpose, audience, at: utcMs(at) }));
      return [use, !valid.length ? "unknown" : why.includes(null) ? "granted" : why.includes("grant_expired") ? "expired" : "refused"];
    }));
    return { source_id, readable: true, stated_licence: c.attribution?.licence ?? null, invalid_grants: own.length - valid.length, uses };
  });
  return { schema: "dsi.rights-report.v1", purpose, audience, at, lines, totals: Object.fromEntries(USES.map((u) => [u, tally(lines.map((l) => l.uses[u]))])) };
}

/**
 * One line for each current passage, and one for each admitted record whose passage is gone.
 * grants: dsi.grant.v1 objects. framings: { [record_id]: framing } written by a person. log: from openAdmissionLog(), or null.
 * decisions: decisions that already exist, to find the ones that were made for the old subject.
 */
export function prepareRelease({ candidates, grants, framings, exclusion, log = null, decisions = [], at }) {
  if (!isUtc(at)) fail("as_of_required");
  const admitted = new Map((log?.records() ?? []).map((r) => [r.record_id, r])), logged = log?.entries().map((e) => e.record) ?? [], texts = new Map(), now = new Set();
  for (const c of candidates) texts.set(c.passage_digest, [...(texts.get(c.passage_digest) ?? []), recordId(c)]);
  const lines = candidates.map((candidate) => {
    const record_id = recordId(candidate), blockers = [], same = texts.get(candidate.passage_digest).filter((x) => x !== record_id);
    now.add(record_id);
    const line = (status, o = {}) => ({ record_id, candidate_id: candidate.candidate_id, source_id: candidate.citation.source_id, status, blockers, warnings: [...(candidate.injection_suspect ? ["contains_instruction_like_text"] : []), ...(same.length ? ["same_text_elsewhere"] : []), ...(["rejected", "superseded"].includes(candidate.source_state) ? [`source_${candidate.source_state}`] : [])], ...o });
    // Nothing else is said about evaluation material.
    if (excluded(exclusion, candidate)) { blockers.push("evaluation_material"); return { record_id, candidate_id: candidate.candidate_id, status: "blocked", blockers }; }
    if (candidate.access_class === "withheld") blockers.push("access_class_withheld");
    const own = grants.filter((g) => sourcesOf(candidate).includes(g?.source_id)), problems = own.map((g) => codeOf(() => checkGrant(g)) ?? (utcMs(at) >= utcMs(g.issued_at) && utcMs(at) < utcMs(g.expires_at) ? g.rights.storage ? null : "storage_not_granted" : "grant_not_in_force")), usable = own.filter((_, i) => problems[i] === null);
    if (!usable.length) blockers.push(own.length ? problems[0] : "no_grant");
    // Which of two grants applies is a decision, so it is not made here.
    if (usable.length > 1) blockers.push("several_grants");
    if (usable.length === 1 && sameIdentity(usable[0].reviewer, candidate.exported_by)) blockers.push("exporter_reviewed_rights");
    const framing = Object.hasOwn(framings, record_id) ? framings[record_id] : null, input = { candidate, grant: usable[0], framing };
    if (framing === null) blockers.push("no_framing"); else if (usable.length) { const why = codeOf(() => admissionSubject(input)); if (why) blockers.push(why); }
    if (typeof framing?.review_expires_at === "string" && utcMs(framing.review_expires_at) <= utcMs(at)) blockers.push("review_expired");
    if (blockers.length) return line("blocked", admitted.has(record_id) ? { admitted_before: true } : {});
    const subject_digest = digest(admissionSubject(input)), old = admitted.get(record_id);
    // The source can return to a state that was admitted before. That decision was made for exactly this subject.
    const match = logged.findLast((r) => r.record_id === record_id && digest(subjectOfRecord(r)) === subject_digest);
    if (match) return line("admitted", { subject_digest, decision_digest: match.data.decision_digest });
    const v1 = decisions.some((d) => decisionVersion(d, input) === "v1");
    return line("needs_decision", { subject_digest, ...(old ? { reason: "changed_since_admission" } : v1 ? { reason: "decision_for_old_subject" } : {}) });
  });
  const withdraw = [...admitted.values()].filter((r) => !now.has(r.record_id)).map((r) => ({ record_id: r.record_id, source_id: JSON.parse(r.data.citation).source_id, reason: "passage_not_current" }));
  // Closed because of a grant, a label or an exclusion that changed after the admission.
  for (const l of lines) if (l.status === "blocked" && admitted.has(l.record_id)) withdraw.push({ record_id: l.record_id, source_id: JSON.parse(admitted.get(l.record_id).data.citation).source_id, reason: l.blockers[0] });
  const body = { schema: "dsi.release-worklist.v1", at, counts: tally(lines.map((l) => l.status)), blockers: tally(lines.flatMap((l) => l.blockers)), lines: lines.sort((a, b) => compare(a.record_id, b.record_id)), propose_withdrawal: withdraw.sort((a, b) => compare(a.record_id, b.record_id)) };
  return { ...body, digest: digest(canonical(body)) };
}
/** The records that a release can contain now: admitted, and still current and permitted. */
export const releasable = (worklist, log) => { const ok = new Map(worklist.lines.filter((l) => l.status === "admitted").map((l) => [l.record_id, l.decision_digest])); return [...new Map(log.entries().map((e) => e.record).filter((r) => ok.get(r.record_id) === r.data.decision_digest).map((r) => [r.record_id, r])).values()]; };
