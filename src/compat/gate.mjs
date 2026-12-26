// Decides whether a pinned upstream file may be imported or adapted. Reading it for analysis is never gated here.
import { decisionAllows } from "../contracts/index.mjs";
import { digest } from "../lib/canonical.mjs";

/** The exact object a human approves. Changing the file, its path or the licence result changes the digest. */
export const reviewSubject = (path, sha256, licence) => ({ schema: "dsi.compat-review-subject.v1", path, sha256, licence });

/**
 * @param lock compat lock
 * @param reviews { schema, reviews: [{ path, sha256, licence, decision }] }
 * @param driftedPaths paths known to differ at the revision in use. Without this list nobody compared the revisions, so nothing is allowed.
 */
export function importGate(lock, reviews, path, { at, driftedPaths = null }) {
  const a = Object.hasOwn(lock.artifacts, path) ? lock.artifacts[path] : undefined;
  const refuse = (reason) => ({ path, allowed: false, reason });
  if (!a) return refuse("not_in_lock");
  if (a.presence !== "present") return refuse(`artifact_${a.presence}`);
  if (driftedPaths?.includes(path)) return refuse("upstream_drift");
  const rows = reviews.reviews.filter((r) => r.path === path);
  if (!rows.length) return refuse("review_missing");
  const current = rows.filter((r) => r.sha256 === a.sha256);
  if (!current.length) return refuse("review_is_for_other_bytes");
  let reason = "review_missing";
  for (const r of current) {
    if (r.licence !== "cleared") { reason = "licence_not_cleared"; continue; }
    const v = decisionAllows(r.decision, { kind: "human-approval", subjectKind: "contract", subject: reviewSubject(path, a.sha256, r.licence), at });
    if (v.ok) return driftedPaths === null ? refuse("drift_not_checked") : { path, allowed: true, reason: "approved", review_digest: digest(r) };
    reason = v.reason;
  }
  return refuse(reason);
}
