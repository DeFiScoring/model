// The jail's root filesystem: a minimal directory with named programs and the
// libraries they load, identified by one digest. Nothing else from the host
// (no /usr tree, /etc, package manager or setuid program) is visible inside.
import { execFileSync } from 'node:child_process';
import { chmodSync, closeSync, existsSync, lstatSync, mkdirSync, openSync, readdirSync, readFileSync, readSync, realpathSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { dirname, join } from 'node:path';
import { digest } from '../lib/canonical.mjs';
import { IsolationError } from './host.mjs';

export const MOUNT_POINTS = Object.freeze(['base', 'dev', 'proc', 'tmp', 'work']);
export const DEFAULT_PROGRAMS = Object.freeze({
  '/usr/bin/node': process.execPath, '/bin/sh': '/bin/sh', '/usr/bin/cat': '/usr/bin/cat', '/usr/bin/ls': '/usr/bin/ls',
  '/usr/bin/mkdir': '/usr/bin/mkdir', '/usr/bin/rm': '/usr/bin/rm', '/usr/bin/cp': '/usr/bin/cp', '/usr/bin/true': '/usr/bin/true', '/usr/bin/sleep': '/usr/bin/sleep',
});

export function fileDigest(path) {
  const h = createHash('sha256'); const fd = openSync(path, 'r'); const b = Buffer.allocUnsafe(1 << 20);
  try { for (let n; (n = readSync(fd, b, 0, b.length, null)) > 0;) h.update(b.subarray(0, n)); } finally { closeSync(fd); }
  return h.digest('hex');
}

// ldd runs the loader, so it is used only on the operator's own programs.
function libraries(program) {
  const out = execFileSync('/usr/bin/ldd', [program], { env: { PATH: '/usr/bin:/bin', LC_ALL: 'C' }, encoding: 'utf8' });
  if (/not found/.test(out)) throw new IsolationError('image_library_missing');
  return [...out.matchAll(/(?:=> )?(\/\S+) \(0x/g)].map((m) => m[1]);
}

export function buildImage(out, { programs = DEFAULT_PROGRAMS } = {}) {
  if (existsSync(out)) throw new IsolationError('image_exists');
  const files = new Map();
  for (const [to, from] of Object.entries(programs)) {
    const real = realpathSync(from);
    files.set(to, [real, 0o555]);
    for (const lib of libraries(real)) files.set(lib, [realpathSync(lib), 0o555]);
  }
  mkdirSync(out, { recursive: true, mode: 0o755 });
  for (const m of MOUNT_POINTS) mkdirSync(join(out, m), { mode: 0o755 });
  for (const [to, [from, mode]] of files) {
    const dst = join(out, to);
    mkdirSync(dirname(dst), { recursive: true, mode: 0o755 });
    // Written, not copied: a copy keeps the owner of the source, who could then change the image.
    writeFileSync(dst, readFileSync(from), { flag: 'wx', mode: 0o600 }); chmodSync(dst, mode);
  }
  return imageManifest(out);
}

/** Walks the tree; refuses links, special files, setuid bits and writable or foreign-owned entries. */
export function imageManifest(root) {
  const files = [];
  const walk = (dir, rel) => {
    for (const name of readdirSync(dir).sort()) {
      const p = join(dir, name); const r = `${rel}/${name}`; const st = lstatSync(p);
      if (st.uid !== 0 || (st.mode & 0o7022)) throw new IsolationError('image_unsafe', r);
      if (st.isDirectory()) {
        if (rel === '' && MOUNT_POINTS.includes(name)) { if (readdirSync(p).length) throw new IsolationError('image_unsafe', r); } else walk(p, r);
      } else if (st.isFile() && st.nlink === 1) files.push({ path: r, mode: st.mode & 0o777, bytes: st.size, digest: fileDigest(p) });
      else throw new IsolationError('image_unsafe', r);
    }
  };
  walk(root, '');
  for (const m of MOUNT_POINTS) if (!existsSync(join(root, m))) throw new IsolationError('image_unsafe', m);
  return { schema: 'dsi.runner-image.v1', digest: digest(files), files };
}
