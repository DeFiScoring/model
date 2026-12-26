// Local store of signed releases. Text leaves it only through view(), and only while the signature, the
// manifest, every object digest, the applied revocation notice, the grant and the evaluation exclusion hold.
//
//   generations/g<N>-<sha>/{envelope.json,objects/<sha>}   staged elsewhere, then renamed
//   notices/<sha>.json                                     signed revocation notices
//   <watermark>                                            the active generation, and the highest generation
//                                                          and notice ever accepted. One rename switches all three
//
// The watermark lives outside this directory. A store restored from an old backup cannot bring back an old release.
import fs from "node:fs";
import path from "node:path";
import { randomBytes } from "node:crypto";
import { stateRoot } from "../../lib/state-dir.mjs";
import { canonical, fail, hasExactly, sha256, utcMs } from "../../intake/kit.mjs";
import { withLock } from "../../intake/lock.mjs";
import { openEnvelope, parseCanonical, readPinned, TYPES } from "./envelope.mjs";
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

  const EMPTY = { active: null, high: null, notice: null, released: [] };
  function loadMark() {
    if (!fs.existsSync(mark)) {
      if (fs.readdirSync(at("notices")).length || fs.readdirSync(at("generations")).length) fail("watermark_missing", "cannot prove that this store is current");
      return EMPTY;
    }
    const m = parseCanonical(read(mark, "watermark_missing"), "watermark_corrupt");
    if (!hasExactly(m, ["active", "high", "notice", "released"]) || !Array.isArray(m.released) || !m.released.every(isGen) || [m.active, m.high].some((g) => g !== null && !isGen(g)) || (m.notice !== null && !(hasExactly(m.notice, ["sequence", "sha256"]) && /^[0-9a-f]{64}$/.test(m.notice.sha256)))) fail("watermark_corrupt");
    return m;
  }
  const saveMark = (m) => replace(mark, canonical(m));

  /** The applied notice. history: only to compare with it or to list what it revoked, so its age and key do not matter. */
  function loadNotice(m, { history = false } = {}) {
    if (!m.notice) fail("notice_missing");
    if (history) {
      const payload = readPinned(read(at("notices", `${m.notice.sha256}.json`), "stale_revocation_state"), { type: TYPES.notice, sha256: m.notice.sha256 });
      return { notice: checkNotice(payload, { channel, at: utcMs(payload.issued_at) }), sha256: m.notice.sha256 };
    }
    const v = openEnvelope(read(at("notices", `${m.notice.sha256}.json`), "stale_revocation_state"), { keyring, type: TYPES.notice, at: now() });
    if (v.sha256 !== m.notice.sha256 || v.payload.sequence !== m.notice.sequence) fail("stale_revocation_state");
    return { notice: checkNotice(v.payload, { channel, at: now() }), sha256: v.sha256 };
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
    // A signature proves who sent the release, and not that a person admitted the record. Test records stay in the test channel.
    if (channel !== "synthetic" && record.data.decision_checked !== true) fail("admission_not_proven");
    return { record, digest: entry.digest };
  }
  /** Every generation on disk, for finding what was once served. The directory name pins the content. */
  function everReleased(m) {
    const names = fs.readdirSync(at("generations")).sort();
    // A lost generation would make the list of revoked records shorter without a word.
    if (m.released.some((g) => !names.includes(path.basename(genDir(g))))) fail("generation_missing", "restore it from a backup");
    return names.map((name) => {
      const [, n, manifest_sha256] = /^g(\d+)-([0-9a-f]{64})$/.exec(name) ?? fail("generation_tampered"), g = { generation: Number(n), manifest_sha256 };
      const manifest = readPinned(read(path.join(genDir(g), "envelope.json"), "generation_missing"), { type: TYPES.manifest, sha256: manifest_sha256 });
      return { ...g, items: manifest.objects.map((o) => checkObject(o, read(path.join(genDir(g), "objects", o.digest.slice(7)), "object_missing"))) };
    });
  }
  const locked = (fn) => withLock(at("writer.lockdb"), fn);

  /** Puts a lost or damaged file of the applied notice back, also after it expired. Its digest is known, so nothing else fits. */
  function repairNotice(m, bytes) {
    const intact = (b) => { try { readPinned(b, { type: TYPES.notice, sha256: m.notice.sha256 }); return true; } catch { return false; } }, file = at("notices", `${m.notice.sha256}.json`);
    if (!intact(bytes) || (fs.existsSync(file) && intact(fs.readFileSync(file)))) return false;
    replace(file, bytes);
    return true;
  }

  /** Restores the damaged or lost files of any generation that was active once. It changes nothing else. Returns the generation, or null. */
  function repairGeneration(m, { envelope, objects }) {
    const pinned = (b, g) => { try { return readPinned(b, { type: TYPES.manifest, sha256: g.manifest_sha256 }); } catch { return null; } };
    const g = m.released.find((x) => pinned(envelope, x)), manifest = g && pinned(envelope, g);
    if (!g) return null;
    const load = (get) => manifest.objects.forEach((o) => checkObject(o, get(o.digest.slice(7))));
    const signed = (b) => { try { openEnvelope(b, { keyring, type: TYPES.manifest, at: now() }); return true; } catch { return false; } };
    try { const have = fs.readFileSync(path.join(genDir(g), "envelope.json")); if (pinned(have, g) && (signed(have) || !signed(envelope))) { load((hex) => fs.readFileSync(path.join(genDir(g), "objects", hex))); return null; } } catch { /* damaged or lost */ }
    if (objects.size !== manifest.objects.length) fail("object_unlisted");
    load((hex) => objects.get(hex));
    place(g, { envelope, objects });
    return { ...g, records: objects.size, repaired: true };
  }
  function place(g, { envelope, objects }) {
    const tmp = at("staging", randomBytes(8).toString("hex"));
    fs.mkdirSync(path.join(tmp, "objects"), { recursive: true, mode: 0o700 });
    flush(path.join(tmp, "envelope.json"), envelope);
    for (const [hex, b] of objects) flush(path.join(tmp, "objects", hex), b);
    faults("staged");
    if (fs.existsSync(genDir(g))) fs.renameSync(genDir(g), `${tmp}-damaged`);
    fs.renameSync(tmp, genDir(g));
  }

  return {
    /** Applies a signed notice. It takes effect at once, before any release work. */
    applyNotice(bytes) {
      return locked(() => {
        const m = loadMark();
        if (m.notice && repairNotice(m, bytes)) return { sequence: m.notice.sequence, active: m.active, rolled_back: false };
        const v = openEnvelope(bytes, { keyring, type: TYPES.notice, at: now() });
        const next = { notice: checkNotice(v.payload, { channel, at: now() }), sha256: v.sha256 };
        const file = at("notices", `${v.sha256}.json`);
        // A restored store can lack the current notice. The same signed notice repairs it; an older one does not.
        if (m.notice?.sha256 !== v.sha256) {
          if (m.notice && next.notice.sequence <= m.notice.sequence) fail(next.notice.sequence === m.notice.sequence ? "notice_equivocation" : "notice_rollback");
          checkSuccession(m.notice ? loadNotice(m, { history: true }) : null, next);
        }
        if (!fs.existsSync(file) || !fs.readFileSync(file).equals(Buffer.from(bytes))) replace(file, bytes);
        faults("notice-written");
        let a = m.active, rolled_back = false;
        if (a && generationRevoked(next.notice, a.generation)) {
          const to = next.notice.rollback_to;
          let ok = false;
          if (to && fs.existsSync(genDir(to))) try { loadGeneration(to); ok = true; } catch { ok = false; }
          a = ok ? { generation: to.generation, manifest_sha256: to.manifest_sha256 } : null;
          rolled_back = ok;
        }
        saveMark({ ...m, active: a, notice: { sequence: next.notice.sequence, sha256: v.sha256 } });
        return { sequence: next.notice.sequence, active: a, rolled_back };
      });
    },

    /** Verifies a release completely in staging, then switches to it with one rename. */
    activate({ envelope, objects }) {
      return locked(() => {
        const m = loadMark(), repaired = repairGeneration(m, { envelope, objects });
        if (repaired) return repaired;
        const { notice } = loadNotice(m), v = openEnvelope(envelope, { keyring, type: TYPES.manifest, at: now() });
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
        // Files of this release that were damaged are replaced as a whole.
        const whole = () => { try { loadGeneration(g); return true; } catch { return false; } };
        if (!whole()) place(g, { envelope, objects });
        faults("promoted");
        saveMark({ ...m, active: g, high: g, released: [...m.released.filter((x) => !same(x, g)), g] });
        return { ...g, records: items.length };
      });
    },

    /**
     * Verified passages for one use, purpose and audience. Every call re-verifies the files.
     * The result carries a state token: recheck() must pass before anything derived from it is shown.
     */
    view({ use = "rag", purpose, audience }) {
      const m = loadMark(), { notice } = loadNotice(m), a = m.active ?? fail("no_release");
      if (generationRevoked(notice, a.generation)) fail("release_revoked");
      const { manifest, items } = loadGeneration(a), time = now();
      const passages = [], out = [], hidden = [], all = items.map((x) => passageOf(x.record));
      // Text derived from evaluation material leaks it, so descendants go too.
      const held = new Set(all.filter((p) => excluded(exclusion, p)).map((p) => p.id)), dead = deadRecords(items, notice), tainted = deadRecords(items, notice, held);
      for (const p of all) {
        const reason = dead.has(p.id) ? "revoked" : tainted.has(p.id) ? "evaluation_material" : grantAllows(p.grant, { use, purpose, audience, at: time });
        if (!reason) { passages.push(p); continue; }
        out.push({ id: p.id, reason });
        // Lets a reader say that a claim is disputed or was replaced, without the text. Evaluation material leaves no trace.
        if (reason !== "evaluation_material") hidden.push({ id: p.id, reason, valid_from: p.valid_from, supersedes: p.supersedes, claim: p.claim, stance: p.stance });
      }
      return { release: { channel, generation: a.generation, manifest_sha256: a.manifest_sha256, expires_at: manifest.expires_at }, notice: { sequence: m.notice.sequence, sha256: m.notice.sha256 }, use, purpose, audience, passages, hidden, excluded: out };
    },

    /** IDs from an earlier view that may still be shown. It fails when nothing may be shown at all. */
    recheck(view, ids) {
      const now_ = this.view(view), live = new Map(now_.passages.map((p) => [p.id, p.digest])), was = new Map(view.passages.map((p) => [p.id, p.digest]));
      return { same_state: same(now_.release, view.release) && now_.notice.sha256 === view.notice.sha256, live: ids.filter((id) => live.has(id) && live.get(id) === was.get(id)) };
    },

    /**
     * Records that were released once and may not be used now: named ones, their descendants in any generation, and
     * the content of a revoked generation. A record that the active release serves is left out, unless it is named.
     * Feed the list to the impact map.
     */
    revoked() {
      const m = loadMark(), { notice } = loadNotice(m, { history: true }), out = new Set(), live = new Set();
      for (const g of everReleased(m)) {
        const dead = deadRecords(g.items, notice), whole = generationRevoked(notice, g.generation);
        for (const { record } of g.items) if (whole || dead.has(record.record_id)) out.add(record.record_id); else if (same(g, m.active)) live.add(record.record_id);
      }
      for (const id of live) out.delete(id);
      for (const r of notice.revoked_records) if (r.digest === null) out.add(r.record_id);
      return [...out].sort();
    },
    status() { const m = loadMark(); return { active: m.active, high: m.high, notice: m.notice }; },
  };
}
