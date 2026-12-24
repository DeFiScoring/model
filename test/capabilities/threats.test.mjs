import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const root = new URL('../../', import.meta.url);
const { threats } = JSON.parse(readFileSync(new URL('policy/capabilities/threats.v1.json', root), 'utf8'));

test('every threat names real tests or is marked unqualified', () => {
  assert.equal(new Set(threats.map((t) => t.id)).size, threats.length);
  for (const t of threats) {
    assert.ok(t.residual, `${t.id} states what remains`);
    assert.equal(t.status, t.tests.length ? 'tested' : 'unqualified', t.id);
    for (const ref of t.tests) {
      const [file, name] = ref.split('#');
      assert.match(readFileSync(new URL(file, root), 'utf8'), new RegExp(`test\\('${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}'`), ref);
    }
  }
});
