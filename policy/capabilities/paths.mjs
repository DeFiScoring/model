// Workspace-relative path rules. Two layers:
//   checkRelativePath  lexical, used by the broker before any filesystem access
//   resolveInside      walks the real tree and refuses every symlink on the way
// A path that passes the first can still be redirected by a symlink created
// later, so the code that opens the file must use the second.
import { lstatSync, realpathSync } from 'node:fs';
import { join } from 'node:path';

// Credential and authority files that no role may name, at any depth.
const DENIED_SEGMENTS = new Set([
  '.git', '.ssh', '.aws', '.gnupg', '.docker', '.kube', '.netrc', '.npmrc', '.pypirc', '.dev.vars',
  '.git-credentials', '.wrangler', 'id_rsa', 'id_ed25519', 'credentials.json', '.password-store',
]);
const isDeniedSegment = (s) => {
  const l = s.toLowerCase();
  return DENIED_SEGMENTS.has(l) || l === '.env' || l.startsWith('.env.') || /\.(pem|p12|pfx|keystore|jks)$/.test(l);
};

/** Returns null when acceptable, otherwise a denial code. */
export function checkRelativePath(p) {
  if (typeof p !== 'string' || p.length === 0 || p.length > 512) return 'path-invalid';
  // Printable ASCII only: excludes NUL, control, bidi, homoglyph and
  // normalisation tricks. % is excluded so no decoder downstream can turn
  // %2e%2e into a parent reference.
  if (!/^[\x20-\x7e]+$/.test(p) || /[\\%:*?"<>|]/.test(p) || p !== p.trim()) return 'path-invalid';
  if (p.startsWith('/') || p.startsWith('~')) return 'path-escape';
  const parts = p.split('/');
  if (parts.includes('..')) return 'path-escape';
  if (parts.some((s) => s === '' || s === '.' || s.endsWith('.') || s.endsWith(' '))) return 'path-invalid';
  if (parts.some(isDeniedSegment)) return 'path-credential';
  return null;
}

export class PathError extends Error {
  constructor(code) { super(code); this.code = code; }
}

/** Absolute path of `rel` under `root`; throws on any symlink or non-directory parent. */
export function resolveInside(root, rel, { mustExist = true } = {}) {
  const bad = checkRelativePath(rel);
  if (bad) throw new PathError(bad);
  let at = realpathSync(root);
  const parts = rel.split('/');
  for (const [i, part] of parts.entries()) {
    at = join(at, part);
    let st;
    try { st = lstatSync(at); } catch (e) {
      if (e.code !== 'ENOENT') throw new PathError('path-unreadable');
      if (mustExist) throw new PathError('path-missing');
      continue;
    }
    if (st.isSymbolicLink()) throw new PathError('path-symlink');
    if (i < parts.length - 1 && !st.isDirectory()) throw new PathError('path-invalid');
    if (i === parts.length - 1 && !st.isDirectory() && !st.isFile()) throw new PathError('path-special-file');
    if (st.isFile() && st.nlink > 1) throw new PathError('path-hardlink');
  }
  return at;
}
