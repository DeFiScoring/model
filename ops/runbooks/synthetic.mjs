// Synthetic people, records and requests for the first run and the drills.
// Keys are made per run. Nothing here is real, and nothing here is a default.
import { execFileSync } from 'node:child_process';
import { generateKeyPairSync } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { createAuthority } from '../../policy/capabilities/authority.mjs';
import { signDecision } from '../../policy/capabilities/approval.mjs';
import { Broker, requestBinding } from '../../policy/capabilities/broker.mjs';
import { digest, sha256 } from '../../src/lib/canonical.mjs';

export const REPO = 'synthetic-owner/synthetic-repo';
const pin = (name) => ({ version: '1.0.0', digest: digest(`synthetic-tool:${name}`) });
const TOOLS = Object.fromEntries(['knowledge-reader', 'repo-reader', 'pr-submitter', 'worktree-editor'].map((n) => [n, pin(n)]));
export const utc = (ms) => new Date(ms).toISOString();

export function people() {
  const k = generateKeyPairSync('ed25519');
  return {
    ownerKey: k.privateKey,
    principals: {
      reader: { kind: 'model', roles: ['repository-analyst'] }, writer: { kind: 'model', roles: ['python-ml-engineer'] }, verifier: { kind: 'tool', roles: ['independent-code-reviewer'] }, editor: { kind: 'model', roles: ['pr-submitter'] },
      owner: { kind: 'human', approves: ['pr_submit', 'authority_resume'], public_key: k.publicKey.export({ type: 'spki', format: 'pem' }) },
    },
  };
}

/** The registry of a drill: everybody here has one name, and nobody else is known. */
export const known = (...ids) => (id) => (ids.includes(id) ? id : null);

export function open({ dirs, who = people(), tools = {}, now = Date.now, create = createAuthority }) {
  const authority = create({ ...dirs, now });
  const broker = new Broker({ authority, principals: who.principals, tools: { ...TOOLS, ...tools } });
  const session = (actor, role, purpose, task_id) => broker.openSession({ actor, role, purpose, task_id, ttl_ms: 3_600_000 });
  const request = (s, p) => ({
    permission: {
      schema: 'dsi.permission.v1', id: 'request.synthetic', inputs: [], paths: [], host: null, max_bytes: 100_000, budget: { max_steps: 1, max_wall_ms: 1000, max_tokens: 0, max_files: 0, max_changed_lines: 0 },
      approval_digest: null, requested_at: utc(now()), expires_at: utc(now() + 60_000), ...p, tool: { name: p.tool, ...TOOLS[p.tool] },
    },
    session: s.session, lease: null, approval: null,
  });
  const human = (subject, id, ms = 600_000) => signDecision({
    schema: 'dsi.decision.v1', id, kind: 'human-approval', subject, outcome: 'allow', reason: 'synthetic_drill', decided_by: { id: 'owner', role: 'human-owner', kind: 'human' },
    policy_digest: broker.policyDigest, evidence_ids: [], decided_at: utc(now()), expires_at: utc(now() + ms),
  }, authority.meta().epoch, who.ownerKey);
  return { authority, broker, who, session, request, human, approve: (p, id) => human({ kind: 'permission', digest: requestBinding(p) }, id), resume: (id = 'approval.resume') => broker.resume(human(broker.resumeBinding().subject, id, 60_000)) };
}

export const evidence = (id, over = {}) => {
  const summary = over.summary ?? `Synthetic statement ${id}.`;
  return {
    schema: 'dsi.evidence.v1', id, kind: 'research', trust: 'reviewed', admission: 'admitted', classification: 'internal', summary, content_digest: sha256(summary),
    citations: [{ schema: 'dsi.citation.v1', kind: 'git', repo: REPO, commit: 'a'.repeat(40), path: 'docs/synthetic.md', start_line: 1, end_line: 1, start_byte: 0, end_byte: 10, blob: 'b'.repeat(40), span_sha256: sha256(id) }],
    produced_by: { id: 'owner', role: 'human-owner', kind: 'human' }, produced_at: '2026-01-01T00:00:00Z', parents: [], ...over,
  };
};

/** A repository with one commit. files: { [path]: content } */
export function repository(root, files = { 'a.txt': 'a\n' }) {
  const repo = join(root, 'repo'); for (const [p, text] of Object.entries(files)) { mkdirSync(dirname(join(repo, p)), { recursive: true }); writeFileSync(join(repo, p), text); }
  const git = (...a) => execFileSync('git', ['-c', 'user.name=synthetic', '-c', 'user.email=synthetic@example.com', '-c', 'commit.gpgsign=false', '-C', repo, ...a], { encoding: 'utf8', stdio: 'pipe' }).trim();
  git('init', '-q', '-b', 'main'); git('add', '-A'); git('commit', '-q', '-m', 'synthetic');
  return { repo, sha: git('rev-parse', 'HEAD') };
}
