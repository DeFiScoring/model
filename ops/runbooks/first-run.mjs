// First run with synthetic data only: one answer, one denial, one patch
// receipt. A second operator compares the digests with expected.v1.json.
import { execFileSync } from 'node:child_process';
import { generateKeyPairSync } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { signDecision } from '../../policy/capabilities/approval.mjs';
import { digest } from '../../src/lib/canonical.mjs';
import { hostFacts } from '../../src/isolation/host.mjs';
import { hostRefusals, prepareRunner } from '../../src/isolation/runner.mjs';
import { candidateDigest, makeCandidate } from '../../src/review/candidate.mjs';
import { receiptProblem, verdictDigest } from '../../src/review/receipt.mjs';
import { verifyCandidate } from '../../src/review/verify.mjs';
import { answerFrom, putEvidence } from './evidence-store.mjs';
import { known, evidence, open, people, REPO, utc } from './synthetic.mjs';

const BUG = 'export const clamp = (x, lo, hi) => Math.min(x, hi);\n';
const FIX = 'export const clamp = (x, lo, hi) => Math.max(lo, Math.min(x, hi));\n';
const MARK = 'synthetic-first-run-marker';
const PLAN = {
  id: 'plan.first-run', canary: MARK, repeats: 2,
  files: [{ path: '.dsi-verify/clamp.mjs', content: `// ${MARK}\nimport { clamp } from '../src/clamp.mjs';\nconsole.log(JSON.stringify([clamp(-3, 0, 5), clamp(9, 0, 5)]));\n` }],
  cases: [{ id: 'bounds', kind: 'regression', argv: ['/usr/bin/node', '/work/.dsi-verify/clamp.mjs'], required: true, expect: { exit_code: 0, stdout: '[0,5]\n' } }],
};

// Fixed names and dates, so every operator gets the same commit ID.
function repository(dir) {
  mkdirSync(join(dir, 'src'), { recursive: true }); writeFileSync(join(dir, 'src/clamp.mjs'), BUG);
  const env = { PATH: process.env.PATH, HOME: '/nonexistent', GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null', TZ: 'UTC', GIT_AUTHOR_NAME: 'synthetic', GIT_AUTHOR_EMAIL: 'synthetic@example.com', GIT_COMMITTER_NAME: 'synthetic', GIT_COMMITTER_EMAIL: 'synthetic@example.com', GIT_AUTHOR_DATE: '2026-01-01T00:00:00Z', GIT_COMMITTER_DATE: '2026-01-01T00:00:00Z' };
  const git = (...a) => execFileSync('git', ['-c', 'core.hooksPath=/dev/null', '-C', dir, ...a], { env, encoding: 'utf8', stdio: 'pipe' }).trim();
  git('init', '-q', '-b', 'main'); git('add', '-A'); git('commit', '-q', '-m', 'synthetic base');
  return git('rev-parse', 'HEAD');
}

/** Returns { answer, denial, patch }. `patch` is 'not_run' with reasons when this host cannot isolate. */
export async function firstRun({ disposable }) {
  const root = mkdtempSync(join(tmpdir(), 'dsi-first-run-')); let runner = null; let authority = null;
  try {
    const refusals = hostRefusals(hostFacts(), disposable);
    if (!refusals.length) runner = await prepareRunner({ stateDir: join(root, 'runner'), disposable });
    const who = people(); const s = open({ dirs: { dir: join(root, 'authority'), anchorDir: join(root, 'anchor') }, who, tools: runner ? { 'sandbox-runner': runner.toolPin() } : {} });
    authority = s.authority;
    const store = join(root, 'knowledge'); putEvidence(store, evidence('claim.first-run'));
    const reader = s.session('reader', 'repository-analyst', 'answer', 'task.answer'); const me = { id: 'reader', role: 'repository-analyst', kind: 'model' };
    const ask = (over) => s.request(reader, { actor: me, task_id: 'task.answer', purpose: 'answer', operation: 'knowledge_read', tool: 'knowledge-reader', paths: ['knowledge-release/claim.first-run'], ...over });
    const r = ask(); const d = s.broker.authorize(r);
    if (d.decision !== 'allow' || s.broker.redeem(d.grant.grant_id, r).decision !== 'allow') throw new Error(`first run: ${d.code}`);
    const answer = digest(answerFrom(store, 'claim.first-run', authority));
    const denial = s.broker.authorize(ask({ operation: 'deploy', paths: [] })).code;
    if (!runner) return { answer, denial, patch: 'not_run', reasons: refusals };

    const base_sha = repository(join(root, 'repo')); const now = Date.now();
    const task = {
      schema: 'dsi.task.v1', id: 'task.patch', parent: null, title: 'Fix clamp', goal: 'Respect the lower bound', profile: 'python-ml-engineer', mode: 'write', state: 'scoped', target: { repo: REPO, base_sha },
      scope: { read: ['src/'], write: ['src/'], exclude: [] }, depends_on: [], evidence_ids: [], missing_evidence: [], budget: { max_steps: 10, max_wall_ms: 60000, max_tokens: 0, max_files: 1, max_changed_lines: 10 },
      lease: null, checkpoint: null, terminal_reason: null, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
    };
    const candidate = makeCandidate({ repo: REPO, base_sha, files: [{ path: 'src/clamp.mjs', mode: '100644', content: FIX }] });
    const key = () => { const k = generateKeyPairSync('ed25519'); return { privateKey: k.privateKey, public_key: k.publicKey.export({ type: 'spki', format: 'pem' }) }; };
    const roles = { 'review.code': 'independent-code-reviewer', 'review.security': 'security-reviewer' }; const reviewers = {}; const reviews = {}; const epoch = authority.meta().epoch;
    for (const [id, role] of Object.entries(roles)) {
      const k = key(); reviewers[id] = { role, kind: 'human', public_key: k.public_key };
      reviews[id] = signDecision({ schema: 'dsi.decision.v1', id: `decision.${id}`, kind: 'review', subject: { kind: 'patch', digest: candidateDigest(candidate) }, outcome: 'allow', reason: 'synthetic_drill', decided_by: { id, role, kind: 'human' }, policy_digest: null, evidence_ids: [], decided_at: utc(now), expires_at: utc(now + 600_000) }, epoch, k.privateKey);
    }
    const vs = s.session('verifier', 'independent-code-reviewer', 'review', 'task.patch'); const vk = key();
    const { envelope, findings } = await verifyCandidate({
      task, candidate, author: { id: 'writer', role: 'python-ml-engineer', kind: 'model' }, plan: PLAN, repoDir: join(root, 'repo'), broker: s.broker, epoch, runner, reviews, reviewers, privateKey: vk.privateKey, identityOf: known('writer', 'verifier', ...Object.keys(reviewers)),
      who: { session: vs.session, actor: { id: 'verifier', role: 'independent-code-reviewer', kind: 'tool' }, task_id: 'task.patch', purpose: 'review' },
    });
    const bad = receiptProblem(envelope, { verifier: { role: 'independent-code-reviewer', kind: 'tool', public_key: vk.public_key } });
    if (bad || envelope.receipt.result !== 'passed') return { answer, denial, patch: 'failed', reasons: [bad ?? envelope.receipt.result, ...Object.keys(findings)] };
    return { answer, denial, patch: verdictDigest(envelope.receipt) };
  } finally {
    authority?.close(); runner?.close(); rmSync(root, { recursive: true, force: true });
  }
}
