// Independent verification of a candidate patch (#18).
//
// The verifier gets a candidate and trusts nothing the writer says about it.
// It reads the base from Git objects at the pinned commit, applies the static
// checks, then runs its own cases on the base and on the candidate in fresh
// workspaces of its own qualified runner. The candidate is mounted read-only.
//
// Expected results stay outside the jail. A case passes only if the exact
// expected output appears, so a patch that exits early with code 0 fails.
import { createPublicKey } from 'node:crypto';
import { assertContract, utcMillis } from '../contracts/index.mjs';
import { digest } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { IsolationError } from '../isolation/host.mjs';
import { authorizedRun } from '../isolation/leased-job.mjs';
import { readRevision } from '../isolation/worktree.mjs';
import { decisionSignatureValid, isSignedDecision } from '../../policy/capabilities/approval.mjs';
import { checkRelativePath } from '../../policy/capabilities/paths.mjs';
import { hasExactKeys, isId } from '../../policy/capabilities/shapes.mjs';
import { candidateDigest, makeCandidate, VERIFIER_DIR } from './candidate.mjs';
import * as checks from './checks.mjs';
import { signReceipt } from './receipt.mjs';

const refuse = (code) => { throw new DsiError('refused', code); };
export const REQUIRED_REVIEWS = Object.freeze({ 'review.code': 'independent-code-reviewer', 'review.security': 'security-reviewer' });

/**
 * plan: held by the verifier, never shown to the writer.
 *   { id, canary, repeats, files: [{ path, content }], cases: [{ id, kind, argv, required, expect: { exit_code, stdout } }] }
 * kind 'regression' must miss its expectation on the base and meet it on the
 * candidate; 'preserve' must meet it on both.
 */
export function checkPlan(plan) {
  const bad = () => refuse('verification_plan_invalid');
  if (!hasExactKeys(plan, ['id', 'canary', 'repeats', 'files', 'cases']) || !isId(plan.id) || typeof plan.canary !== 'string' || plan.canary.length < 16) bad();
  if (!Number.isInteger(plan.repeats) || plan.repeats < 2 || plan.repeats > 10 || !Array.isArray(plan.files) || !Array.isArray(plan.cases) || plan.cases.length > 100) bad();
  for (const f of plan.files) if (!hasExactKeys(f, ['path', 'content']) || checkRelativePath(f.path) || !f.path.startsWith(VERIFIER_DIR) || typeof f.content !== 'string') bad();
  if (plan.files.length && !plan.files.some((f) => f.content.includes(plan.canary))) bad();
  const ids = new Set();
  for (const c of plan.cases) {
    if (!hasExactKeys(c, ['id', 'kind', 'argv', 'required', 'expect']) || !/^[a-z][a-z0-9-]{0,63}$/.test(c.id) || ids.has(c.id) || !['regression', 'preserve'].includes(c.kind) || typeof c.required !== 'boolean') bad();
    if (!Array.isArray(c.argv) || !hasExactKeys(c.expect, ['exit_code', 'stdout']) || !Number.isInteger(c.expect.exit_code) || typeof c.expect.stdout !== 'string') bad();
    // Without output to compare, any program that exits 0 would pass.
    if (!c.expect.stdout.trim()) bad();
    ids.add(c.id);
  }
  // A patch without a case that fails before and passes after shows no effect.
  if (!plan.cases.some((c) => c.required && c.kind === 'regression')) bad();
  return plan;
}

/**
 * Without a registry, a second name of the author would pass as somebody else. The answer has to be a text: two promises or
 * objects are never equal, so everybody would look independent. Anything else counts as not registered.
 */
const INVISIBLE = /[\p{Cf}\p{Cc}]/gu;
export function registry(identityOf) {
  if (typeof identityOf !== 'function') throw new DsiError('usage', 'identity_registry_required');
  return (name) => { const x = identityOf(name); return typeof x === 'string' && x.trim() ? x.normalize('NFKC').replace(INVISIBLE, '').trim().toLowerCase() || null : null; };
}
const outcomeOf = (list) => (list.length ? 'failed' : 'passed');

