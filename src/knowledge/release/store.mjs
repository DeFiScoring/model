// Local store of signed releases. Text leaves it only through view(), and only while the signature, the
// manifest, every object digest, the applied revocation notice, the grant and the evaluation exclusion hold.
//
//   generations/g<N>-<sha>/{envelope.json,objects/<sha>}   staged elsewhere, then renamed
//   notices/<sha>.json                                     signed revocation notices
//   active.json                                            the switch, replaced by one rename
//   <watermark>                                            highest generation and notice ever accepted
//
// The watermark lives outside this directory. A store restored from an old backup is then behind it and refuses.
import fs from "node:fs";
import path from "node:path";
import { randomBytes } from "node:crypto";
import { stateRoot } from "../../lib/state-dir.mjs";
import { canonical, fail, hasExactly, sha256, utcMs } from "../../intake/kit.mjs";
import { openEnvelope, parseCanonical, TYPES } from "./envelope.mjs";
import { checkManifest, checkNotice, checkSuccession, deadRecords, generationRevoked, LIMITS } from "./wire.mjs";
import { checkRecord, grantAllows, passageOf } from "./record.mjs";
import { excluded } from "./exclusion.mjs";

const same = (a, b) => a?.generation === b?.generation && a?.manifest_sha256 === b?.manifest_sha256;

