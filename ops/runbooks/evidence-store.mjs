// A directory of shared dsi.evidence.v1 records, one file each. It is the
// smallest store that shows how withdrawn evidence must stay withdrawn after
// a restore. The product store of #8 has its own watermark and notices.
import { mkdirSync, readdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { randomBytes } from 'node:crypto';
import { join } from 'node:path';
import { assertContract } from '../../src/contracts/index.mjs';
import { canonical, sha256 } from '../../src/lib/canonical.mjs';
import { DsiError } from '../../src/lib/errors.mjs';

const fileOf = (id) => `${sha256(id).slice(0, 32)}.json`;

export function putEvidence(dir, record) {
  assertContract('evidence', record);
  // Only the anchor survives a restore, so only a revocation there withdraws a record for good.
  if (record.admission === 'revoked') throw new DsiError('refused', 'withdraw_with_revoke');
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const tmp = join(dir, `.tmp-${randomBytes(6).toString('hex')}`);
  writeFileSync(tmp, canonical(record), { flag: 'wx', mode: 0o600 }); renameSync(tmp, join(dir, fileOf(record.id)));
}

export function readEvidence(dir) {
  const out = new Map();
  for (const name of readdirSync(dir).sort()) {
    if (name.startsWith('.tmp-')) continue;
    let r;
    try { r = JSON.parse(readFileSync(join(dir, name), 'utf8')); } catch { throw new DsiError('drift', 'evidence_corrupt'); }
    assertContract('evidence', r);
    if (fileOf(r.id) !== name || out.has(r.id)) throw new DsiError('drift', 'evidence_corrupt');
    out.set(r.id, r);
  }
  return out;
}

/**
 * Splits records by current rights. A record is withheld when it is revoked by
 * ID or content, is not admitted, or depends on one that is withheld or missing.
 * rights: anything with isRevoked(kind, id), normally the open authority.
 */
export function partition(records, rights) {
  const withheld = new Map();
  for (const r of records.values()) {
    if (r.admission === 'revoked' || rights.isRevoked('record', r.id) || rights.isRevoked('record-digest', r.content_digest)) withheld.set(r.id, 'revoked');
    else if (r.admission !== 'admitted') withheld.set(r.id, 'not_admitted');
  }
  for (let more = true; more;) {
    more = false;
    for (const r of records.values()) {
      if (withheld.has(r.id) || !r.parents.some((p) => !records.has(p) || withheld.has(p))) continue;
      withheld.set(r.id, 'depends_on_withheld'); more = true;
    }
  }
  return { usable: [...records.values()].filter((r) => !withheld.has(r.id)), withheld };
}

/** One record for one reader. Reads files and rights again on every call. */
export function answerFrom(dir, id, rights) {
  const { usable, withheld } = partition(readEvidence(dir), rights);
  const r = usable.find((x) => x.id === id);
  if (!r) throw new DsiError('abstained', withheld.has(id) ? 'evidence_withdrawn' : 'evidence_missing');
  return { summary: r.summary, evidence_id: r.id, content_digest: r.content_digest, citations: r.citations };
}
