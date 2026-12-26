// Qualification records. Four scales use similar names for different things, so
// a record names its track and a result on one track never answers for another.
//
//   autonomy-stage  what an agent may do unattended (epic #1, stages.v1.json)
//   tracker-level   L0-L5 of the DSI tracker: research intelligence to continuously improving
//   website-level   L0-L5 of the website contract: registered to sustained
//   role            one specialist role with its own cases
//   capability      one named component or calculation
import { canonicalJson, compare, digest, isDigest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { decisionAllows } from "../../src/contracts/index.mjs";
import { isIdentity } from "./holdout.mjs";

export const TRACKS = Object.freeze({ "autonomy-stage": /^S[1-5]$/, "tracker-level": /^L[0-5]$/, "website-level": /^L[0-5]$/, role: /^[a-z][a-z0-9-]{2,60}$/, capability: /^[a-z][a-z0-9-]{2,60}$/ });
export const STATUSES = Object.freeze(["qualified", "provisional", "failed", "blocked", "unrun"]);
/** What was measured, exactly. A part that does not exist is { none: "why" }, never left out. */
export const PARTS = Object.freeze(["model", "corpus", "policy", "runtime", "methodology", "evaluation"]);
/** Changes that do not end a qualification must be listed here, with a reason. There are none yet. */
export const IMMATERIAL = Object.freeze({});

export function subjectProblems(s) {
  if (s === null || typeof s !== "object" || Array.isArray(s)) return ["missing"];
  const p = PARTS.filter((k) => !(k in s)).map((k) => `${k}_missing`);
  for (const [k, v] of Object.entries(s)) {
    if (!PARTS.includes(k)) p.push(`${k}_unknown`);
    else if (!(v && typeof v === "object" && ((typeof v.none === "string" && v.none && Object.keys(v).length === 1) || (typeof v.id === "string" && v.id && !/^(latest|main|head|default)$/i.test(v.id) && isDigest(v.digest) && Object.keys(v).length === 2)))) p.push(`${k}_not_exact`);
  }
  if (s.evaluation && "none" in s.evaluation) p.push("evaluation_not_exact");
  return p;
}

/** Any status except qualified. That one comes from authorize() only. */
export function record({ track, target, scope, status, reasons, subject = null, evidence = [], recorded_at, valid_until = null }) {
  if (!Object.hasOwn(TRACKS, track) || !TRACKS[track].test(target ?? "")) throw new TypeError("track_or_target");
  if (status === "qualified") throw new TypeError("a record cannot declare itself qualified");
  if (!STATUSES.includes(status) || typeof scope !== "string" || !scope.trim() || !Array.isArray(reasons) || !reasons.length || !reasons.every((r) => typeof r === "string" && r) || utcMs(recorded_at) === null) throw new TypeError("record");
  if (!Array.isArray(evidence) || !evidence.every(isDigest)) throw new TypeError("evidence digests");
  if (["provisional", "failed"].includes(status) && (!evidence.length || subjectProblems(subject).length)) throw new TypeError("a measured status needs its evidence and exact subject");
  if (["unrun", "blocked"].includes(status) && evidence.length) throw new TypeError("nothing was measured");
  if (status === "provisional" && (utcMs(valid_until) === null || utcMs(valid_until) <= utcMs(recorded_at))) throw new TypeError("valid_until");
  return seal({ schema: "dsi.qualification-record/1", track, target, scope, status, reasons, subject, evidence, recorded_at, valid_until, authorized_by: null, decision_digest: null });
}

/**
 * Is the decider somebody else than all of `others`? identityOf(id) gives the registered identity behind a name, or null.
 * Two names of one person have the same identity. A name nobody registered is refused, because it could be a second name.
 */
export function deciderProblem(identityOf, decider, others) {
  if (typeof identityOf !== "function") return "identities_unchecked";
  let ids; try { ids = [decider, ...others].map((id) => identityOf(id)); } catch { return "identities_unchecked"; }
  // Spelling never makes two people out of one: composed letters, invisible characters, case and spaces do not count.
  const plain = ids.map((x) => (typeof x === "string" ? x.normalize("NFKC").replace(/\p{Cf}/gu, "").replace(/\s+/g, " ").trim().toLowerCase() : ""));
  if (!plain.every(Boolean)) return "identity_unregistered";
  const [me, ...rest] = plain;
  return rest.includes(me) ? "decider_not_independent" : null;
}
/** A person's decision about exactly this provisional record. authors: everyone who built, ran or evaluated it. */
export function authorize(r, { decision, verifyDecision, identityOf, authors, now }) {
  const no = (reason) => ({ ok: false, reason, record: r });
  if (!sealed(r) || r.schema !== "dsi.qualification-record/1" || r.status !== "provisional") return no("record_not_provisional");
  if (!(utcMs(now) >= utcMs(r.recorded_at) && utcMs(now) < utcMs(r.valid_until))) return no("record_expired");
  if (!Array.isArray(authors) || !authors.length || !authors.every(isIdentity)) return no("authors_unknown");
  if (typeof verifyDecision !== "function") return no("decision_unverified");
  const a = decisionAllows(decision, { kind: "human-approval", subjectKind: "evidence", subject: r, at: now }); if (!a.ok) return no(`decision_${a.reason}`);
  if (decision.decided_by.role !== "human-owner" || decision.decided_by.kind !== "human") return no("decision_not_by_owner");
  const other = authors.includes(decision.decided_by.id) ? "decider_not_independent" : deciderProblem(identityOf, decision.decided_by.id, authors); if (other) return no(other);
  let ok = false; try { ok = verifyDecision(JSON.parse(canonicalJson(decision))) === true; } catch { /* not verified */ } if (!ok) return no("decision_unverified");
  const { digest: _d, ...rest } = r;
  return { ok: true, reason: null, record: seal({ ...rest, status: "qualified", authorized_by: decision.decided_by.id, decision_digest: digest(decision) }) };
}

/** Does this record answer the question? Only for the same track, target and scope, while valid and unchanged. */
export function holds(r, { track, target, scope, subject, now }) {
  const no = (reason) => ({ ok: false, reason });
  if (!sealed(r) || r.schema !== "dsi.qualification-record/1") return no("record_not_sealed");
  if (r.track !== track) return no("other_track"); if (r.target !== target) return no("other_target"); if (r.scope !== scope) return no("other_scope");
  if (r.status !== "qualified") return no(`status_${r.status}`);
  const c = changed(r, subject); if (c.length) return no(`invalidated:${c.join(",")}`);
  const t = utcMs(now); return t !== null && t >= utcMs(r.recorded_at) && t < utcMs(r.valid_until) ? { ok: true, reason: null } : no("record_expired");
}
/** Parts that differ from what was measured. A part that cannot be read counts as changed. */
export function changed(r, subject) {
  if (subjectProblems(subject).length) return ["subject_unknown"];
  return PARTS.filter((k) => canonicalJson(r.subject?.[k] ?? null) !== canonicalJson(subject[k]) && !Object.hasOwn(IMMATERIAL, k)).sort(compare);
}
