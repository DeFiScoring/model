// A synthetic repository with one bug, its fix, and the people around it.
// All keys are made per run. The stub runner returns canned results: tests
// that use it show the verdict logic, not isolation.
import { generateKeyPairSync } from 'node:crypto';
import { signDecision } from '../../../policy/capabilities/approval.mjs';
import { Broker, requestBinding } from '../../../policy/capabilities/broker.mjs';
import { candidateDigest, makeCandidate } from '../../../src/review/candidate.mjs';
import { verifyCandidate } from '../../../src/review/verify.mjs';
import { harness, SUBMITTER, TOOLS } from '../../capabilities/fixtures/broker-harness.mjs';
import { syntheticRepo } from '../../isolation/fixtures/jail-harness.mjs';

export const REPO = 'synthetic-owner/synthetic-repo';
export const BUG = 'export const clamp = (x, lo, hi) => Math.min(x, hi);\n';
export const FIX = 'export const clamp = (x, lo, hi) => Math.max(lo, Math.min(x, hi));\n';
export const BASE_TEST = "import assert from 'node:assert/strict';\nimport { test } from 'node:test';\nimport { clamp } from '../src/clamp.mjs';\ntest('upper bound', () => { assert.equal(clamp(9, 0, 5), 5); });\n";
const CANARY = 'synthetic-holdout-marker-4f1d';
const driver = (cases) => `// ${CANARY}\nimport { clamp } from '../src/clamp.mjs';\nconsole.log(JSON.stringify(${JSON.stringify(cases)}.map((a) => clamp(...a))));\n`;
export const PLAN = {
  id: 'plan.clamp', canary: CANARY, repeats: 2,
  files: [{ path: '.dsi-verify/low.mjs', content: driver([[-3, 0, 5], [-1, 2, 4]]) }, { path: '.dsi-verify/high.mjs', content: driver([[9, 0, 5], [3, 0, 5]]) }],
  cases: [
    { id: 'low', kind: 'regression', argv: ['/usr/bin/node', '/work/.dsi-verify/low.mjs'], required: true, expect: { exit_code: 0, stdout: '[0,2]\n' } },
    { id: 'high', kind: 'preserve', argv: ['/usr/bin/node', '/work/.dsi-verify/high.mjs'], required: true, expect: { exit_code: 0, stdout: '[5,3]\n' } },
  ],
};
export const fix = (content = FIX, more = []) => [{ path: 'src/clamp.mjs', mode: '100644', content }, ...more];

const completed = (stdout, exit_code = 0) => ({ status: 'completed', exit_code, stdout, stderr: '', usage: { output_bytes: stdout.length, wall_ms: 1 } });
/** answers(caseName, onBase, n) returns { stdout, exit_code } or a whole result. */
export function stubRunner(answers = (name, onBase) => ({ stdout: name === 'high' ? '[5,3]\n' : onBase ? '[-3,-1]\n' : '[0,2]\n' })) {
  const seen = { runs: 0, spaces: 0, destroyed: 0 };
  return {
    seen, toolPin: () => ({ version: '1', digest: '7'.repeat(64) }),
    createWorkspace: ({ overlay }) => { seen.spaces += 1; return { onBase: !overlay.some((f) => f.path.startsWith('src/')) }; },
    destroy: () => { seen.destroyed += 1; },
    run: async (ws, argv, { readOnlyWork }) => {
      if (readOnlyWork !== true) throw new Error('candidate_must_be_read_only');
      const name = /(\w+)\.mjs$/.exec(argv.at(-1))[1]; const a = answers(name, ws.onBase, seen.runs++);
      return a.status ? a : completed(a.stdout, a.exit_code);
    },
  };
}

/** Everybody here has one name. */
export const registered = (id) => id.toLowerCase();

