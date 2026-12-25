// The last check before a release is signed: was each record admitted through the authenticated authority (#47)?
// A record states a decision digest, but that proves nothing. Only the ledger knows which decisions were used.
import { compare, digest, fail } from "../../intake/kit.mjs";
import { subjectOfRecord } from "./record.mjs";
import { buildRelease } from "./wire.mjs";

/**
 * outcome(request) is ledger.outcome(). contextOf(record) gives the context under which the admission ran, from the
 * private admission log: { purpose, actor, task_id, issue, repo, revision, authors }.
 */
export function unprovenAdmissions(records, { outcome, contextOf }) {
  if (typeof outcome !== "function" || typeof contextOf !== "function") fail("authority_missing");
  return records.flatMap((r) => {
    const d = digest(subjectOfRecord(r)), context = contextOf(r);
    if (!context) return [{ record_id: r.record_id, reason: "no_admission_context" }];
    const x = outcome({ operation: "knowledge_admit", audience: "knowledge", ...context, input_digest: d, patch_digest: null, subject: { kind: "evidence", digest: d } });
    return x?.status === "done" ? [] : [{ record_id: r.record_id, reason: `admission_${x?.status ?? "unknown"}` }];
  }).sort((a, b) => compare(a.record_id, b.record_id));
}
/** buildRelease() for records whose admissions the authority confirms. One record without proof stops the release. */
export function buildProvenRelease({ outcome, contextOf, ...release }) {
  const bad = unprovenAdmissions(release.records, { outcome, contextOf });
  if (bad.length) fail("admission_not_proven", `${bad.length} of ${release.records.length} records`);
  return buildRelease(release);
}