export function openReleaseStore({ dir, watermark, keyring, channel, exclusion, now = () => Date.now(), faults = () => {} }) {
  if (!path.isAbsolute(dir) || !path.isAbsolute(watermark)) fail("store_path", "absolute paths required");
  const root = stateRoot({ DSI_HOME: dir }), mark = stateRoot({ DSI_HOME: watermark });
  if (mark === root || mark.startsWith(root + path.sep)) fail("watermark_inside_store", "a restore would roll it back too");
  for (const d of ["generations", "notices", "staging"]) fs.mkdirSync(path.join(root, d), { recursive: true, mode: 0o700 });
  fs.mkdirSync(path.dirname(mark), { recursive: true, mode: 0o700 });

  const at = (...p) => path.join(root, ...p);
  const flush = (file, data) => { const fd = fs.openSync(file, "wx", 0o600); try { fs.writeFileSync(fd, data); fs.fsyncSync(fd); } finally { fs.closeSync(fd); } };
  const replace = (file, data) => { const tmp = `${file}.${randomBytes(6).toString("hex")}`; flush(tmp, data); fs.renameSync(tmp, file); };
  const read = (f, code) => { try { return new Uint8Array(fs.readFileSync(f)); } catch (e) { if (e.code === "ENOENT") fail(code); throw e; } };
  const genDir = (g) => at("generations", `g${g.generation}-${g.manifest_sha256}`);
  const isGen = (g) => hasExactly(g, ["generation", "manifest_sha256"]) && Number.isSafeInteger(g.generation) && /^[0-9a-f]{64}$/.test(g.manifest_sha256);

  const EMPTY = { high: null, notice: null };
  function loadMark() {
    if (!fs.existsSync(mark)) {
      if (fs.existsSync(at("active.json")) || fs.readdirSync(at("notices")).length || fs.readdirSync(at("generations")).length) fail("watermark_missing", "cannot prove that this store is current");
      return EMPTY;
    }
    const m = parseCanonical(read(mark, "watermark_missing"), "watermark_corrupt");
    if (!hasExactly(m, ["high", "notice"]) || (m.high !== null && !isGen(m.high)) || (m.notice !== null && !(hasExactly(m.notice, ["sequence", "sha256"]) && /^[0-9a-f]{64}$/.test(m.notice.sha256)))) fail("watermark_corrupt");
    return m;
  }
  const saveMark = (m) => replace(mark, canonical(m));

  function loadNotice(m, { allowExpired = false } = {}) {
    if (!m.notice) fail("notice_missing");
    const v = openEnvelope(read(at("notices", `${m.notice.sha256}.json`), "stale_revocation_state"), { keyring, type: TYPES.notice, at: now() });
    if (v.sha256 !== m.notice.sha256 || v.payload.sequence !== m.notice.sequence) fail("stale_revocation_state");
    return { notice: checkNotice(v.payload, { channel, at: allowExpired ? utcMs(v.payload.issued_at) : now() }), sha256: v.sha256 };
  }

  /** Re-reads and re-verifies a whole generation. */
  function loadGeneration(g) {
    const v = openEnvelope(read(path.join(genDir(g), "envelope.json"), "generation_missing"), { keyring, type: TYPES.manifest, at: now() });
    if (v.sha256 !== g.manifest_sha256 || v.payload.generation !== g.generation) fail("generation_tampered");
    const manifest = checkManifest(v.payload, { channel, at: now() });
    return { manifest, items: manifest.objects.map((o) => checkObject(o, read(path.join(genDir(g), "objects", o.digest.slice(7)), "object_missing"))) };
  }
  function checkObject(entry, bytes) {
    if (!(bytes instanceof Uint8Array) || bytes.length !== entry.size || `sha256:${sha256(bytes)}` !== entry.digest) fail("object_digest_mismatch");
    const record = checkRecord(parseCanonical(bytes, "record_malformed"));
    if (record.record_id !== entry.record_id || canonical(record.provenance) !== canonical(entry.admission)) fail("record_mismatch");
    return { record, digest: entry.digest };
  }
  const active = () => {
    if (!fs.existsSync(at("active.json"))) return null;
    const a = parseCanonical(read(at("active.json"), "no_release"), "active_corrupt");
    return a === null || isGen(a) ? a : fail("active_corrupt");
  };
  const setActive = (g) => replace(at("active.json"), canonical(g));

  function locked(fn) {
    const lock = at("writer.lock");
    try { fs.writeFileSync(lock, String(process.pid), { flag: "wx", mode: 0o600 }); } catch (e) { if (e.code === "EEXIST") fail("store_locked", "remove writer.lock if its process is gone"); throw e; }
    try { return fn(); } finally { fs.rmSync(lock, { force: true }); }
  }

  return {
    /** Applies a signed notice. It takes effect at once, before any release work. */
    applyNotice(bytes) {
      return locked(() => {
        const m = loadMark(), v = openEnvelope(bytes, { keyring, type: TYPES.notice, at: now() });
        const next = { notice: checkNotice(v.payload, { channel, at: now() }), sha256: v.sha256 };
        const file = at("notices", `${v.sha256}.json`);
        // A restored store can lack the current notice. The same signed notice repairs it; an older one does not.
        if (m.notice?.sha256 !== v.sha256) {
          if (m.notice && next.notice.sequence <= m.notice.sequence) fail(next.notice.sequence === m.notice.sequence ? "notice_equivocation" : "notice_rollback");
          checkSuccession(m.notice ? loadNotice(m, { allowExpired: true }) : null, next);
        }
        if (!fs.existsSync(file)) replace(file, bytes);
        faults("notice-written");
        saveMark({ ...m, notice: { sequence: next.notice.sequence, sha256: v.sha256 } });
        const a = active();
        let rolled_back = false;
        if (a && generationRevoked(next.notice, a.generation)) {
          const to = next.notice.rollback_to;
          let ok = false;
          if (to && fs.existsSync(genDir(to))) try { loadGeneration(to); ok = true; } catch { ok = false; }
          setActive(ok ? to : null);
          rolled_back = ok;
        }
        return { sequence: next.notice.sequence, active: active(), rolled_back };
      });
    },

    /** Verifies a release completely in staging, then switches to it with one rename. */
    activate({ envelope, objects }) {
      return locked(() => {
        const m = loadMark(), { notice } = loadNotice(m), v = openEnvelope(envelope, { keyring, type: TYPES.manifest, at: now() });
        const manifest = checkManifest(v.payload, { channel, at: now() }), g = { generation: manifest.generation, manifest_sha256: v.sha256 };
        if (m.high && g.generation < m.high.generation) fail("release_rollback");
        if (m.high && g.generation === m.high.generation && !same(g, m.high)) fail("release_equivocation");
        if (m.high && manifest.previous?.generation === m.high.generation && !same(manifest.previous, m.high)) fail("release_chain_mismatch");
        // A channel that withholds a newer notice cannot also deliver a newer release.
        if (utcMs(manifest.created_at) > utcMs(notice.issued_at) + LIMITS.skew_ms) fail("notice_older_than_release");
        if (generationRevoked(notice, g.generation)) fail("release_revoked");
        saveMark({ ...m, high: g }); // before the objects, so a blocked download cannot be followed by an older release
        if (objects.size !== manifest.objects.length) fail("object_unlisted");
        const items = manifest.objects.map((o) => checkObject(o, objects.get(o.digest.slice(7))));
        const dead = deadRecords(items, notice);
        if (items.some((x) => dead.has(x.record.record_id))) fail("release_contains_revoked");
        for (const f of fs.readdirSync(at("staging"))) fs.rmSync(at("staging", f), { recursive: true, force: true });
        if (!fs.existsSync(genDir(g))) {
          const tmp = at("staging", randomBytes(8).toString("hex"));
          fs.mkdirSync(path.join(tmp, "objects"), { recursive: true, mode: 0o700 });
          flush(path.join(tmp, "envelope.json"), envelope);
          for (const [hex, b] of objects) flush(path.join(tmp, "objects", hex), b);
          faults("staged");
          fs.renameSync(tmp, genDir(g));
        }
        faults("promoted");
        setActive(g);
        return { ...g, records: items.length };
      });
    },

    /**
     * Verified passages for one use, purpose and audience. Every call re-verifies the files.
     * The result carries a state token: recheck() must pass before anything derived from it is shown.
     */
    view({ use = "rag", purpose, audience }) {
      const m = loadMark(), { notice } = loadNotice(m), a = active() ?? fail("no_release");
      if (generationRevoked(notice, a.generation)) fail("release_revoked");
      const { manifest, items } = loadGeneration(a), time = now();
      const passages = [], out = [], all = items.map((x) => passageOf(x.record));
      // Text derived from evaluation material leaks it, so descendants go too.
      const held = new Set(all.filter((p) => excluded(exclusion, p)).map((p) => p.id)), dead = deadRecords(items, notice), tainted = deadRecords(items, notice, held);
      for (const p of all) {
        const reason = dead.has(p.id) ? "revoked" : tainted.has(p.id) ? "evaluation_material" : grantAllows(p.grant, { use, purpose, audience, at: time });
        if (reason) out.push({ id: p.id, reason }); else passages.push(p);
      }
      return { release: { channel, generation: a.generation, manifest_sha256: a.manifest_sha256, expires_at: manifest.expires_at }, notice: { sequence: m.notice.sequence, sha256: m.notice.sha256 }, use, purpose, audience, passages, excluded: out };
    },

    /** IDs from an earlier view that may still be shown. It fails when nothing may be shown at all. */
    recheck(view, ids) {
      const now_ = this.view(view), live = new Map(now_.passages.map((p) => [p.id, p.digest])), was = new Map(view.passages.map((p) => [p.id, p.digest]));
      return { same_state: same(now_.release, view.release) && now_.notice.sha256 === view.notice.sha256, live: ids.filter((id) => live.has(id) && live.get(id) === was.get(id)) };
    },

    /** Record IDs in the active generation that may not be served now. Feed them to the impact map. */
    revoked() {
      const m = loadMark(), { notice } = loadNotice(m, { allowExpired: true }), a = active();
      const named = notice.revoked_records.map((r) => r.record_id);
      return [...new Set([...named, ...(a ? deadRecords(loadGeneration(a).items, notice) : [])])].sort();
    },
    status() { const m = loadMark(); return { active: active(), high: m.high, notice: m.notice }; },
  };
}
