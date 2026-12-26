// The stable way for other modules (Session 01 and the planner) to read engineering memory. It has no call that writes.
//
//   lookup(question) -> the same as openMemory().lookup(), so that priorExperience() takes this object as it is
//   advice({ repo, as_of, paths?, fingerprint?, kind?, environment?, replay? }) -> what may be used, and apart from it what may not
//   checkPlan({ plan_id, memory_ids, as_of }) -> is every entry that a pending plan was built on still current
//
// Within v1, fields are only added.
import { compare } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { covers } from "../planning/text.mjs";

export const MEMORY_ACCESS = "dsi.memory-access.v1";
const LESSON = ["id", "kind", "scope", "counterevidence", "environment_matches", "receipt_digests", "decision_digest", "admitted_at", "body"];
const pick = (o, keys) => Object.fromEntries(keys.map((k) => [k, o[k]]));

export function openAccess(memory) {
  if (typeof memory?.lookup !== "function" || typeof memory?.entries !== "function") fail("usage", "bad_memory");
  const lookup = (q) => memory.lookup(q);
  return Object.freeze({
    interface: MEMORY_ACCESS,
    lookup,
    /**
     * advice: current entries that an authenticated person approved, for these paths and not for another environment.
     * status: "ok"; "ambiguous", when one symptom has several proven causes; or "none", which means that nothing is
     * proven and not that there is nothing to know.
     * not_advice says why the rest was left out. An ended entry shows its reason and its cause, never its repair.
     */
    advice({ repo, as_of, paths = null, fingerprint, kind, environment = null, replay = null }) {
      if (typeof repo !== "string" || !repo) fail("usage", "repo_required");
      const found = lookup({ repo, as_of, environment, replay, ...(fingerprint === undefined ? {} : { fingerprint }), ...(kind === undefined ? {} : { kind }) });
      const about = (h) => paths === null || h.scope.some((s) => paths.some((p) => covers(s, p) || covers(p, s))), hits = found.hits.filter(about);
      const signed = hits.filter((h) => h.authenticated === true && h.trust === "reviewed" && h.status === "current"), use = signed.filter((h) => h.environment_matches !== false);
      return {
        schema: MEMORY_ACCESS, repo, as_of, revocation_sequence: found.revocation_sequence,
        status: !use.length ? "none" : new Set(use.filter((h) => h.kind === "repair").map((h) => h.body.cause.id)).size > 1 ? "ambiguous" : "ok",
        advice: use.map((h) => pick(h, LESSON)),
        not_advice: {
          history: found.history.filter(about).map((h) => ({ id: h.id, kind: h.kind, status: h.status, cause: h.body.cause ? { id: h.body.cause.id, text: h.body.cause.text } : null })),
          not_authenticated: hits.filter((h) => !signed.includes(h)).map((h) => h.id), other_environment: signed.filter((h) => !use.includes(h)).map((h) => h.id), other_paths: found.hits.length - hits.length, withheld: found.withheld,
        },
      };
    },
    /**
     * A plan is stale as soon as one entry was reverted, replaced, withdrawn or expired, is unknown, was approved by
     * nobody that was authenticated, or may not be shown any more. Then it has to be made again.
     */
    checkPlan({ plan_id, memory_ids, as_of }) {
      if (typeof plan_id !== "string" || !Array.isArray(memory_ids) || memory_ids.some((x) => typeof x !== "string")) fail("usage", "plan_malformed");
      const now = new Map(memory.entries({ as_of }).map((e) => [e.id, e.status])), { hits } = lookup({ as_of }), shown = new Map(hits.map((h) => [h.id, h.authenticated === true && h.trust === "reviewed" ? "current" : "not_authenticated"]));
      const reasons = [...new Set(memory_ids)].sort(compare).map((id) => ({ id, status: now.get(id) === "current" ? shown.get(id) ?? "withheld" : now.get(id) ?? "unknown" })).filter((x) => x.status !== "current");
      return { plan_id, status: reasons.length ? "stale" : "current", reasons };
    },
  });
}