// A signed review by a registered reviewer who is neither the author nor the verifier.
/** One key is one signer, however many names use it. */
export const keyMark = (key) => `key:${digest(createPublicKey(key).export({ format: 'jwk' }).x)}`;
// taken: identities and keys that already spoke for this patch. One person cannot be both reviewers, or verifier too.
// withdrawn(name, key_id): true when the authority has withdrawn that person, model or key. A registry entry can name its
// key as key_id, as directKeys() of src/authority does. Without it only the names are checked.
export function reviewOutcome(envelope, role, { reviewers, author, verifier, subject, epoch, now, identityOf, withdrawn, taken = new Set() }) {
  if (typeof withdrawn !== 'function') throw new DsiError('usage', 'withdrawal_check_required');
  if (!Number.isFinite(now)) throw new DsiError('usage', 'time_required');
  const identity = registry(identityOf);
  if (!envelope) return { outcome: 'not_run', findings: [{ code: 'review_missing', path: null }] };
  const no = (code) => ({ outcome: 'failed', findings: [{ code, path: null }] });
  if (!isSignedDecision(envelope)) return no('review_malformed');
  const d = envelope.decision; const who = Object.hasOwn(reviewers, d.decided_by.id) ? reviewers[d.decided_by.id] : null;
  if (!who || who.role !== role || d.decided_by.role !== role || who.kind !== d.decided_by.kind) return no('reviewer_not_registered');
  const me = identity(d.decided_by.id); const others = [identity(author.id), identity(verifier.id)];
  if (!me || others.includes(null)) return no('identity_not_registered');
  if (others.includes(me)) return no('reviewer_not_independent');
  if ([d.decided_by.id, author.id, verifier.id].some((id) => withdrawn(id, null))) return no('identity_withdrawn');
  if (withdrawn(d.decided_by.id, who.key_id ?? null)) return no('key_withdrawn');
  let mark; try { mark = keyMark(who.public_key); } catch { return no('review_signature'); }
  if (taken.has(me) || taken.has(mark)) return no('reviewer_counted_twice');
  if (!decisionSignatureValid(envelope, who.public_key)) return no('review_signature');
  if (d.kind !== 'review' || d.subject.kind !== 'patch' || d.subject.digest !== subject) return no('review_of_another_patch');
  if (envelope.epoch !== epoch || now < utcMillis(d.decided_at) || now >= utcMillis(d.expires_at)) return no('review_not_current');
  if (d.outcome !== 'allow') return no('review_rejected');
  taken.add(me); taken.add(mark);
  return { outcome: 'passed', findings: [] };
}

/**
 * Returns { envelope, findings, risks }. `findings` maps a check to codes and
 * paths; it holds no expected value, so it can be shown to the writer.
 *
 * who: { session, actor, task_id, purpose } of a broker session with the verify
 * duty. The broker refuses that session to an actor who wrote for this task.
 * identityOf: the registered identity behind a name, or null, for example trust.identityOf of src/authority. It finds
 * a person or model with two names. Required.
 */
