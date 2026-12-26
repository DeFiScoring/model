// Submission of a ready bundle, behind one human approval for exactly that
// bundle. Only the in-memory mock is accepted: this module has no code that
// reaches GitHub, and the policy keeps that destination disabled.
import { canonical } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { buildBundle } from './bundle.mjs';
import { MockGitHub } from './mock-github.mjs';
import { registry } from './verify.mjs';

const stop = (kind, code, detail) => { throw new DsiError(kind, code, detail); };
const same = (pull, b) => pull.bundle_digest === b.bundle_digest && pull.title === b.title && pull.body === b.body && pull.base_sha === b.base_sha && pull.base === b.base_branch && canonical(pull.files) === canonical(b.files);

/** The permission a person signs. It names the bundle by digest. */
export function submissionPermission({ bundle, who, tool, id, requested_at, expires_at, approval_digest = null }) {
  return {
    schema: 'dsi.permission.v1', id, actor: who.actor, task_id: who.task_id, purpose: who.purpose, operation: 'pr_submit', tool, paths: [], host: 'github-mock',
    inputs: [{ digest: bundle.bundle_digest, classification: 'public', bytes: Buffer.byteLength(bundle.body) }], max_bytes: 1_048_576,
    budget: { max_steps: 1, max_wall_ms: 30_000, max_tokens: 0, max_files: 0, max_changed_lines: 0 }, approval_digest, requested_at, expires_at,
  };
}

/**
 * The bundle is built again from its parts, so an edited one never gets here.
 * Returns { status: 'submitted'|'already_submitted'|'reconciled', number }.
 * identityOf: the registered identity behind a name, or null. Without it only names are compared here. The caller in
 * test/integration/stack does not pass it yet, so it is not required.
 * After a lost reply it looks once for the pull request and never sends twice.
 */
export async function submitDraft({ parts, bundle_digest, verifiers, transport, broker, permission, session, approval, identityOf = null, now }) {
  if (!(transport instanceof MockGitHub) || transport.kind !== 'mock') stop('refused', 'live_transport_disabled');
  const bundle = buildBundle(parts, { verifiers, now, withdrawn: (id, key) => broker.withdrawn(id, key) });
  if (bundle.bundle_digest !== bundle_digest) stop('drift', 'bundle_changed');
  if (!bundle.ready) stop('refused', 'bundle_not_ready', bundle.blockers.join(','));
  if (permission.operation !== 'pr_submit' || permission.inputs.length !== 1 || permission.inputs[0].digest !== bundle.bundle_digest) stop('refused', 'permission_for_another_bundle');
  const { author, verifier } = parts.envelope.receipt;
  if ([author.id, verifier.id].includes(permission.actor.id)) stop('refused', 'submitter_not_independent');
  if (identityOf !== null) {
    const identity = registry(identityOf); const [me, ...others] = [permission.actor.id, author.id, verifier.id].map(identity);
    if (!me || others.includes(null)) stop('refused', 'identity_not_registered');
    if (others.includes(me)) stop('refused', 'submitter_not_independent');
  }
  const mine = { ...bundle, files: parts.candidate.files };
  const existing = async () => {
    const found = await transport.findByHead(bundle.repo, bundle.head_branch);
    if (found.length && (found.length > 1 || !same(found[0], mine))) stop('refused', 'head_branch_in_use');
    return found[0] ?? null;
  };
  const before = await existing();
  if (before) return { status: 'already_submitted', number: before.number };
  if (await transport.branchHead(bundle.repo, bundle.base_branch) !== bundle.base_sha) stop('drift', 'base_moved');

  const request = { permission, session, lease: null, approval };
  const d = broker.authorize(request);
  if (d.decision !== 'allow') stop('refused', 'broker_denied', d.code);
  const r = broker.redeem(d.grant.grant_id, request);
  if (r.decision !== 'allow') stop('refused', 'broker_denied', r.code);
  try {
    const pull = await transport.createDraft({ repo: bundle.repo, base: bundle.base_branch, base_sha: bundle.base_sha, head: bundle.head_branch, draft: true, title: bundle.title, body: bundle.body, bundle_digest: bundle.bundle_digest, files: parts.candidate.files });
    return { status: 'submitted', number: pull.number };
  } catch {
    let found;
    try { found = await existing(); } catch (e) { if (e instanceof DsiError) throw e; stop('unavailable', 'submission_outcome_unknown'); }
    if (found) return { status: 'reconciled', number: found.number };
    // The approval is spent. A person looks at it and signs again.
    return stop('failed', 'submission_failed');
  } finally {
    broker.settle(d.grant.grant_id, { calls: 1, bytes: Buffer.byteLength(bundle.body), tokens: 0, wall_ms: 0 });
  }
}
