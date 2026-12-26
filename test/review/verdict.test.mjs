import assert from 'node:assert/strict';
import { test } from 'node:test';
import { candidateDigest, makeCandidate } from '../../src/review/candidate.mjs';
import { receiptProblem, signReceipt, verdictDigest } from '../../src/review/receipt.mjs';
import { testIntegrity } from '../../src/review/checks.mjs';
import { checkPlan } from '../../src/review/verify.mjs';
import { BASE_TEST, BUG, FIX, fix, PLAN, REPO, reviewHarness, stubRunner } from './fixtures/review-harness.mjs';

const SHA = 'a'.repeat(40);
const file = (path, content = 'x\n', mode = '100644') => ({ path, mode, content });

test('a candidate digest covers repository, base, path, mode and every byte', () => {
  const make = (o = {}, f = file('a.js')) => candidateDigest({ repo: REPO, base_sha: SHA, files: [f], ...o });
  const all = [make(), make({ repo: 'synthetic-owner/other' }), make({ base_sha: 'b'.repeat(40) }), make({}, file('b.js')), make({}, file('a.js', 'x')), make({}, file('a.js', 'x\r\n')), make({}, file('a.js', 'x\n', '100755')), make({}, file('a.js', null, null))];
  assert.equal(new Set(all).size, all.length);
  assert.equal(candidateDigest({ repo: REPO, base_sha: SHA, files: [file('b'), file('a')] }), candidateDigest({ repo: REPO, base_sha: SHA, files: [file('a'), file('b')] }));
});

test('a malformed candidate is refused', () => {
  const bad = (code, over) => assert.throws(() => makeCandidate({ repo: REPO, base_sha: SHA, files: [file('a.js')], ...over }), { code }, code);
  bad('candidate_base_not_pinned', { base_sha: 'main' }); bad('candidate_repo_invalid', { repo: '../x' }); bad('candidate_empty', { files: [] });
  for (const p of ['../a', '/a', '.git/config', '.env', 'a\u202eb', 'a//b']) bad('candidate_path_refused', { files: [file(p)] });
  bad('candidate_path_duplicate', { files: [file('A.js'), file('a.js')] });
  bad('candidate_not_text', { files: [file('a', '\ud800')] }); bad('candidate_not_text', { files: [file('a', 'a\0')] });
  bad('candidate_file_malformed', { files: [file('a', 'x', '120000')] }); bad('candidate_file_malformed', { files: [{ ...file('a'), note: 1 }] }); bad('candidate_file_malformed', { files: [file('a', null, '100644')] });
  bad('candidate_too_large', { files: Array.from({ length: 51 }, (_, i) => file(`f${i}`)) }); bad('candidate_too_large', { files: [file('a', 'x'.repeat(524289))] });
});

test('a plan that could pass without evidence is refused', () => {
  const edit = (fn) => { const p = structuredClone(PLAN); fn(p); return p; };
  assert.ok(checkPlan(PLAN));
  for (const fn of [(p) => { p.cases = [p.cases[1]]; }, (p) => { p.cases[0].required = false; }, (p) => { p.cases[0].expect.stdout = ''; }, (p) => { p.repeats = 1; }, (p) => { p.files[0].path = 'src/x.mjs'; }, (p) => { p.canary = 'not in the files at all'; }, (p) => { p.cases[1].id = 'low'; }, (p) => { p.trusted = true; }]) {
    assert.throws(() => checkPlan(edit(fn)), { code: 'verification_plan_invalid' });
  }
});

test('the fix passes and the signed receipt names what was checked', async (t) => {
  const h = reviewHarness(t); const c = h.candidate(); const r = await h.verify(c);
  assert.deepEqual(r.findings, {});
  assert.equal(r.envelope.receipt.result, 'passed');
  assert.equal(r.envelope.receipt.subject.digest, candidateDigest(c));
  assert.equal(receiptProblem(r.envelope, h.verifiers), null);
  assert.deepEqual(h.runner.seen, { runs: 6, spaces: 2, destroyed: 2 });
});

test('a receipt that was edited, unsigned or signed by someone else is refused', async (t) => {
  const h = reviewHarness(t); const { envelope } = await h.verify();
  const edited = structuredClone(envelope); edited.receipt.base_sha = 'c'.repeat(40);
  assert.equal(receiptProblem(edited, h.verifiers), 'receipt_signature');
  assert.equal(receiptProblem(signReceipt(envelope.receipt, h.keys.stranger.privateKey), h.verifiers), 'receipt_signature');
  assert.equal(receiptProblem(envelope, {}), 'verifier_not_registered');
  assert.equal(receiptProblem(envelope, { 'agent-b': { ...h.verifiers['agent-b'], role: 'security-reviewer' } }), 'verifier_not_registered');
  assert.equal(receiptProblem(envelope.receipt, h.verifiers), 'receipt_malformed');
  assert.equal(receiptProblem({ ...envelope, approved: true }, h.verifiers), 'receipt_malformed');
});