export function reviewHarness(t, { runner = stubRunner(), files = {}, start } = {}) {
  const h = harness(t, start ? { start } : {});
  const broker = new Broker({ authority: h.authority, principals: h.principals, tools: { ...TOOLS, 'sandbox-runner': runner.toolPin() } });
  const { repo: repoDir, shas, git } = syntheticRepo(t, [{ 'src/clamp.mjs': BUG, 'test/clamp.test.mjs': BASE_TEST, 'package.json': '{"name":"synthetic"}\n', 'docs/a.md': 'a\n', ...files }]);
  const actor = (id, role, kind = 'model') => ({ id, role, kind });
  const key = () => { const k = generateKeyPairSync('ed25519'); return { privateKey: k.privateKey, public_key: k.publicKey.export({ type: 'spki', format: 'pem' }) }; };
  const keys = { verifier: key(), code: key(), security: key(), stranger: key() };
  const author = actor('agent-a', 'python-ml-engineer');
  const task = {
    schema: 'dsi.task.v1', id: 'task-1', parent: null, title: 'Fix clamp', goal: 'Respect the lower bound', profile: 'python-ml-engineer', mode: 'write', state: 'scoped',
    target: { repo: REPO, base_sha: shas[0] }, scope: { read: ['src/', 'test/'], write: ['src/', 'test/', 'package.json', '.github/', 'docs/a.md'], exclude: ['src/private/'] }, depends_on: [], evidence_ids: [], missing_evidence: [],
    budget: { max_steps: 10, max_wall_ms: 60000, max_tokens: 0, max_files: 5, max_changed_lines: 100 }, lease: null, checkpoint: null, terminal_reason: null, created_at: h.utc(h.clock.t), updated_at: h.utc(h.clock.t),
  };
  const candidate = (list = fix(), over = {}) => makeCandidate({ repo: REPO, base_sha: shas[0], files: list, ...over });
  const reviewers = {
    'reviewer-code': { role: 'independent-code-reviewer', kind: 'human', public_key: keys.code.public_key },
    'reviewer-security': { role: 'security-reviewer', kind: 'human', public_key: keys.security.public_key },
  };
  const review = (kind, c, over = {}, k = keys[kind].privateKey, epoch = h.authority.meta().epoch) => signDecision({
    schema: 'dsi.decision.v1', id: `review.${kind}`, kind: 'review', subject: { kind: 'patch', digest: candidateDigest(c) }, outcome: 'allow', reason: 'reviewed',
    decided_by: { id: `reviewer-${kind}`, role: kind === 'code' ? 'independent-code-reviewer' : 'security-reviewer', kind: 'human' }, policy_digest: null, evidence_ids: [], decided_at: h.utc(h.clock.t), expires_at: h.utc(h.clock.t + 3_600_000), ...over,
  }, epoch, k);
  const reviewsFor = (c) => ({ 'review.code': review('code', c), 'review.security': review('security', c) });
  let session = null;
  const verifierWho = () => { session ??= h.open('independent-code-reviewer', { actor: 'agent-b' }); return { session: session.session, actor: actor('agent-b', 'independent-code-reviewer'), task_id: 'task-1', purpose: 'review' }; };
  const verify = (c = candidate(), over = {}) => verifyCandidate({
    task, candidate: c, author, plan: PLAN, repoDir, broker, epoch: h.authority.meta().epoch, runner, who: over.who ?? verifierWho(), reviews: reviewsFor(c), reviewers, identityOf: registered, privateKey: keys.verifier.privateKey, now: () => h.clock.t, ...over,
  });
  const verifiers = { 'agent-b': { role: 'independent-code-reviewer', kind: 'model', public_key: keys.verifier.public_key } };
  const outcome = (r, id) => r.envelope.receipt.checks.find((c) => c.id === id)?.outcome;
  const parts = (c, r, over = {}) => ({ task, candidate: c, envelope: r.envelope, risks: r.risks, title: 'Respect the lower bound in clamp', rationale: 'clamp ignored lo.', reproduction: 'Run the clamp tests.', rollback: 'Revert the commit.', target: { repo: REPO, base_branch: 'main' }, ...over });
  /** A submitter that wrote and verified nothing in this task. */
  const submitter = (id = 'agent-c') => {
    h.principals[id] ??= { kind: 'model', roles: [SUBMITTER] };
    const b = new Broker({ authority: h.authority, principals: h.principals, tools: TOOLS });
    const s = b.openSession({ actor: id, role: SUBMITTER, purpose: 'submit', task_id: 'task-1', ttl_ms: 600_000 });
    return { broker: b, session: s.session, code: s.code, who: { actor: actor(id, SUBMITTER), task_id: 'task-1', purpose: 'submit' } };
  };
  const approvePermission = (p, over = {}) => signDecision(h.decision({ kind: 'permission', digest: requestBinding(p) }, over), h.authority.meta().epoch, h.owner.privateKey);
  return { ...h, broker, withdrawn: (...a) => broker.withdrawn(...a), repoDir, sha: shas[0], git, keys, actor, author, task, candidate, reviewers, review, reviewsFor, verifierWho, verify, verifiers, outcome, parts, submitter, approvePermission, runner };
}