export async function verifyCandidate({ task, candidate: given, author, plan: rawPlan, repoDir, broker, epoch, runner, who, reviews = {}, reviewers = {}, identityOf, privateKey, limits, now = Date.now }) {
  const identity = registry(identityOf); assertContract('task', task); const plan = checkPlan(structuredClone(rawPlan));
  const candidate = makeCandidate(structuredClone(given)); const subject = candidateDigest(candidate);
  if (task.mode !== 'write') refuse('task_not_writable');
  if (candidate.repo !== task.target.repo) refuse('candidate_wrong_repository');
  if (candidate.base_sha !== task.target.base_sha) refuse('candidate_wrong_base');
  if (who.task_id !== task.id) refuse('verifier_wrong_task');
  if ([author.id, who.actor.id].some((id) => !identity(id))) refuse('identity_not_registered');
  if (identity(author.id) === identity(who.actor.id)) refuse('verifier_is_author');
  // The authority knows who wrote for this task. A caller that names somebody else would hide the real writer.
  if (broker.writersOf(task.id).some((w) => (identity(w) ?? w) !== identity(author.id))) refuse('author_is_not_the_writer');
  const withdrawn = (id, key = null) => broker.withdrawn(id, key); const mayGoOn = () => { if (broker.stopped()) throw new IsolationError('broker_denied', 'halted'); if (withdrawn(who.actor.id)) refuse('verifier_withdrawn'); };
  mayGoOn();
  const started = now();
  const { files: base, masked } = readRevision(repoDir, candidate.base_sha);
  const input = { base, masked, candidate, task, plan };
  const list = []; const findings = {};
  const add = (id, outcome, found, extra = {}) => {
    list.push({ id, argv: null, required: true, outcome, exit_code: null, output_digest: digest(found), ...extra });
    if (found.length) findings[id] = found;
  };
  const applies = checks.appliesToBase(input);
  add('candidate.applies', outcomeOf(applies), applies);
  for (const [id, fn] of [['scope.write', checks.scope], ['scope.protected', checks.protectedPaths], ['dependencies.unchanged', checks.dependencies], ['tests.integrity', checks.testIntegrity], ['redaction.scan', checks.redaction], ['holdout.isolation', checks.holdout]]) {
    const found = fn(input); add(id, outcomeOf(found), found);
  }
  const rules = checks.security(input);
  add('security.rules', outcomeOf(rules.block), rules.block);

  // Hostile code only runs when the static checks found nothing.
  const clean = list.every((c) => c.outcome === 'passed');
  const spaces = {};
  try {
    if (clean) {
      const own = plan.files.map((f) => ({ ...f, mode: '100644' }));
      spaces.base = runner.createWorkspace({ repo: repoDir, sha: candidate.base_sha, overlay: own });
      spaces.candidate = runner.createWorkspace({ repo: repoDir, sha: candidate.base_sha, overlay: [...candidate.files, ...own] });
    }
    for (const c of plan.cases) {
      const extra = { argv: c.argv, required: c.required };
      if (!clean) { add(`case.${c.id}`, 'not_run', [{ code: 'static_checks_failed', path: null }], extra); continue; }
      const once = async (ws) => {
        const r = await authorizedRun({ broker, runner, who, ws, path: 'verification-root/', argv: c.argv, limits, readOnlyWork: true, now });
        return { ran: r.status === 'completed', stopped: r.status === 'limit', exit_code: r.exit_code, met: r.status === 'completed' && r.exit_code === c.expect.exit_code && r.stdout === c.expect.stdout };
      };
      const before = await once(spaces.base); const after = [];
      for (let i = 0; i < plan.repeats; i += 1) after.push(await once(spaces.candidate));
      const code = !before.ran ? 'base_run_inconclusive'
        : after.some((a) => !a.ran && !a.stopped) ? 'candidate_run_inconclusive'
          : c.kind === 'regression' && before.met ? 'already_passes_on_base'
            : c.kind === 'preserve' && !before.met ? 'fails_on_base'
              : after.every((a) => a.met) ? null : after.some((a) => a.met) ? 'flaky' : after.some((a) => a.stopped) ? 'limit_reached' : 'wrong_result';
      const outcome = code === null ? 'passed' : code.endsWith('_inconclusive') ? 'not_run' : 'failed';
      const last = after.at(-1).exit_code;
      add(`case.${c.id}`, outcome, code ? [{ code, path: null }] : [], { ...extra, exit_code: outcome === 'passed' && last !== 0 ? null : last });
    }
  } finally { for (const ws of Object.values(spaces)) runner.destroy(ws); }

  const taken = new Set([keyMark(privateKey)]);
  for (const [id, role] of Object.entries(REQUIRED_REVIEWS)) {
    const r = reviewOutcome(reviews[id], role, { reviewers, author, verifier: who.actor, subject, epoch, now: now(), identityOf, withdrawn, taken });
    add(id, r.outcome, r.findings);
  }
  const counts = { passed: 0, failed: 0, skipped: 0, not_run: 0 };
  for (const c of list) counts[c.outcome] += 1;
  const blocked = list.some((c) => c.required && ['skipped', 'not_run'].includes(c.outcome));
  const utc = (ms) => new Date(ms).toISOString();
  const receipt = {
    schema: 'dsi.receipt.v1', id: `receipt-${subject.slice(0, 16)}-${started}`, task_id: task.id, subject: { kind: 'patch', digest: subject }, repo: candidate.repo, base_sha: candidate.base_sha,
    author, verifier: who.actor, independent: true, checks: list, counts, result: counts.failed ? 'failed' : blocked || !counts.passed ? 'incomplete' : 'passed',
    input_digests: [...new Set([digest(task), digest(plan), runner.toolPin().digest, ...Object.keys(REQUIRED_REVIEWS).filter((k) => reviews[k]).map((k) => digest(reviews[k]))])].sort(),
    output_digests: [digest(rules.review)],
    environment: { platform: `${process.platform}-${process.arch}`, runtime: `node ${process.versions.node}`, isolation: 'container', network: 'denied' },
    limitations: [
      'Static rules find known patterns only. They do not show that the patch is safe.',
      'Independence is by registered identity. Two registrations for one person or model are not detected.',
      ...(masked.length ? [`${masked.length} credential-named file(s) of the base were left out of the run.`] : []),
    ],
    started_at: utc(started), finished_at: utc(Math.max(started, now())),
  };
  mayGoOn();
  return { envelope: signReceipt(assertContract('receipt', receipt), privateKey), findings, risks: rules.review };
}
