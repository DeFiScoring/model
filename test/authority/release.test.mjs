// A release of knowledge asks the real ledger about each admission. What
// somebody withdraws later, or a stop, ends that proof at once.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createAdmission } from '../../src/authority/adapters.mjs';
import { importExport, currentCandidate, listCandidates, resolveCitation } from '../../src/intake/importer.mjs';
import { parseMember } from '../../src/intake/parsers/index.mjs';
import { exclusionList } from '../../src/knowledge/release/exclusion.mjs';
import { buildProvenRelease, unprovenAdmissions } from '../../src/knowledge/release/gate.mjs';
import { admissionSubject, admit } from '../../src/knowledge/release/record.mjs';
import { digest } from '../../src/lib/canonical.mjs';
import { makeExport } from '../intake/support/export.mjs';
import { channel, framingFor, grantFor } from '../knowledge/support/release.mjs';
import { context, world } from './fixtures/kit.mjs';

const AT = '2026-02-01T00:00:00Z';
const RELEASE = { channel: 'synthetic', generation: 1, previous: null, created_at: AT, expires_at: '2026-02-05T00:00:00Z', release_id: 'rel_synthetic-1' };

/** One record, admitted with a signature of owner-1 through the ledger. */
async function admitted(t) {
  const w = world(t, { start: Date.parse(AT) }); const { intake } = channel(t); const { authors: _a, ...ctx } = context({ purpose: 'delivery' });
  importExport({ store: intake, parse: (m) => ({ ok: true, result: parseMember(m) }), ...makeExport([{ path: 'a.md', data: 'Bridges can halt.' }]) });
  const [candidate] = listCandidates(intake);
  const input = { candidate, grant: grantFor(candidate.citation.source_id), framing: framingFor(), decision_id: 1, exclusion: exclusionList({ version: 'none' }), resolve: (x) => resolveCitation(intake, x), current: (x) => currentCandidate(intake, x), at: AT };
  const gate = createAdmission({ ledger: w.ledger, operation: 'knowledge_admit', admit, subjectOf: admissionSubject, authorsOf: () => ['owner-2'], probe: () => 'not_done' });
  const envelope = w.approve(gate.requestFor(input, ctx)); const { status, result: record } = await gate.admit(input, envelope, ctx); assert.equal(status, 'done');
  const port = { standing: (r) => w.ledger.standing(r), admissionOf: (r) => ({ context: { ...ctx, authors: ['owner-2'] }, decision_digest: record.data.decision_digest, decision_id: r.provenance.decision_id }) };
  const decision = JSON.parse(Buffer.from(envelope.payload, 'base64')).decision;
  return { ...w, record, decision, build: () => buildProvenRelease({ ...RELEASE, records: [record], ...port }), why: () => unprovenAdmissions([record], port).map((x) => x.reason) };
}

test('a record that a person admitted through the ledger can be released, and says that it was checked', async (t) => {
  const x = await admitted(t);
  assert.deepEqual([x.why(), x.build().objects.size, x.record.data.decision_checked, x.record.data.decision_digest], [[], 1, true, digest(x.decision)]);
});

test('whoever withdraws the reviewer or the decision later stops the release', async (t) => {
  for (const [kind, id, reason] of [['actor', () => 'owner-1', 'admission_reviewer_withdrawn'], ['approval', (x) => x.decision.id, 'admission_decision_revoked']]) {
    const x = await admitted(t); x.broker().revoke({ kind, id: id(x), reason: 'left', by: 'operator' });
    assert.deepEqual(x.why(), [reason]); assert.throws(() => x.build(), { code: 'admission_not_proven' }, kind);
  }
});

test('a stop ends every release at once, before it is durable', async (t) => {
  const x = await admitted(t); x.broker().announceHalt();
  assert.deepEqual([x.authority.meta().halted, x.why()], [0, ['admission_halted']]); assert.throws(() => x.build(), { code: 'admission_not_proven' });
  x.broker().halt({ by: 'owner-1', reason: 'drill' }); assert.deepEqual([x.authority.stopping(), x.why()], [false, ['admission_halted']]);
});
