// Evaluation material must never be stored as knowledge or served. #4 owns the list. This is the port to it.
import { digest } from "../../lib/canonical.mjs";

const PATHS = [/(^|\/)(heldout|held-out|holdout|eval-answers|blind)\//i, /(^|\/)answer-key[^/]*$/i, /^tools\/intel\/(bench|replay\/data)\//];

/** True when the record must not be used. Without a port, or when the port fails, everything is excluded. */
export function excluded(port, record) {
  if (record?.eval_holdout === true || record?.split === "heldout") return true;
  const p = record?.citation?.path ?? record?.member;
  if (typeof p === "string" && PATHS.some((re) => re.test(p))) return true;
  if (typeof port?.isExcluded !== "function") return true;
  try { return port.isExcluded(record) !== false; } catch { return true; }
}

/** A port from opaque IDs, digests and family names. It never needs the evaluation content. */
export function exclusionList({ version, ids = [], digests = [], families = [] }) {
  const body = { version, ids: [...new Set(ids)].sort(), digests: [...new Set(digests)].sort(), families: [...new Set(families)].sort() };
  const I = new Set(ids), D = new Set(digests), F = new Set(families);
  return Object.freeze({
    version, digest: digest(body),
    isExcluded: (r) => [r?.id, r?.record_id, r?.candidate_id, r?.citation?.source_id, ...(r?.original_ids ?? [])].some((x) => I.has(x))
      || [r?.digest, r?.passage_digest, r?.citation?.object_digest, r?.citation?.text_digest, r?.citation?.span_sha256].some((x) => D.has(x))
      || F.has(r?.family),
  });
}
