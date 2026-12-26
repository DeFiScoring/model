import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { run } from '../../src/authority/command.mjs';
import { denialCodes, explain } from '../../src/authority/denials.mjs';

const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), 'utf8');
/** Every code that the broker and the ledger can refuse with, read from their source. */
function sourceCodes() {
  const out = new Set(); const add = (text, re) => { for (const m of text.matchAll(re)) out.add(m[1]); };
  const broker = read('policy/capabilities/broker.mjs'); add(broker, /\bdeny\('([a-z_]+)'\)/g); add(broker, /\? '([a-z]+_[a-z_]+)' : '[a-z]+_[a-z_]+'\)/g); add(broker, /\? '[a-z]+_[a-z_]+' : '([a-z]+_[a-z_]+)'\)/g);
  add(read('policy/capabilities/approval.mjs'), /return '([a-z]+_[a-z_]+)'/g);
  const decision = read('src/authority/decision.mjs'); add(decision, /\bno\('([a-z_]+)'\)/g); add(decision, /: '((?:wrong|revision|input|patch)_[a-z]+)'/g);
  const ledger = read('src/authority/ledger.mjs'); add(ledger, /\brefuse\('([a-z_]+)'\)/g); add(ledger, /return '([a-z]+_[a-z_]+)'/g); add(ledger, /code: '((?:outcome|real)_[a-z_]+)'/g);
  // A state and not a refusal.
  out.delete('in_progress');
  return out;
}

test('every refusal has a next step, and the list has no code twice', () => {
  const known = denialCodes(); assert.equal(new Set(known).size, known.length);
  const codes = sourceCodes(); assert.ok(codes.size > 70, `found ${codes.size}`);
  assert.deepEqual([...codes].filter((c) => !known.includes(c)).sort(), []);
});

test('explain: a code gives its step, anything else is not repeated', () => {
  const out = []; const io = { out: (s) => out.push(s) };
  assert.equal(run(['explain', 'reviewer_is_author'], io), 0); assert.equal(JSON.parse(out[0]).next, 'another_person');
  assert.equal(run(['explain', 'secret=hunter2hunter2'], io), 2); assert.ok(!out[1].includes('hunter2'));
  assert.equal(explain('constructor').code, null); assert.equal(explain(undefined).code, null);
});
