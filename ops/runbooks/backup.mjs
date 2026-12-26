// Backup and restore of local DSI state (#31).
//
// A backup never holds the anchor, a watermark, a key or the blind store. The
// anchor decides what a restored copy may still do, so it must survive
// separately. Restore builds a new directory next to nothing in use, checks
// everything, applies current rights, and only then takes the final name.
import { randomBytes } from 'node:crypto';
import { closeSync, copyFileSync, existsSync, fsyncSync, lstatSync, mkdirSync, openSync, readdirSync, readFileSync, renameSync, rmSync, statfsSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { recoverAuthority, SCHEMA_VERSION } from '../../policy/capabilities/authority.mjs';
import { checkRelativePath } from '../../policy/capabilities/paths.mjs';
import { hasExactKeys } from '../../policy/capabilities/shapes.mjs';
import { canonical, compare, digest, sha256 } from '../../src/lib/canonical.mjs';
import { DsiError } from '../../src/lib/errors.mjs';
import { partition, readEvidence } from './evidence-store.mjs';

const REGISTRY = 'backups.jsonl';
const NEVER = /anchor|watermark|blind|holdout|heldout|secret|keys?$/i;
// Another store's anchor can lie in a folder that looks harmless. Restored together with its state, it proves nothing.
const FLOOR_FILE = /anchor|watermark/i;
const fail = (kind, code, detail) => { throw new DsiError(kind, code, detail); };
const inside = (child, parent) => { const r = relative(resolve(parent), resolve(child)); return r === '' || (!r.startsWith('..') && !isAbsolute(r)); };
const sync = (path) => { const fd = openSync(path, 'r'); try { fsyncSync(fd); } finally { closeSync(fd); } };
// A full disk is an ordinary outcome, not an internal error.
const guard = (fn) => { try { return fn(); } catch (e) { if (['ENOSPC', 'EDQUOT'].includes(e.code) || /disk is full/i.test(e.message)) fail('unavailable', 'disk_full'); throw e; } };

function listFiles(dir) {
  const out = [];
  const walk = (at, rel) => {
    for (const name of readdirSync(at).sort()) {
      const path = rel ? `${rel}/${name}` : name; const st = lstatSync(join(at, name));
      if (checkRelativePath(path)) fail('refused', 'backup_path_refused');
      if (st.isDirectory()) walk(join(at, name), path);
      else if (st.isFile() && st.nlink === 1) out.push({ path, bytes: st.size, digest: sha256(readFileSync(join(at, name))) });
      else fail('refused', 'backup_special_file');
    }
  };
  walk(dir, '');
  return out;
}

/**
 * stores: [{ name, kind: 'authority'|'evidence'|'files', dir }]
 * derived: names of stores that are rebuilt and not saved, for example an index
 * floors:  every anchor and watermark path; none may lie in a saved store
 */
export function createBackup({ stores, derived = [], out, anchorDir, floors = [], revision, now = Date.now, faults = () => {} }) {
  if (existsSync(out)) fail('refused', 'backup_exists');
  if (!/^[0-9a-f]{40}$/.test(revision ?? '')) fail('usage', 'revision_not_pinned');
  if (!existsSync(join(anchorDir, 'anchor.sqlite'))) fail('unavailable', 'anchor_missing');
  if (!stores.length || new Set(stores.map((s) => s.name)).size !== stores.length) fail('usage', 'backup_stores_invalid');
  for (const s of stores) {
    if (!/^[a-z][a-z0-9-]{0,31}$/.test(s.name) || NEVER.test(s.name)) fail('refused', 'store_must_not_be_backed_up');
    if ([anchorDir, ...floors].some((f) => inside(f, s.dir))) fail('refused', 'floor_inside_store');
    if (s.kind !== 'authority' && listFiles(s.dir).some((f) => FLOOR_FILE.test(f.path))) fail('refused', 'floor_inside_store');
    if (inside(out, s.dir)) fail('refused', 'backup_inside_store');
  }
  if ([anchorDir, ...floors].some((f) => inside(out, f))) fail('refused', 'backup_beside_anchor');
  const tmp = `${out}.partial-${randomBytes(6).toString('hex')}`;
  try {
    return guard(() => {
      mkdirSync(join(tmp, 'stores'), { recursive: true, mode: 0o700 });
      const saved = stores.map((s) => {
        const to = join(tmp, 'stores', s.name); mkdirSync(to, { mode: 0o700 });
        if (s.kind === 'authority') {
          // One read transaction, so running work cannot tear the copy.
          const db = new DatabaseSync(join(s.dir, 'authority.sqlite'), { readOnly: true });
          try { db.exec('PRAGMA busy_timeout = 10000'); db.prepare('VACUUM INTO ?').run(join(to, 'authority.sqlite')); } finally { db.close(); }
        } else {
          for (const f of listFiles(s.dir)) { mkdirSync(dirname(join(to, f.path)), { recursive: true, mode: 0o700 }); copyFileSync(join(s.dir, f.path), join(to, f.path)); }
        }
        faults(`saved:${s.name}`);
        const files = listFiles(to); for (const f of files) sync(join(to, f.path));
        return { name: s.name, kind: s.kind, files };
      });
      const manifest = { schema: 'dsi.backup.v1', created_at: new Date(now()).toISOString(), revision, authority_schema: SCHEMA_VERSION, stores: saved.sort((a, b) => compare(a.name, b.name)), rebuild: [...derived].sort() };
      writeFileSync(join(tmp, 'manifest.json'), canonical(manifest), { mode: 0o600 }); sync(join(tmp, 'manifest.json'));
      const id = digest(manifest);
      renameSync(tmp, out);
      // The registry sits with the anchor. A backup that is not in it was not made here, or was changed.
      const fd = openSync(join(anchorDir, REGISTRY), 'a', 0o600);
      try { writeFileSync(fd, `${canonical({ digest: id, created_at: manifest.created_at })}\n`); fsyncSync(fd); } finally { closeSync(fd); }
      return { digest: id, bytes: saved.flatMap((s) => s.files).reduce((n, f) => n + f.bytes, 0), created_at: manifest.created_at };
    });
  } finally { rmSync(tmp, { recursive: true, force: true }); }
}

/** Compares every file with the manifest. Returns { manifest, digest }. */
export function verifyBackup(dir) {
  let manifest; let text;
  try { text = readFileSync(join(dir, 'manifest.json'), 'utf8'); manifest = JSON.parse(text); } catch { fail('drift', 'backup_corrupt', 'manifest'); }
  if (manifest?.schema !== 'dsi.backup.v1' || manifest.authority_schema !== SCHEMA_VERSION) fail('drift', 'backup_schema_unsupported');
  if (!hasExactKeys(manifest, ['schema', 'created_at', 'revision', 'authority_schema', 'stores', 'rebuild']) || canonical(manifest) !== text || !Array.isArray(manifest.stores)) fail('drift', 'backup_corrupt', 'manifest');
  const names = readdirSync(join(dir, 'stores')).sort(compare);
  if (canonical(names) !== canonical(manifest.stores.map((s) => s.name)) || readdirSync(dir).length !== 2) fail('drift', 'backup_corrupt', 'stores');
  for (const s of manifest.stores) if (canonical(listFiles(join(dir, 'stores', s.name))) !== canonical(s.files)) fail('drift', 'backup_corrupt', s.name);
  return { manifest, digest: digest(manifest) };
}

const registered = (anchorDir, id) => {
  let text;
  try { text = readFileSync(join(anchorDir, REGISTRY), 'utf8'); } catch { return false; }
  // A crash can leave half a last line. That backup was never confirmed.
  return text.split('\n').slice(0, -1).some((l) => { try { return JSON.parse(l).digest === id; } catch { return false; } });
};

/** Removes what interrupted restores and backups left next to `path`. Nothing with a final name is touched. */
export function removePartials(path) {
  const base = `${resolve(path).split('/').pop()}.partial-`; const parent = dirname(resolve(path));
  const found = readdirSync(parent).filter((n) => n.startsWith(base) && /^[0-9a-f]{12}$/.test(n.slice(base.length)));
  for (const n of found) rmSync(join(parent, n), { recursive: true, force: true });
  return found.length;
}

/**
 * Restores into a new directory `target`. The state in use is not touched.
 * The result is halted: only a person can resume it. `checks` maps a store
 * name to (dir, authority) => void and runs on each store before the switch.
 * A store of plain files has no rights of its own, so it needs a check, or its
 * name in `unchecked`. That says: somebody else decides what may come back.
 */
export function restoreBackup({ backup, target, anchorDir, checks = {}, unchecked = [], now = Date.now, faults = () => {} }) {
  if (existsSync(target)) fail('refused', 'restore_target_exists');
  if (inside(target, anchorDir) || inside(anchorDir, target)) fail('refused', 'restore_beside_anchor');
  if (!existsSync(join(anchorDir, 'anchor.sqlite'))) fail('unavailable', 'anchor_missing');
  const { manifest, digest: id } = verifyBackup(backup);
  if (!registered(anchorDir, id)) fail('refused', 'backup_not_registered');
  if (manifest.stores.filter((s) => s.kind === 'authority').length !== 1) fail('refused', 'backup_without_authority');
  const open = manifest.stores.filter((s) => s.kind === 'files' && !Object.hasOwn(checks, s.name)).map((s) => s.name);
  if (open.some((n) => !unchecked.includes(n))) fail('refused', 'store_needs_a_check', open.filter((n) => !unchecked.includes(n)).join(', '));
  const need = manifest.stores.flatMap((s) => s.files).reduce((n, f) => n + f.bytes, 0);
  const fs = statfsSync(dirname(resolve(target)));
  if (fs.bavail * fs.bsize < need * 1.2) fail('unavailable', 'disk_full');
  const tmp = `${target}.partial-${randomBytes(6).toString('hex')}`; let authority = null;
  try {
    return guard(() => {
      mkdirSync(tmp, { mode: 0o700 });
      for (const s of manifest.stores) {
        const to = join(tmp, s.name); mkdirSync(to, { mode: 0o700 });
        for (const f of s.files) { mkdirSync(dirname(join(to, f.path)), { recursive: true, mode: 0o700 }); copyFileSync(join(backup, 'stores', s.name, f.path), join(to, f.path)); sync(join(to, f.path)); }
        // The backup could have changed after it was verified.
        if (canonical(listFiles(to)) !== canonical(s.files)) fail('drift', 'backup_corrupt', s.name);
        faults(`copied:${s.name}`);
      }
      // From here the anchor moves on: the old state would need a recovery too.
      const own = manifest.stores.find((s) => s.kind === 'authority').name;
      authority = recoverAuthority({ dir: join(tmp, own), anchorDir, now });
      faults('recovered');
      const withheld = {};
      for (const s of manifest.stores.filter((x) => x.kind === 'evidence')) {
        const dir = join(tmp, s.name);
        // A write that never finished. Nothing reads it, but it can hold text that was withdrawn since.
        for (const n of readdirSync(dir).filter((x) => x.startsWith('.tmp-'))) unlinkSync(join(dir, n));
        const parts = partition(readEvidence(dir), authority);
        for (const rid of parts.withheld.keys()) unlinkSync(join(dir, `${sha256(rid).slice(0, 32)}.json`));
        withheld[s.name] = parts.withheld.size;
      }
      for (const [name, check] of Object.entries(checks)) check(join(tmp, name), authority);
      const result = { schema: 'dsi.restore.v1', backup: id, backup_created_at: manifest.created_at, restored_at: new Date(now()).toISOString(), lost_audit_entries: authority.lostAuditEntries, withheld, unchecked: open, rebuild: manifest.rebuild, halted: true };
      writeFileSync(join(tmp, 'restore.json'), canonical(result), { mode: 0o600 }); sync(join(tmp, 'restore.json'));
      authority.close(); authority = null;
      faults('before-switch');
      renameSync(tmp, target); sync(dirname(resolve(target)));
      return result;
    });
  } catch (e) {
    try { authority?.close(); } catch { /* already closed */ }
    // A test that simulates a crash leaves the partial directory in place.
    if (!e.simulatedCrash) rmSync(tmp, { recursive: true, force: true });
    throw e;
  }
}
