// The way an implementation agent reaches the runner: every execution is
// authorized and redeemed at the broker, runs under the writer's lease, stops
// when either is withdrawn, and its output is accepted only while the fencing
// token is still current.
import { randomBytes } from 'node:crypto';
import { digest } from '../lib/canonical.mjs';
import { IsolationError } from './host.mjs';
import { resolveLimits } from './runner.mjs';

const must = (d) => { if (d.decision !== 'allow') throw new IsolationError('broker_denied', d.code); return d; };

/**
 * One metered execution: authorize, redeem, run, settle. `path` is the policy
 * workspace ("worktree/" with a lease, "verification-root/" without one).
 */
export async function authorizedRun({ broker, runner, who, ws, path, lease = null, argv, limits: over, now = Date.now, ...options }) {
  const limits = resolveLimits(over); const t = now();
  const utc = (ms) => new Date(ms).toISOString();
  const request = {
    permission: {
      schema: 'dsi.permission.v1', id: `run-${randomBytes(8).toString('hex')}`, actor: who.actor, task_id: who.task_id, purpose: who.purpose,
      operation: 'sandbox_execute', tool: { name: 'sandbox-runner', ...runner.toolPin() }, inputs: [], paths: [path], host: null, max_bytes: 2 * limits.output_bytes,
      budget: { max_steps: 1, max_wall_ms: limits.wall_ms, max_tokens: 0, max_files: 0, max_changed_lines: 0 }, approval_digest: null, requested_at: utc(t), expires_at: utc(t + limits.wall_ms + 30_000),
    },
    session: who.session, lease, approval: null,
  };
  const { grant } = must(broker.authorize(request));
  must(broker.redeem(grant.grant_id, request));
  let result = null;
  try {
    result = await runner.run(ws, argv, { ...options, limits, check: () => broker.check(grant.grant_id, now()) });
    return result;
  } finally {
    const u = result?.usage;
    // Without a measurement the whole reservation is charged.
    broker.settle(grant.grant_id, { calls: 1, bytes: u ? u.output_bytes : request.permission.max_bytes, tokens: 0, wall_ms: u ? u.wall_ms : limits.wall_ms });
  }
}

/** who: { session, actor: { id, role, kind }, task_id, purpose } of an open writer session. */
export function openLeasedWorktree({ broker, runner, who, repo, sha, worktree_id, ttl_ms, now = Date.now }) {
  const { lease } = must(broker.acquireLease({ session: who.session, worktree_id, base_sha: sha, ttl_ms }));
  const hold = { session: who.session, worktree_id, fencing_token: lease.fencing_token };
  let ws;
  try { ws = runner.createWorkspace({ repo, sha }); } catch (e) { broker.releaseLease(hold); throw e; }
  let open = true;
  const requireOpen = () => { if (!open) throw new IsolationError('worktree_closed'); };
  const end = () => { open = false; runner.destroy(ws); return broker.releaseLease(hold).code; };
  return {
    lease,
    /** Limits as for Runner.run. Throws IsolationError('broker_denied') when refused. */
    async execute(argv, { limits, env, cwd, signal } = {}) {
      requireOpen();
      return authorizedRun({ broker, runner, who, ws, path: 'worktree/', lease: { worktree_id, fencing_token: lease.fencing_token }, argv, limits, env, cwd, signal, now });
    },
    /** Screens the work directory and hands it over. Always destroys it. */
    finish(opts) {
      requireOpen();
      try {
        const files = runner.harvest(ws, opts);
        return must(broker.acceptOutput(hold, () => ({ base_sha: sha, files, files_digest: digest(files), fencing_token: lease.fencing_token }))).accepted;
      } finally { end(); }
    },
    abandon() { if (open) return end(); return null; },
  };
}
