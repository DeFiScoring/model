// Turns an accepted patch into a draft experience record. A merge proves that someone accepted a change. It proves
// neither the cause nor that the change fixed anything. So a draft needs a stated diagnosis and three receipts, and
// what is missing is listed instead of guessed. Commit messages and pull request texts are not read at all.
//
// The draft is no experience yet. A person approves it through admit(), see admission.mjs and the authority (#47).
import { compare } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { DIGEST, hasExactly, isObj, isUtc, utcMs } from "../intake/kit.mjs";
import { changedPaths, isAncestor, listTree, resolveCommit } from "../git/objects.mjs";
import { assertReproduced, checkExperience } from "./admission.mjs";
import { fingerprint } from "./fingerprint.mjs";

const DAY = 86_400_000, filled = (s) => typeof s === "string" && s.trim().length > 0;
/** Files that a test command names. */
export const filesOf = (argv) => argv.filter((a) => /^[\w./-]+\.(?:[cm]?[jt]s|py|sol|rs|go)$/.test(a)).map((a) => a.replace(/^\.\//, ""));
/** Names one commit of one repository in the impact map. A revert of that commit then reaches everything built on it. */
export const revisionId = (repo, sha) => `${repo}@${sha}`;

/** The facts about an accepted change that Git can prove. before and after are commits, and after has to be on the accepted branch. */
export function acceptedChange({ clone, repo, before, after, branch }) {
  const pre = resolveCommit(clone, before), post = resolveCommit(clone, after), head = resolveCommit(clone, branch);
  if (pre === post || !isAncestor(clone, pre, post)) fail("refused", "change_malformed", "the first commit is not an ancestor of the second");
  if (!isAncestor(clone, post, head)) fail("refused", "change_not_accepted", "the commit is not on the accepted branch");
  return { schema: "dsi.accepted-change.v1", repo, pre_fix_sha: pre, post_fix_sha: post, accepted_at_head: head, paths: changedPaths(clone, pre, post).map((c) => c.path), files: listTree(clone, post).map((e) => e.path) };
}

/**
 * diagnosis: written by a person or a model that is named in stated_by, and never derived here:
 *   { stated_by: { id }, cause: { id, text }, applies_to: [scope], contraindications: [text], failed_attempts: [attempt ID] }
 * failure: { test, error, message, frames }. verification: { test: { check_id, argv }, environment, patch_digest, fixture_digest }.
 * sources: IDs of released records behind it, such as an incident report. Their revocation ends the entry.
 * Returns { status: "draft", experience } or { status: "insufficient", missing: [...] }.
 */
export function draftFromAccepted({ change, id, task_id, diagnosis = null, failure = null, verification = null, receipts = [], sources = [], supersedes = null, at, review_days = 180, exclusion }) {
  if (!isUtc(at) || !Number.isSafeInteger(review_days) || review_days < 1 || review_days > 365) fail("usage", "invalid_arguments", "time");
  if (!hasExactly(change, ["schema", "repo", "pre_fix_sha", "post_fix_sha", "accepted_at_head", "paths", "files"]) || change.schema !== "dsi.accepted-change.v1") fail("refused", "change_malformed");
  const missing = [], need = (ok, what) => { if (!ok) missing.push(what); return ok; }, d = isObj(diagnosis) ? diagnosis : {}, v = isObj(verification) ? verification : {};
  need(filled(d.cause?.id) && filled(d.cause?.text) && filled(d.stated_by?.id), "root_cause");
  need(Array.isArray(d.applies_to) && d.applies_to.length > 0, "applicable_context");
  // Where a lesson stops is part of the lesson. "None known" has to be written down as well.
  need(Array.isArray(d.contraindications) && d.contraindications.length > 0, "contraindications");
  need(isObj(failure), "failure_signature");
  const test = need(Array.isArray(v.test?.argv) && v.test.argv.length > 0, "regression_test") ? filesOf(v.test.argv) : [];
  if (v.test && !(test.length && test.every((f) => change.files.includes(f)))) missing.push("regression_test_in_source");
  need(DIGEST.test(v.patch_digest ?? "") && DIGEST.test(v.fixture_digest ?? "") && isObj(v.environment), "verification");
  need(receipts.length === 3, "receipts");
  if (missing.length) return { status: "insufficient", missing: [...new Set(missing)].sort(compare) };
  const experience = {
    schema: "dsi.experience.v1", id, kind: "repair", task_id, repo: change.repo, proposed_by: { id: d.stated_by.id }, scope: d.applies_to, counterevidence: d.contraindications, valid_from: at, review_expires_at: new Date(utcMs(at) + review_days * DAY).toISOString(), supersedes,
    parents: [...new Set([revisionId(change.repo, change.post_fix_sha), ...sources])].sort(compare),
    body: { fingerprint: fingerprint(failure).id, cause: { id: d.cause.id, text: d.cause.text }, failed_attempts: d.failed_attempts ?? [], pre_fix_sha: change.pre_fix_sha, post_fix_sha: change.post_fix_sha, patch_digest: v.patch_digest, test: v.test, environment: v.environment, fixture_digest: v.fixture_digest },
  };
  checkExperience(experience, exclusion);
  // Receipts that do not prove the repair are missing evidence. Every other refusal stays a refusal.
  try { assertReproduced(experience, receipts, at); } catch (e) {
    if (e instanceof DsiError && ["not_reproduced", "not_independent"].includes(e.code)) return { status: "insufficient", missing: [e.code] };
    throw e;
  }
  return { status: "draft", experience };
}
