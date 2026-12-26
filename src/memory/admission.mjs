// What an attempt and a verified experience must contain, and what it takes to turn work into experience.
import { assertContract, decisionAllows, problems } from "../contracts/index.mjs";
import { canonical, digest } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { decisionFrom, DIGEST, hasExactly, isObj, isUtc, sameIdentity, secretKind, utcMs } from "../intake/kit.mjs";
import { excluded } from "../knowledge/release/exclusion.mjs";

export const KINDS = Object.freeze(["repair", "decision", "review_finding"]);
export const OUTCOMES = Object.freeze(["failed", "rejected", "unverified"]);
const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/, SHA = /^[0-9a-f]{40}$/;
const bad = (what) => fail("refused", "memory_malformed", what);
const text = (s, max = 2000) => typeof s === "string" && s.trim().length > 0 && s.length <= max;
const list = (a, ok) => Array.isArray(a) && a.length <= 64 && a.every((x) => ok(x));
const wrap = (fn) => { try { return fn(); } catch (e) { if (e instanceof DsiError) throw e; throw new DsiError("refused", "memory_malformed"); } };

/** Names that only appear in evaluation or reviewer material. Such an entry is refused as a whole. */
const BLIND = /^(?:blind_prompt|expected_answer|answer_key|gold|holdout|rubric|reviewer_notes|reviewer_secret|system_prompt|raw_prompt|transcript)$/i;
function noPrivateMaterial(value, exclusion) {
  const walk = (v) => { if (typeof v === "string") { if (secretKind(v)) fail("refused", "secret_like_value"); } else if (v && typeof v === "object") for (const [k, x] of Object.entries(v)) { if (!Array.isArray(v) && BLIND.test(k)) fail("refused", "evaluation_material"); walk(x); } };
  walk(value);
  for (const citation of value.body?.citations ?? []) if (excluded(exclusion, { citation })) fail("refused", "evaluation_material");
  if (excluded(exclusion, { ...value, original_ids: [value.id, value.task_id, ...(value.parents ?? [])] })) fail("refused", "evaluation_material");
}

/** True when current exclusions no longer allow a stored attempt or experience. The list can grow after the entry was written. */
export function nowExcluded(value, exclusion) { try { noPrivateMaterial(value, exclusion); return false; } catch { return true; } }

/**
 * An ID starts with "exp." or "attempt.", so it can never be taken for a record or for the other kind.
 * nodeOf() gives its name in the impact map. Every other input keeps its own ID.
 */
export const nodeOf = (id) => (/^exp\./.test(id) ? `memory:${id}` : /^attempt\./.test(id) ? `attempt:${id}` : id);

/** Any actor can record an attempt, a model included. It stays unverified for ever. */
export const checkAttempt = (a, exclusion) => wrap(() => {
  noPrivateMaterial(a, exclusion);
  if (!hasExactly(a, ["schema", "id", "task_id", "fingerprint", "hypothesis", "outcome", "why", "repo", "pre_fix_sha", "patch_digest", "receipt_digest", "environment", "produced_by", "recorded_at", "parents"]) || a.schema !== "dsi.attempt.v1") bad("attempt fields");
  if (!ID.test(a.id) || !a.id.startsWith("attempt.") || !ID.test(a.task_id) || !DIGEST.test(a.fingerprint) || !text(a.hypothesis) || !OUTCOMES.includes(a.outcome) || !text(a.why) || !SHA.test(a.pre_fix_sha) || !isObj(a.environment)) bad("attempt");
  if ([a.patch_digest, a.receipt_digest].some((x) => x !== null && !DIGEST.test(x)) || !isUtc(a.recorded_at) || !list(a.parents, (p) => text(p, 128)) || !["human", "model", "tool"].includes(a.produced_by?.kind)) bad("attempt");
  return a;
});

