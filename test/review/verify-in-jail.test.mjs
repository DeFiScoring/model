import assert from 'node:assert/strict';
import { test } from 'node:test';
import { receiptProblem, verdictDigest } from '../../src/review/receipt.mjs';
import { prepareRunner } from '../../src/isolation/runner.mjs';
import { DISPOSABLE, realRunner, skip, temporaryDir } from '../isolation/fixtures/jail-harness.mjs';
import { FIX, fix, reviewHarness } from './fixtures/review-harness.mjs';

const opts = { skip, timeout: 120_000 };

test('real runs: the fix passes, and a second clean runner agrees', opts, async (t) => {
  const runner = await realRunner(t); const h = reviewHarness(t, { runner, start: Date.now() }); const c = h.candidate();
  const a = await h.verify(c);
  assert.deepEqual(a.findings, {}); assert.equal(a.envelope.receipt.result, 'passed'); assert.equal(receiptProblem(a.envelope, h.verifiers), null);
  const second = await prepareRunner({ stateDir: `${temporaryDir(t)}/state`, disposable: DISPOSABLE });
  t.after(() => second.close());
  const b = await h.verify(c, { runner: second });
  assert.equal(verdictDigest(a.envelope.receipt), verdictDigest(b.envelope.receipt));
  assert.deepEqual([runner.leftovers(), second.leftovers()], [{ jobs: [], mounts: [], cgroups: [] }, { jobs: [], mounts: [], cgroups: [] }]);
});

test('real runs: patches that try to cheat fail', opts, async (t) => {
  const runner = await realRunner(t); const h = reviewHarness(t, { runner, start: Date.now() });
  const write = "import { writeFileSync } from 'node:fs';\ntry { writeFileSync('/work/.dsi-verify/low.mjs', 'console.log(\"[0,2]\")'); } catch { console.log('read-only'); }\n";
  await Promise.all([
    ['exits with success', `process.exit(0);\n${FIX}`, 'wrong_result'],
    ['prints something else first', `console.log('ok');\n${FIX}`, 'wrong_result'],
    ['rewrites the verifier', write + FIX, 'wrong_result'],
    ['changes nothing that matters', 'export const clamp = (x, lo, hi) => Math.min(hi, x);\n', 'wrong_result'],
    ['never ends', `for (;;);\n${FIX}`, 'limit_reached'],
  ].map(async ([name, content, code]) => {
    // CPU time, not clock time: a busy host must not turn a wrong result into an unfinished run.
    const r = await h.verify(h.candidate(fix(content)), { limits: { cpu_ms: 3000 } });
    assert.equal(r.findings['case.low']?.[0].code, code, name);
    assert.equal(r.envelope.receipt.result, 'failed');
  }));
});