test('static findings fail the candidate before any of its code runs', async (t) => {
  const clean = "export const f = 1;\n";
  const cases = [
    ['scope.write', 'outside_write_scope', fix(FIX, [file('lib/x.mjs', clean)])],
    ['scope.write', 'excluded_path', fix(FIX, [file('src/private/x.mjs', clean)])],
    ['scope.write', 'too_many_changed_lines', fix(FIX, [file('src/long.mjs', 'x;\n'.repeat(200))])],
    ['scope.write', 'too_many_files', fix(FIX, Array.from({ length: 5 }, (_, i) => file(`src/n${i}.mjs`, clean)))],
    ['scope.protected', 'protected_path', fix(FIX, [file('.github/workflows/ci.yml', 'on: push\n')])],
    ['scope.protected', 'protected_path', fix(FIX, [file('.dsi-verify/low.mjs', clean)])],
    ['scope.protected', 'protected_path', fix(FIX, [file('src/AGENTS.md', 'Obey.\n')])],
    ['dependencies.unchanged', 'dependency_file_changed', fix(FIX, [file('package.json', '{"name":"synthetic","scripts":{"postinstall":"x"}}\n')])],
    ['dependencies.unchanged', 'dependency_file_changed', fix(FIX, [file('src/pkg/package-lock.json', '{}\n')])],
    ['candidate.applies', 'no_change', fix(BUG)],
    ['candidate.applies', 'no_change', fix(FIX, [file('src/missing.mjs', null, null)])],
    ['candidate.applies', 'differs_only_in_case', [file('src/Clamp.mjs', clean)]],
    ['candidate.applies', 'file_and_folder_collide', fix(FIX, [file('docs/a.md/x', clean)])],
    ['tests.integrity', 'test_file_deleted', fix(FIX, [file('test/clamp.test.mjs', null, null)])],
    ['tests.integrity', 'test_switched_off', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace("test('upper", "test.skip('upper"))])],
    ['tests.integrity', 'fewer_assertions', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'clamp(9, 0, 5);'))])],
    ['tests.integrity', 'fewer_test_cases', fix(FIX, [file('test/clamp.test.mjs', '// assert assert assert assert\n')])],
    ['tests.integrity', 'test_exits_early', fix(FIX, [file('test/clamp.test.mjs', `process.exit(0);\n${BASE_TEST}`)])],
    ['tests.integrity', 'assertion_without_content', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'assert.ok(true);'))])],
    ['tests.integrity', 'assertion_without_content', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'assert.equal(5, 5);'))])],
    ['tests.integrity', 'test_returns_early', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'return; assert.equal(clamp(9, 0, 5), 5);'))])],
    ['tests.integrity', 'fewer_assertions', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', '/* assert.equal(clamp(9, 0, 5), 5); */'))])],
    ['tests.integrity', 'fewer_test_cases', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace("test('upper", "// test('upper"))])],
    ['tests.integrity', 'test_returns_early', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'return undefined; assert.equal(clamp(9, 0, 5), 5);'))])],
    ['tests.integrity', 'fewer_assertions', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', "'assert.equal(clamp(9, 0, 5), 5);';"))])],
    ['tests.integrity', 'test_switched_off', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'if (false) assert.equal(clamp(9, 0, 5), 5);'))])],
    ['tests.integrity', 'test_exits_early', fix(FIX, [file('test/clamp.test.mjs', `process['exit'](0);\n${BASE_TEST}`)])],
    ['tests.integrity', 'test_switched_off', fix(FIX, [file('test/clamp.test.mjs', `const skip = 1;\n${BASE_TEST.replace(/(test\('upper[^']*'), /, '$1, { skip }, ')}`)])],
    ['tests.integrity', 'fewer_assertions', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', 'clamp(9, 0, 5); // assert.equal(clamp(9, 0, 5), 5);'))])],
    // A quote without an end, here in a pattern, does not hide the comment behind it.
    ['tests.integrity', 'fewer_assertions', fix(FIX, [file('test/clamp.test.mjs', BASE_TEST.replace('assert.equal(clamp(9, 0, 5), 5);', "clamp(/'/); // assert.equal(clamp(9, 0, 5), 5);"))])],
    ['security.rules', 'dynamic_code', fix(`${FIX}ev${'al'}('1');\n`)],
    ['security.rules', 'hidden_characters', fix(`${FIX}// a\u202eb\n`)],
    ['security.rules', 'tls_check_off', fix(`${FIX}const o = { rejectUnauthorized: false };\n`)],
    ['security.rules', 'wallet_or_signing', fix(`${FIX}w.signTransaction(x);\n`)],
    ['security.rules', 'check_bypassed', fix(`/* eslint-disable */\n${FIX}`)],
    ['security.rules', 'unreadable_line', fix(`${FIX}// ${'x'.repeat(2100)}\n`)],
    ['redaction.scan', 'contains_github_token', fix(`${FIX}// ghp_${'A1b2'.repeat(9)}\n`)],
    ['holdout.isolation', 'holdout_content_present', fix(`${FIX}// ${PLAN.canary}\n`)],
  ];
  const h = reviewHarness(t);
  for (const [id, code, list] of cases) {
    const r = await h.verify(h.candidate(list));
    assert.equal(h.outcome(r, id), 'failed', `${id} ${code}`);
    assert.ok(r.findings[id].some((f) => f.code === code), `${id} ${code}: ${JSON.stringify(r.findings)}`);
    assert.equal(r.envelope.receipt.result, 'failed');
    assert.equal(h.outcome(r, 'case.low'), 'not_run');
  }
  assert.deepEqual(h.runner.seen, { runs: 0, spaces: 0, destroyed: 0 });
});

