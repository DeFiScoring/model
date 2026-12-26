import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { DRILLS, runDrill } from '../../ops/runbooks/drills.mjs';
import { firstRun } from '../../ops/runbooks/first-run.mjs';
import { DISPOSABLE, skip } from '../isolation/fixtures/jail-harness.mjs';

const expected = JSON.parse(readFileSync(new URL('../../ops/runbooks/expected.v1.json', import.meta.url), 'utf8'));
const REAL = new Set(['kill-switch', 'kill-switch-without-authority', 'abandoned-runner', 'disk-full', 'expired-lease', 'stop-during-verification', 'disk-fills-during-restore', 'stop-under-load']);
for (const id of Object.keys(DRILLS)) {
  test(`drill: ${id}`, { skip: REAL.has(id) && skip, timeout: 120_000 }, async () => {
    const r = await runDrill(id, { disposable: DISPOSABLE });
    assert.equal(r.outcome, 'passed', r.reason);
  });
}

test('first run: an answer and a denial match the published digests', async () => {
  const r = await firstRun({ disposable: undefined });
  assert.deepEqual([r.answer, r.denial, r.patch], [expected.answer, expected.denial, 'not_run']);
  assert.ok(r.reasons.includes('vm_disposability_unattested'));
});

test('first run: the patch receipt matches the published digest', { skip, timeout: 120_000 }, async () => {
  assert.equal((await firstRun({ disposable: DISPOSABLE })).patch, expected.patch);
});
