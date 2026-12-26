// The last check before a release is signed: was each record admitted through the authenticated authority (#47)?
// A record states a decision digest, but that proves nothing. Only the ledger knows which decisions were used, and which
// of them still stand.
import { compare, digest, fail } from "../../intake/kit.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { subjectOfRecord } from "./record.mjs";
import { assembleRelease } from "./wire.mjs";

/**
 * standing(request) is ledger.standing(): null while the decision is recorded and nobody has withdrawn it, its reviewer or
 * the key, else the reason. ledger.outcome() is not enough, because it stays "done" after a withdrawal.
 * admissionOf(record) reads the private admission log. It returns
 * { context, decision_digest, decision_id }, or null. context is what the admission ran under: { purpose, actor, task_id,
 * issue, repo, revision, authors }.
 */
export function unprovenAdmissions(records, { standing, admissionOf }) {
  if (typeof standing !== "function" || typeof admissionOf !== "function") fail("authority_missing");
  return records.flatMap((r) => {
    let d;
    try { d = digest(subjectOfRecord(r)); } catch (e) { if (e instanceof DsiError) return [{ record_id: String(r?.record_id), reason: "record_malformed" }]; throw e; }
    const log = admissionOf(r), context = log?.context;
    if (context && (log.decision_digest !== r.data.decision_digest || log.decision_id !== r.provenance.decision_id)) return [{ record_id: r.record_id, reason: "other_decision" }];
    if (!context) return [{ record_id: r.record_id, reason: "no_admission_context" }];
    const why = standing({ operation: "knowledge_admit", audience: "knowledge", ...context, input_digest: d, patch_digest: null, subject: { kind: "evidence", digest: d } });
    // Only null is a yes. No answer is a no.
    return why === null ? [] : [{ record_id: r.record_id, reason: `admission_${typeof why === "string" ? why : "unknown"}` }];
  }).sort((a, b) => compare(a.record_id, b.record_id));
}
/** A release of records whose admissions the authority confirms. One record without proof stops the release. */
export function buildProvenRelease({ standing, admissionOf, ...release }) {
  const bad = unprovenAdmissions(release.records, { standing, admissionOf });
  if (bad.length) fail("admission_not_proven", `${bad.length} of ${release.records.length} records`);
  return assembleRelease(release);
}
