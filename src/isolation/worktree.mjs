// Disposable checkouts: materialise a pinned commit without running anything
// from the repository, and turn the finished work directory into a screened
// change list.
import { execFileSync } from 'node:child_process';
import { chmodSync, chownSync, lstatSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { compare, digest, sha256 } from '../lib/canonical.mjs';
import { REVISION } from '../../policy/capabilities/shapes.mjs';
import { checkRelativePath } from '../../policy/capabilities/paths.mjs';
import { IsolationError } from './host.mjs';

export const TREE_LIMITS = Object.freeze({ files: 20000, bytes: 256 * 1048576 });
export const CHANGE_LIMITS = Object.freeze({ files: 50, bytes: 524288, visited: 50000 });

// Git as a pure object reader: no hooks, filters, replacement objects, lazy
// fetches, host configuration or network.
function git(repo, args, input) {
  try {
    return execFileSync('/usr/bin/git', ['--no-replace-objects', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', '-c', `safe.directory=${repo}`, '-C', repo, ...args], {
      input, maxBuffer: TREE_LIMITS.bytes * 2, stdio: ['pipe', 'pipe', 'pipe'],
      env: { PATH: '/usr/bin:/bin', LC_ALL: 'C', HOME: '/nonexistent', GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null', GIT_NO_LAZY_FETCH: '1', GIT_ALLOW_PROTOCOL: '', GIT_TERMINAL_PROMPT: '0', GIT_OPTIONAL_LOCKS: '0' },
    });
  } catch { throw new IsolationError('git_read_failed'); }
}

/** Files of a commit: Map path → { mode, digest, content }. Credential-named files are left out and listed. */
export function readRevision(repo, sha) {
  if (!REVISION.test(sha ?? '')) throw new IsolationError('revision_not_pinned');
  if (git(repo, ['cat-file', '-t', sha]).toString().trim() !== 'commit') throw new IsolationError('revision_not_commit');
  const entries = []; const masked = []; let bytes = 0;
  for (const row of git(repo, ['ls-tree', '-r', '-z', '--long', '--full-tree', sha]).toString('utf8').split('\0')) {
    if (!row) continue;
    const [, mode, type, oid, size, path] = /^(\d+) (\w+) ([0-9a-f]+)\s+(\d+|-)\t([\s\S]+)$/.exec(row) ?? [];
    const why = path ? checkRelativePath(path) : 'path_invalid';
    if (why === 'path_credential') { masked.push(path); continue; }
    if (why) throw new IsolationError('tree_path_unsupported');
    if (type !== 'blob' || (mode !== '100644' && mode !== '100755')) throw new IsolationError('tree_entry_unsupported', path);
    bytes += Number(size);
    entries.push({ path, mode: mode === '100755' ? 0o755 : 0o644, oid, size: Number(size) });
  }
  if (entries.length > TREE_LIMITS.files || bytes > TREE_LIMITS.bytes) throw new IsolationError('tree_too_large');
  const files = new Map();
  if (entries.length) {
    const out = git(repo, ['cat-file', '--batch'], entries.map((e) => `${e.oid}\n`).join(''));
    let at = 0;
    for (const e of entries) {
      const eol = out.indexOf(10, at);
      if (out.toString('latin1', at, eol) !== `${e.oid} blob ${e.size}`) throw new IsolationError('git_read_failed');
      const content = out.subarray(eol + 1, eol + 1 + e.size);
      files.set(e.path, { mode: e.mode, digest: sha256(content), content });
      at = eol + 1 + e.size + 1;
    }
  }
  return { sha, files, masked: masked.sort() };
}

export const treeDigest = (files) => digest([...files].map(([path, f]) => ({ path, mode: f.mode, digest: f.digest })).sort((a, b) => compare(a.path, b.path)));

export function writeTree(root, files, uid) {
  const made = new Set();
  const dir = (rel) => {
    if (rel === '.' || made.has(rel)) return;
    dir(dirname(rel));
    mkdirSync(join(root, rel), { mode: 0o755 }); chmodSync(join(root, rel), 0o755); chownSync(join(root, rel), uid, uid);
    made.add(rel);
  };
  for (const [path, f] of files) {
    dir(dirname(path));
    const p = join(root, path);
    writeFileSync(p, f.content, { flag: 'wx', mode: f.mode }); chmodSync(p, f.mode); chownSync(p, uid, uid);
  }
}

/**
 * The difference between a finished work directory and its base. Call only
 * when no process can write there. Refuses anything that is not a small set
 * of plain UTF-8 files: links, devices, setuid bits, odd names, binary data.
 */
export function harvest(root, base, { ignore = [], limits = CHANGE_LIMITS } = {}) {
  const changes = []; const seen = new Set(); let bytes = 0; let visited = 0;
  const walk = (dir, rel) => {
    for (const name of readdirSync(dir).sort()) {
      const path = rel ? `${rel}/${name}` : name;
      if (++visited > limits.visited) throw new IsolationError('output_too_large');
      if (ignore.includes(path)) continue;
      if (checkRelativePath(path)) throw new IsolationError('output_path_refused');
      const p = join(dir, name); const st = lstatSync(p);
      if (st.isDirectory()) { walk(p, path); continue; }
      if (st.isSymbolicLink()) throw new IsolationError('output_symlink', path);
      if (!st.isFile() || st.nlink !== 1 || (st.mode & 0o7000)) throw new IsolationError('output_special_file', path);
      seen.add(path);
      const mode = st.mode & 0o100 ? 0o755 : 0o644; const was = base.get(path);
      if (st.size > limits.bytes && st.size !== was?.content.length) throw new IsolationError('output_too_large');
      const content = readFileSync(p);
      if (was && was.mode === mode && was.content.equals(content)) continue;
      bytes += content.length;
      if (content.includes(0) || !Buffer.from(content.toString('utf8')).equals(content)) throw new IsolationError('output_binary', path);
      changes.push({ path, mode: mode === 0o755 ? '100755' : '100644', content: content.toString('utf8') });
    }
  };
  walk(root, '');
  for (const path of base.keys()) if (!seen.has(path) && !ignore.includes(path)) changes.push({ path, mode: null, content: null });
  if (changes.length > limits.files || bytes > limits.bytes) throw new IsolationError('output_too_large');
  return changes.sort((a, b) => compare(a.path, b.path));
}