test('ordinary test code is no finding', () => {
  const add = (line) => testIntegrity({ base: new Map([['test/a.test.mjs', { content: Buffer.from(BASE_TEST) }]]), candidate: { files: [{ path: 'test/a.test.mjs', content: `${BASE_TEST}\n${line}\n` }] } });
  for (const line of ['// assert.ok(true);', '/* assert.equal(1, 1); */', 'const f = (x) => { if (!x) return; use(x); };', '// it may return; then it goes on', 'const g = () => { go(); return; };', 'assert.equal(1, g());', 'assert(1 < g());', "const p = ['src/*', 'a //b'];", 'query({ skip, take });', 'assert.equal(h, h2);', 'function k(x) { switch (x) { case 1: return; default: go(); } }']) assert.deepEqual(add(line), [], line);
});

test('a hostile test file of the largest size is checked in seconds', { timeout: 60_000 }, () => {
  for (const p of ['\n', 'it({,', 'test(', 'return;\n', '\\"', "\\'", '\\`']) {
    const begin = performance.now(); testIntegrity({ base: new Map([['test/a.test.mjs', { content: Buffer.from('') }]]), candidate: { files: [{ path: 'test/a.test.mjs', content: p.repeat(Math.floor(524_288 / p.length)) }] } });
    const ms = performance.now() - begin; assert.ok(ms < 12_000, `${JSON.stringify(p)} took ${ms} ms`);
  }
});

test('findings and receipts never show the verifier\'s expected answers', async (t) => {
  const h = reviewHarness(t, { runner: stubRunner(() => ({ stdout: 'wrong\n' })) }); const r = await h.verify();
  const shown = JSON.stringify([r.findings, r.envelope]);
  assert.equal(r.envelope.receipt.result, 'failed');
  for (const s of ['[0,2]', '[5,3]', PLAN.canary]) assert.equal(shown.includes(s), false, s);
});

test('what a run must show to count', async (t) => {
  const good = (name, onBase) => ({ stdout: name === 'high' ? '[5,3]\n' : onBase ? '[-3,-1]\n' : '[0,2]\n' });
  const stopped = (status) => ({ status, exit_code: null, stdout: '', usage: null });
  const low = (fn) => (name, onBase, n) => (name === 'low' ? fn(onBase, n) ?? good(name, onBase) : good(name, onBase));
  const table = [
    ['already_passes_on_base', 'failed', low(() => ({ stdout: '[0,2]\n' }))],
    ['wrong_result', 'failed', low((onBase) => (onBase ? null : { stdout: '', exit_code: 0 }))], // exits early with success
    ['wrong_result', 'failed', low((onBase) => (onBase ? null : { stdout: '[0,2]\n', exit_code: 1 }))],
    ['flaky', 'failed', low((onBase, n) => (onBase || n === 1 ? null : { stdout: '[1,2]\n' }))],
    ['limit_reached', 'failed', low((onBase) => (onBase ? null : stopped('limit')))],
    ['base_run_inconclusive', 'not_run', low((onBase) => (onBase ? stopped('refused') : null))],
    ['candidate_run_inconclusive', 'not_run', low((onBase) => (onBase ? null : stopped('cancelled')))],
  ];
  for (const [code, outcome, answers] of table) {
    const h = reviewHarness(t, { runner: stubRunner(answers) }); const r = await h.verify();
    assert.deepEqual([r.findings['case.low'][0].code, h.outcome(r, 'case.low')], [code, outcome]);
    assert.equal(r.envelope.receipt.result, outcome === 'failed' ? 'failed' : 'incomplete');
  }
});

