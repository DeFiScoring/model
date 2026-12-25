// A candidate patch: complete new content per file, on one pinned base.
// Its digest covers repository, base, paths, modes and bytes, so any change
// to one of them is a different candidate.
import { canonical, compare, digest, sha256 } from '../lib/canonical.mjs';
import { DsiError } from '../lib/errors.mjs';
import { checkRelativePath } from '../../policy/capabilities/paths.mjs';
import { hasExactKeys, REVISION } from '../../policy/capabilities/shapes.mjs';

export const CANDIDATE_LIMITS = Object.freeze({ files: 50, bytes: 524288 });
/** The verifier's own files are placed here; a candidate may not touch it. */
export const VERIFIER_DIR = '.dsi-verify/';
const REPO = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/;
const refuse = (code) => { throw new DsiError('refused', code); };

/** files: [{ path, mode: '100644'|'100755'|null, content: string|null }], as returned by the runner's harvest. */
export function makeCandidate({ repo, base_sha, files }) {
  if (typeof repo !== 'string' || !REPO.test(repo)) refuse('candidate_repo_invalid');
  if (!REVISION.test(base_sha ?? '')) refuse('candidate_base_not_pinned');
  if (!Array.isArray(files) || !files.length) refuse('candidate_empty');
  if (files.length > CANDIDATE_LIMITS.files) refuse('candidate_too_large');
  const seen = new Set(); let bytes = 0;
  const clean = files.map((f) => {
    if (!hasExactKeys(f, ['path', 'mode', 'content'])) refuse('candidate_file_malformed');
    const deleted = f.content === null;
    if (deleted ? f.mode !== null : typeof f.content !== 'string' || !['100644', '100755'].includes(f.mode)) refuse('candidate_file_malformed');
    if (checkRelativePath(f.path)) refuse('candidate_path_refused');
    // Two names that differ only in case are one file on some systems.
    const key = f.path.toLowerCase();
    if (seen.has(key)) refuse('candidate_path_duplicate');
    seen.add(key);
    // A lone surrogate has no UTF-8 form: the bytes would not match the digest.
    if (!deleted && (!f.content.isWellFormed() || f.content.includes('\0'))) refuse('candidate_not_text');
    bytes += deleted ? 0 : Buffer.byteLength(f.content);
    return Object.freeze({ path: f.path, mode: f.mode, content: f.content });
  });
  if (bytes > CANDIDATE_LIMITS.bytes) refuse('candidate_too_large');
  return Object.freeze({ schema: 'dsi.candidate.v1', repo, base_sha, files: Object.freeze(clean.sort((a, b) => compare(a.path, b.path))) });
}

export function candidateDigest(c) {
  const { repo, base_sha, files } = makeCandidate(c);
  return digest({ schema: 'dsi.candidate.v1', repo, base_sha, files: files.map((f) => ({ path: f.path, mode: f.mode, digest: f.content === null ? null : sha256(f.content) })) });
}
export const candidateBytes = (c) => Buffer.byteLength(canonical(c.files));

/** Lines that are in `to` more often than in `from`. A moved line is not counted. */
export function addedLines(from, to) {
  const have = new Map();
  for (const l of from.split('\n')) have.set(l, (have.get(l) ?? 0) + 1);
  return to.split('\n').filter((l) => { const n = have.get(l) ?? 0; if (n) have.set(l, n - 1); return n === 0; });
}
