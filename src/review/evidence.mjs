// What stands behind a patch, by kind, and what is still missing. A passing
// test, a model's opinion, an independent agent's review and a person's
// approval are different things. This keeps them apart when the evidence goes
// to the next reader, and never adds them up to a "yes".
import { digest } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { candidateDigest } from './candidate.mjs';
import { receiptProblem, verdictDigest } from './receipt.mjs';
import { keyMark, registry, REQUIRED_REVIEWS, reviewOutcome } from './verify.mjs';

export const KINDS = Object.freeze({
  'automated-test': 'A registered verifier ran it and signed the receipt.',
  'model-review': 'A model says so. No proof of who, or not independent. It counts for nothing.',
  'independent-agent-review': 'Signed by a registered model or tool that is neither author nor verifier.',
  'human-review': 'Signed by a registered person who is neither author nor verifier. A review, not an approval.',
  'human-approval': 'Signed by a registered owner for this exact submission. Only the authority (#47) can say so.',
});

/**
 * receipts: signed receipts for this candidate, the first one is the main one.
 * reviews: { 'review.code'?, 'review.security'? }, checked again here and not taken from the receipt.
 * withdrawn(name): whether the authority has withdrawn somebody, for example broker.withdrawn(name). Required.
 * identityOf(name): the registered identity behind a name, or null. Required.
 * approval: { ledger, request } with the ledger of src/authority and the pr_submit request of this patch, or null. The
 * ledger is asked. What a caller says about an approval counts for nothing.
 */
export function evidenceReport({ candidate, receipts, verifiers, reviews = {}, reviewers = {}, author, epoch, approval = null, identityOf, withdrawn, now }) {
  if (typeof withdrawn !== 'function') throw new DsiError('usage', 'withdrawal_check_required');
  const identity = registry(identityOf); const writer = identity(author.id);
  if (!Number.isFinite(now)) throw new DsiError('usage', 'time_required');
  const subject = candidateDigest(candidate); const items = []; const missing = new Set();
  const good = [];
  for (const e of receipts) {
    const why = receiptProblem(e, verifiers) ?? (e.receipt.subject.kind !== 'patch' || e.receipt.subject.digest !== subject ? 'receipt_for_another_patch' : e.receipt.author.id !== author.id ? 'receipt_names_another_author' : null);
    if (why) { items.push({ kind: 'automated-test', by: null, counts: false, code: why, digest: null }); continue; }
    const r = e.receipt; const me = identity(r.verifier.id);
    const own = !me || !writer ? 'identity_not_registered' : me === writer ? 'verifier_is_author' : withdrawn(r.verifier.id, verifiers[r.verifier.id].key_id ?? null) ? 'identity_withdrawn' : r.result === 'passed' ? null : `verification_${r.result}`;
    items.push({ kind: 'automated-test', by: r.verifier.id, counts: own === null, code: own, digest: digest(e) });
    if (own === null) good.push({ me, verdict: verdictDigest(r), verifier: r.verifier });
  }
  if (!good.length) missing.add('automated-test');
  // Two receipts from one verifier are one opinion.
  const reproduced = good.length > 0 && good.some((g) => g.me !== good[0].me && g.verdict === good[0].verdict);
  if (!reproduced) missing.add('second-verifier');
  if (good.some((g) => g.verdict !== good[0].verdict)) missing.add('verifiers-disagree');

  const taken = new Set(good.map((g) => keyMark(verifiers[g.verifier.id].public_key))); const verifier = good[0]?.verifier ?? author;
  for (const [id, role] of Object.entries(REQUIRED_REVIEWS)) {
    if (!reviews[id]) { missing.add(id); continue; }
    const r = reviewOutcome(reviews[id], role, { reviewers, author, verifier, subject, epoch, now, identityOf, withdrawn, taken });
    const by = reviews[id]?.decision?.decided_by?.id; const known = typeof by === 'string' && Object.hasOwn(reviewers, by) ? by : null; const ok = r.outcome === 'passed';
    const code = r.findings[0]?.code ?? null;
    // A valid objection is worth as much as a valid yes.
    const signed = ok || code === 'review_rejected';
    items.push({ kind: !signed ? 'model-review' : reviewers[known].kind === 'human' ? 'human-review' : 'independent-agent-review', by: known, counts: ok, code, digest: ok ? digest(reviews[id]) : null });
    if (!ok) missing.add(id);
  }
  if (!items.some((i) => i.kind === 'human-review' && i.counts)) missing.add('human-review');
  // Test identities only: even a complete approval says "simulated", never "qualified".
  const approved = approval?.request?.operation === 'pr_submit' && approval.request.patch_digest === subject && approval.ledger.standing(approval.request) === null;
  if (approved) items.push({ kind: 'human-approval', by: null, counts: true, code: null, digest: null });
  else missing.add('human-approval');
  return Object.freeze({ schema: 'dsi.evidence-report.v1', repo: candidate.repo, base_sha: candidate.base_sha, candidate_digest: subject, verdict_digest: good[0]?.verdict ?? null, reproduced, evidence: items, missing: [...missing].sort(), qualified: false });
}

/**
 * What a second verifier needs to repeat the verdict from a clean checkout. It holds digests and the exact revision,
 * never the plan: the plan goes to the verifier by another way, so that the author cannot read it here.
 */
export function handoff(report, { task, plan, toolPin }) {
  if (report?.schema !== 'dsi.evidence-report.v1' || task.target.repo !== report.repo || task.target.base_sha !== report.base_sha) throw new DsiError('refused', 'handoff_does_not_match');
  return Object.freeze({
    schema: 'dsi.verification-handoff.v1', repo: report.repo, base_sha: report.base_sha, task_id: task.id, candidate_digest: report.candidate_digest, expected_verdict_digest: report.verdict_digest,
    inputs: { task: digest(task), plan: digest(plan), runner: toolPin.digest }, missing: report.missing, qualified: false,
  });
}