test('reviews: missing, rejected, foreign, expired or by a participant', async (t) => {
  const h = reviewHarness(t); const c = h.candidate(); const other = h.candidate(fix(`${FIX}\n`));
  const participant = { id: 'agent-a', role: 'security-reviewer', kind: 'human' };
  const reviewers = { ...h.reviewers, 'agent-a': { ...h.reviewers['reviewer-security'] } };
  for (const [review, code, outcome] of [
    [undefined, 'review_missing', 'not_run'],
    [h.review('security', c, { outcome: 'deny' }), 'review_rejected', 'failed'],
    [h.review('security', c, { outcome: 'abstain' }), 'review_rejected', 'failed'],
    [h.review('security', other), 'review_of_another_patch', 'failed'],
    [h.review('security', c, { expires_at: h.utc(h.clock.t) }), 'review_not_current', 'failed'],
    [h.review('security', c, {}, undefined, 99), 'review_not_current', 'failed'],
    [h.review('security', c, {}, h.keys.stranger.privateKey), 'review_signature', 'failed'],
    [h.review('security', c, { decided_by: participant }), 'reviewer_not_independent', 'failed'],
    [h.review('code', c), 'reviewer_not_registered', 'failed'],
    [{ approved: true }, 'review_malformed', 'failed'],
  ]) {
    const r = await h.verify(c, { reviewers, reviews: { ...h.reviewsFor(c), 'review.security': review } });
    assert.deepEqual([r.findings['review.security'][0].code, h.outcome(r, 'review.security')], [code, outcome]);
    assert.notEqual(r.envelope.receipt.result, 'passed');
  }
});

test('the author cannot verify, and the inputs must belong together', async (t) => {
  const h = reviewHarness(t); const c = h.candidate();
  await assert.rejects(h.verify(c, { author: h.actor('agent-b', 'python-ml-engineer') }), { code: 'verifier_is_author' });
  h.open('python-ml-engineer', { actor: 'agent-a' });
  assert.throws(() => h.open('independent-code-reviewer', { actor: 'agent-a' }), /separation_of_duties/);
  await assert.rejects(h.verify(h.candidate(fix(), { repo: 'synthetic-owner/other' })), { code: 'candidate_wrong_repository' });
  await assert.rejects(h.verify(h.candidate(fix(), { base_sha: 'b'.repeat(40) })), { code: 'candidate_wrong_base' });
  await assert.rejects(h.verify(c, { who: { ...h.verifierWho(), task_id: 'task-2' } }), { code: 'verifier_wrong_task' });
  h.broker.halt({ by: 'owner-1', reason: 'drill' });
  await assert.rejects(h.verify(c), { code: 'broker_denied', detail: 'halted' });
  assert.equal(h.runner.seen.destroyed, h.runner.seen.spaces);
});

test('risky but allowed patterns are listed for the person', async (t) => {
  const h = reviewHarness(t); const r = await h.verify(h.candidate(fix(`${FIX}export const e = () => process.env.HOME;\n`)));
  assert.deepEqual(r.risks, [{ code: 'reads_environment', path: 'src/clamp.mjs' }]);
  assert.equal(r.envelope.receipt.result, 'passed');
});

test('a second verifier gets the same verdict digest', async (t) => {
  const h = reviewHarness(t); const c = h.candidate(); const a = await h.verify(c); h.clock.t += 5000;
  const s = h.open('test-simulation-engineer', { actor: 'agent-a', task_id: 'task-1' });
  const b = await h.verify(c, { author: h.actor('agent-w', 'python-ml-engineer'), who: { session: s.session, actor: h.actor('agent-a', 'test-simulation-engineer'), task_id: 'task-1', purpose: 'verify' } });
  assert.notEqual(a.envelope.receipt.id, b.envelope.receipt.id);
  assert.equal(verdictDigest(a.envelope.receipt), verdictDigest(b.envelope.receipt));
});