const COMMON = ["schema", "id", "kind", "task_id", "repo", "proposed_by", "scope", "counterevidence", "valid_from", "review_expires_at", "supersedes", "parents", "body"];
const BODY = {
  repair: ["fingerprint", "cause", "failed_attempts", "pre_fix_sha", "post_fix_sha", "patch_digest", "test", "environment", "fixture_digest"],
  decision: ["statement", "rationale", "rejected_options", "citations"],
  review_finding: ["statement", "subject_digest", "severity", "resolution", "citations"],
};
export const checkExperience = (x, exclusion) => wrap(() => {
  noPrivateMaterial(x, exclusion);
  if (!hasExactly(x, COMMON) || x.schema !== "dsi.experience.v1" || !KINDS.includes(x.kind) || !hasExactly(x.body, BODY[x.kind])) bad("fields");
  if (!ID.test(x.id) || !x.id.startsWith("exp.") || !ID.test(x.task_id) || !text(x.repo, 140) || !ID.test(x.proposed_by?.id ?? "") || !list(x.scope, (s) => text(s, 512)) || !x.scope.length || !list(x.counterevidence, text)) bad("header");
  if (!isUtc(x.valid_from) || !isUtc(x.review_expires_at) || utcMs(x.review_expires_at) <= utcMs(x.valid_from) || (x.supersedes !== null && (!ID.test(x.supersedes) || x.supersedes === x.id)) || !list(x.parents, (p) => text(p, 128))) bad("dates or links");
  const b = x.body;
  if (x.kind === "repair") {
    if (!DIGEST.test(b.fingerprint) || !hasExactly(b.cause, ["id", "text"]) || !ID.test(b.cause.id) || !text(b.cause.text) || !list(b.failed_attempts, (a) => ID.test(a))) bad("repair");
    if (!SHA.test(b.pre_fix_sha) || !SHA.test(b.post_fix_sha) || b.pre_fix_sha === b.post_fix_sha || !DIGEST.test(b.patch_digest) || !DIGEST.test(b.fixture_digest) || !isObj(b.environment) || !hasExactly(b.test, ["check_id", "argv"]) || !ID.test(b.test.check_id) || !list(b.test.argv, (s) => typeof s === "string")) bad("repair");
  } else {
    if (!text(b.statement) || !list(b.citations, (c) => problems("citation", c).length === 0) || !b.citations.length) bad("a finding or decision needs a citation");
    // A released record names what can be revoked. The citation alone does not.
    if (b.citations.some((c) => c.kind === "document") && !x.parents.length) bad("a document citation needs its record in parents");
    if (x.kind === "decision" && (!text(b.rationale) || !list(b.rejected_options, (o) => hasExactly(o, ["option", "reason"]) && text(o.option) && text(o.reason)))) bad("decision");
    if (x.kind === "review_finding" && (!DIGEST.test(b.subject_digest) || !["high", "medium", "low"].includes(b.severity) || !["fixed", "accepted_risk", "not_a_defect"].includes(b.resolution))) bad("review finding");
  }
  return x;
});

/** What the human approves: the whole entry and the exact receipts behind it. */
export const experienceSubject = (x, receipts) => ({ schema: "dsi.experience-subject.v1", experience: digest(x), receipts: receipts.map((r) => digest(r)) });

const outcomeOf = (r, test) => r.checks.find((c) => c.id === test.check_id && canonical(c.argv) === canonical(test.argv))?.outcome;
/**
 * Throws unless the receipts prove the repair. receipts for a repair, in this order:
 *   before    the test on the unfixed commit. It must fail there.
 *   after     the patch on the same commit, run by an independent verifier. Everything must pass.
 *   fixture   the regression fixture with its negative example. Everything must pass.
 */
export function assertReproduced(x, receipts, at) {
  for (const r of receipts) assertContract("receipt", r);
  const [before, after, fixture] = receipts, b = x.body, no = (why) => fail("refused", "not_reproduced", why);
  if (receipts.length !== 3) no("three receipts are required");
  if (receipts.some((r) => r.repo !== x.repo || r.base_sha !== b.pre_fix_sha)) no("a receipt is for another commit");
  if (outcomeOf(before, b.test) !== "failed") no("the test did not fail before the fix");
  if (after.subject.kind !== "patch" || after.subject.digest !== b.patch_digest || after.result !== "passed" || outcomeOf(after, b.test) !== "passed") no("the fix did not pass");
  if (fixture.subject.kind !== "replay" || fixture.subject.digest !== b.fixture_digest || fixture.result !== "passed") no("the regression fixture did not pass");
  // Who wrote the patch cannot verify it, and cannot verify the fixture for it either, whoever wrote that one.
  for (const r of [after, fixture]) if (!r.independent || r.verifier.kind === "model" || [r.author.id, after.author.id, x.proposed_by.id].some((id) => sameIdentity(r.verifier.id, id))) fail("refused", "not_independent");
  if (receipts.some((r) => !(utcMs(r.finished_at) <= utcMs(at)))) no("a receipt is from the future");
}
/** authenticate: see decisionFrom() in src/intake/kit.mjs. Without it nothing is admitted, except with simulated: true, which is for tests. */
export function admitExperience({ experience: x, receipts = [], decision, exclusion, authenticate = null, simulated = false, at }) {
  checkExperience(x, exclusion);
  if (authenticate === null && simulated !== true) fail("refused", "authentication_required");
  if (x.kind === "repair") assertReproduced(x, receipts, at); else for (const r of receipts) assertContract("receipt", r);
  const subject = experienceSubject(x, receipts);
  decision = decisionFrom(authenticate, decision, { purpose: "experience_admit", subject, at });
  const v = decisionAllows(decision, { kind: "human-approval", subjectKind: "evidence", subject, at });
  if (!v.ok) fail("refused", "not_admitted", v.reason);
  if (sameIdentity(decision.decided_by.id, x.proposed_by.id) || receipts.some((r) => sameIdentity(decision.decided_by.id, r.author.id))) fail("refused", "self_review");
  return { experience: x, receipt_digests: receipts.map((r) => digest(r)), decision_digest: digest(decision), authenticated: authenticate !== null };
}
