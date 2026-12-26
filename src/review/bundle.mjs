// The handoff to a person: a deterministic draft pull request with its
// evidence. It is ready only when a registered verifier signed a complete
// pass for exactly these bytes. Building one makes no network call.
import { problems, utcMillis } from '../contracts/index.mjs';
import { digest } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { redact } from '../../policy/capabilities/redaction.mjs';
import { candidateDigest } from './candidate.mjs';
import { receiptProblem, verdictDigest } from './receipt.mjs';
import { REQUIRED_REVIEWS } from './verify.mjs';

export const RECEIPT_MAX_AGE_MS = 86_400_000;
export const REQUIRED_CHECKS = Object.freeze(['candidate.applies', 'scope.write', 'scope.protected', 'dependencies.unchanged', 'tests.integrity', 'redaction.scan', 'holdout.isolation', 'security.rules', ...Object.keys(REQUIRED_REVIEWS)]);
const TEXTS = { title: 120, rationale: 4000, reproduction: 4000, rollback: 2000 };

/** Free text from an agent: refuse secrets, stop mentions, closing keywords, HTML and markup that hides content. */
function prose(name, value) {
  if (typeof value !== 'string' || !value.trim() || value.length > TEXTS[name]) throw new DsiError('usage', 'bundle_text_invalid', name);
  if (redact(value).findings.length) throw new DsiError('refused', 'bundle_text_sensitive', name);
  if (/[^\n\x20-\x7e]/.test(value) || (name === 'title' && value.includes('\n'))) throw new DsiError('usage', 'bundle_text_invalid', name);
  return value.trim().replaceAll('<', '&lt;').replace(/@(?=[A-Za-z0-9])/g, '@ ').replace(/\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(:?\s+)(?=#|https?:|[\w.-]+\/[\w.-]+#)/gi, '$1$2issue ').replace(/^(#{1,6})\s/gm, '\\$1 ');
}

/** Codes that keep this evidence from being submitted; empty when complete. */
export function blockers({ task, candidate, envelope, verifiers, target, now }) {
  const out = new Set(); const subject = candidateDigest(candidate);
  if (problems('task', task).length) return ['task_malformed'];
  const why = receiptProblem(envelope, verifiers);
  if (why) return [why];
  const r = envelope.receipt; const by = new Map(r.checks.map((c) => [c.id, c]));
  if (r.subject.kind !== 'patch' || r.subject.digest !== subject) out.add('receipt_for_another_patch');
  if (r.task_id !== task.id || !r.input_digests.includes(digest(task))) out.add('receipt_for_another_task');
  if (r.repo !== target.repo || candidate.repo !== target.repo || task.target.repo !== target.repo) out.add('wrong_repository');
  if (r.base_sha !== candidate.base_sha || task.target.base_sha !== candidate.base_sha) out.add('wrong_base');
  if (!r.independent || r.author.id === r.verifier.id) out.add('not_independent');
  if (r.result !== 'passed') out.add(`verification_${r.result}`);
  for (const id of REQUIRED_CHECKS) if (by.get(id)?.outcome !== 'passed' || !by.get(id).required) out.add(`check_${id.replace('.', '_')}`);
  // An optional case may fail to run, but the person must see a complete record first.
  if (r.checks.some((c) => c.outcome !== 'passed')) out.add('checks_not_all_passed');
  if (!r.checks.some((c) => c.id.startsWith('case.') && c.required)) out.add('no_regression_case');
  const age = now - utcMillis(r.finished_at);
  if (age < 0 || age > RECEIPT_MAX_AGE_MS) out.add('receipt_not_current');
  return [...out].sort();
}

/**
 * parts: { task, candidate, envelope, risks, title, rationale, reproduction, rollback, target: { repo, base_branch } }
 * withdrawn(name): whether the authority has withdrawn somebody. Without it the bundle is a preview: both ways to submit
 * always ask the broker.
 * The body depends only on `parts`, so two people get the same bundle digest.
 */
export function buildBundle(parts, { verifiers, now, withdrawn = () => false }) {
  if (!Number.isFinite(now)) throw new DsiError('usage', 'time_required');
  const { task, candidate, envelope, risks, target } = parts;
  if (!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$/.test(target?.base_branch ?? '') || target.base_branch.includes('..')) throw new DsiError('usage', 'bundle_target_invalid');
  const blocked = blockers({ task, candidate, envelope, verifiers, target, now });
  // Asked again here: somebody can leave between the verification and the submission.
  if (blocked[0] !== 'receipt_malformed' && envelope?.receipt && [envelope.receipt.verifier.id, envelope.receipt.author.id].some((id) => withdrawn(id, (Object.hasOwn(verifiers, id) ? verifiers[id].key_id : null) ?? null))) blocked.push('identity_withdrawn');
  // The verifier recorded which risks it found; a shorter list is not accepted.
  if (!Array.isArray(risks) || (!blocked.length && !envelope.receipt.output_digests.includes(digest(risks)))) blocked.push('risks_do_not_match_receipt');
  const text = Object.fromEntries(Object.keys(TEXTS).map((k) => [k, prose(k, parts[k])]));
  const subject = candidateDigest(candidate); const r = blocked[0] === 'receipt_malformed' ? null : envelope?.receipt ?? null;
  const body = [
    '## Change', text.rationale,
    '## Files', candidate.files.map((f) => `- \`${f.path}\`${f.content === null ? ' (deleted)' : f.mode === '100755' ? ' (executable)' : ''}`).join('\n'),
    '## Reproduction', text.reproduction,
    '## Evidence', [
      `- Base: \`${candidate.base_sha}\``, `- Patch digest: \`${subject}\``,
      ...(r ? [`- Receipt: \`${digest(envelope)}\``, `- Verdict digest: \`${verdictDigest(r)}\``, `- Checks: ${r.counts.passed} passed, ${r.counts.failed} failed, ${r.counts.skipped} skipped, ${r.counts.not_run} not run`,
        `- Author: \`${r.author.id}\`. Verifier: \`${r.verifier.id}\``] : ['- No valid receipt']),
    ].join('\n'),
    '## Open risks', [...(Array.isArray(risks) ? risks : []).map((x) => `- \`${x.path}\`: ${String(x.code).replaceAll('_', ' ')}`), ...(r?.limitations ?? []).map((l) => `- ${l}`)].join('\n') || '- None recorded',
    '## Rollback', text.rollback,
    '---', 'Draft prepared by DSI. A person must review it. It approves nothing.',
  ].join('\n\n');
  const content = {
    schema: 'dsi.pr-bundle.v1', repo: target.repo, base_branch: target.base_branch, base_sha: candidate.base_sha, head_branch: `dsi/${task.id.replace(/[^A-Za-z0-9.-]/g, '-')}/${subject.slice(0, 12)}`,
    draft: true, title: text.title, body, candidate_digest: subject, receipt_digest: envelope ? digest(envelope) : null,
  };
  return Object.freeze({ ...content, bundle_digest: digest(content), ready: blocked.length === 0, blockers: blocked });
}
