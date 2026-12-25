// The planner's only way to engineering memory (#27). It reads verified entries, never attempts, and applies nothing.
import { fail } from "../lib/errors.mjs";
import { covers } from "./text.mjs";

/**
 * @param memory from openMemory() with an authenticator, or null
 * @param paths files that the plan touches. An entry about other files is left out.
 * @returns entries that a person can read before the work. `known: false` means that nobody looked, not that there is nothing.
 */
export function priorExperience(memory, { repo, paths, as_of, fingerprint, environment = null }) {
  if (memory === null || memory === undefined) return { known: false, reason: "memory_not_supplied", entries: [], left_out: null };
  if (typeof memory.lookup !== "function") fail("usage", "bad_memory");
  const found = memory.lookup({ repo, as_of, ...(fingerprint === undefined ? {} : { fingerprint }), environment });
  const about = (h) => Array.isArray(h.scope) && h.scope.some((s) => paths.some((p) => covers(s, p) || covers(p, s)));
  const unsigned = found.hits.filter((h) => h.authenticated !== true || h.trust !== "reviewed" || h.status !== "current"), good = found.hits.filter((h) => !unsigned.includes(h)), near = good.filter(about);
  return {
    known: true, reason: null, revocation_sequence: found.revocation_sequence,
    entries: near.map((h) => ({ id: h.id, kind: h.kind, scope: h.scope, counterevidence: h.counterevidence, environment_matches: h.environment_matches, receipt_digests: h.receipt_digests, decision_digest: h.decision_digest })),
    // One symptom with several causes is a question for a person.
    ambiguous: new Set(near.filter((h) => h.kind === "repair").map((h) => h.body.cause.id)).size > 1,
    left_out: { not_authenticated: unsigned.length, other_files: good.length - near.length, no_longer_valid: found.history.length, withheld: found.withheld },
  };
}
