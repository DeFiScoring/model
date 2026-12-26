import test from "node:test";
import assert from "node:assert/strict";
import { execFile, spawnSync } from "node:child_process";
import { generateKeyPairSync, sign } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { currentCandidate, importExport, listCandidates, resolveCitation } from "../../src/intake/importer.mjs";
import { digest, sha256 } from "../../src/lib/canonical.mjs";
import { openEnvelope, sealEnvelope, TYPES } from "../../src/knowledge/release/envelope.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../src/knowledge/release/impact.mjs";
import { admissionSubject, admit } from "../../src/knowledge/release/record.mjs";
import { buildNotice, buildRelease, outdated } from "../../src/knowledge/release/wire.mjs";
import { makeZip } from "../intake/support/zip.mjs";
import { key, makeExport } from "../intake/support/export.mjs";
import { parseMember } from "../../src/intake/parsers/index.mjs";
import { withLock } from "../../src/intake/lock.mjs";
import { killedWriter, LOCK } from "../intake/support/killed-writer.mjs";
import { admitAll, channel, decisionFor, framingFor, grantFor, iso, T0, USE } from "./support/release.mjs";

const HOUR = 3_600_000;
const three = [
  { path: "a.md", data: "Parent text about reserve factors." },
  { path: "b.md", data: "Child text derived from the parent." },
  { path: "c.md", data: "Unrelated text about liquidation." },
];
const parentIn = (records, text) => records.find((r) => r.data.text.startsWith(text));
/** Records with b depending on a. Built by hand, because intake order follows opaque keys. */
function family(ch) {
  const records = admitAll(ch.intake, three);
  const a = parentIn(records, "Parent"), b = parentIn(records, "Child"), c = parentIn(records, "Unrelated");
  b.depends_on = [a.record_id];
  return { records, a, b, c };
}
const texts = (store, o = USE) => store.view(o).passages.map((p) => p.text).sort();
const code = (fn) => { try { fn(); return null; } catch (e) { return e.code; } };

test("a valid release serves text with its document citation, and the citation resolves", (t) => {
  const ch = channel(t), { store } = ch.ready(three);
  const v = store.view(USE);
  assert.equal(v.passages.length, 3); assert.equal(v.release.generation, 1);
  for (const p of v.passages) {
    assert.equal(p.citation.kind, "document"); assert.equal(resolveCitation(ch.intake, p.citation), p.text);
    for (const k of ["repo", "commit", "path", "start_line"]) assert.ok(!(k in p.citation));
  }
});
test("no text without a release, a notice or a valid signature", (t) => {
  const ch = channel(t), store = ch.open(), records = admitAll(ch.intake, three);
  assert.equal(code(() => store.view(USE)), "notice_missing");
  assert.equal(code(() => store.activate(ch.release(records, { keep: false }))), "notice_missing");
  store.applyNotice(ch.notice());
  assert.equal(code(() => store.view(USE)), "no_release");
  const r = ch.release(records), e = JSON.parse(Buffer.from(r.envelope));
  const sig = Buffer.from(e.signature.sig, "base64url"); sig[0] ^= 1;
  const forged = Buffer.from(JSON.stringify({ ...e, signature: { ...e.signature, sig: sig.toString("base64url") } }));
  assert.equal(code(() => store.activate({ ...r, envelope: new Uint8Array(forged) })), "signature_invalid");
  assert.equal(code(() => store.view(USE)), "no_release");
});
test("unknown, revoked, expired, wrongly used and weak keys are refused", (t) => {
  const ch = channel(t), bytes = ch.notice(), k = ch.keyring["test-key"];
  const go = (key) => code(() => openEnvelope(bytes, { keyring: key ? { "test-key": { ...k, ...key } } : {}, type: TYPES.notice, at: ch.time }));
  assert.equal(go({}), null); assert.equal(go(null), "key_unknown"); assert.equal(go({ status: "revoked" }), "key_not_usable");
  assert.equal(go({ identity: "sync" }), "key_wrong_identity"); assert.equal(go({ not_after: "2026-01-02T00:00:00Z" }), "key_outside_window");
  for (const y of ["00".repeat(32), `01${"00".repeat(31)}`, `${"00".repeat(31)}80`, `ec${"ff".repeat(30)}7f`, "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05", "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac03fa", `ee${"ff".repeat(30)}7f`]) assert.equal(go({ public_key: Buffer.from(y, "hex").toString("base64url") }), "key_weak");
  assert.equal(code(() => openEnvelope(bytes, { keyring: ch.keyring, type: TYPES.manifest, at: ch.time })), "envelope_wrong_type");
});
test("a changed byte in any stored file stops all text", (t) => {
  const ch = channel(t), { store } = ch.ready(three);
  const files = fs.readdirSync(path.join(ch.base, "release"), { recursive: true, withFileTypes: true }).filter((f) => f.isFile() && !f.name.endsWith(".lockdb")).map((f) => path.join(f.parentPath, f.name));
  assert.equal(files.length, 5);
  for (const f of files) {
    const good = fs.readFileSync(f), bad = Buffer.from(good); bad[Math.floor(bad.length / 2)] ^= 1;
    fs.writeFileSync(f, bad); assert.throws(() => store.view(USE), `${path.basename(f)} was accepted`);
    fs.writeFileSync(f, good); assert.equal(texts(store).length, 3);
  }
});
test("admission needs a licence, a grant for this source and an independent reviewer", (t) => {
  const ch = channel(t); admitAll(ch.intake, three.slice(0, 1));
  const [c] = listCandidates(ch.intake);
  const go = ({ grant = {}, framing = {}, decision = {}, candidate = c, subject, exclusion = exclusionList({ version: "none" }), resolve = (x) => resolveCitation(ch.intake, x), current = (x) => currentCandidate(ch.intake, x) } = {}) => code(() => {
    const g = grantFor(c.citation.source_id, grant), f = framingFor(framing);
    admit({ simulated: true, candidate, grant: g, framing: f, decision: decisionFor(subject ?? admissionSubject({ candidate, grant: g, framing: f }), decision), decision_id: 1, exclusion, resolve, current, at: "2026-02-01T00:00:00Z" });
  });
  assert.equal(go(), null);
  for (const licence of [null, "", "unknown"]) assert.equal(go({ grant: { licence } }), "licence_missing");
  assert.equal(go({ grant: { source_id: `src_${"0".repeat(32)}` } }), "grant_for_other_source");
  assert.equal(go({ grant: { reviewer: " Rights-Owner" } }), "self_review");
  assert.equal(go({ grant: { expires_at: "2026-01-02T00:00:00Z" } }), "grant_not_in_force");
  assert.equal(go({ decision: { decided_by: { id: "synthetic-exporter", role: "human-owner", kind: "human" } } }), "self_review");
  assert.equal(go({ decision: { decided_by: { id: "actor.model", role: "security-reviewer", kind: "model" } } }), "not_admitted");
  assert.equal(go({ decision: { outcome: "deny" } }), "not_admitted"); assert.equal(go({ subject: { other: true } }), "not_admitted");
  assert.equal(go({ exclusion: null }), "evaluation_material"); assert.equal(go({ exclusion: exclusionList({ version: "1", ids: [c.candidate_id] }) }), "evaluation_material");
});
test("object, text and passage digests are not interchangeable", (t) => {
  const ch = channel(t); admitAll(ch.intake, [{ path: "a.md", data: "\ufeffLine one\r\nLine two" }]);
  const [c] = listCandidates(ch.intake), { object_digest, text_digest } = c.citation;
  assert.notEqual(object_digest, text_digest);
  const go = (candidate, current = (x) => x) => { const grant = grantFor(c.citation.source_id), framing = framingFor(); return code(() => admit({ simulated: true, candidate, grant, framing, decision: decisionFor(admissionSubject({ candidate, grant, framing })), decision_id: 1, exclusion: exclusionList({ version: "none" }), resolve: (x) => resolveCitation(ch.intake, x), current, at: "2026-02-01T00:00:00Z" })); };
  assert.equal(go({ ...c, passage_digest: object_digest }), "passage_digest_mismatch");
  assert.equal(go({ ...c, citation: { ...c.citation, object_digest: text_digest, text_digest: object_digest } }), "citation_does_not_resolve");
  assert.equal(go({ ...c, source_state: "verified" }, (x) => currentCandidate(ch.intake, x)), "candidate_not_current");
});
test("revoking a parent removes every descendant and nothing else", (t) => {
  const ch = channel(t), { records, a } = family(ch), store = ch.open();
  store.applyNotice(ch.notice()); store.activate(ch.release(records));
  ch.time += HOUR;
  store.applyNotice(ch.notice({ records: [{ record_id: a.record_id, reason_code: "incorrect" }] }));
  assert.deepEqual(texts(store), ["Unrelated text about liquidation."]);
  assert.deepEqual(store.view(USE).excluded.map((x) => x.reason), ["revoked", "revoked"]);
  assert.equal(store.revoked().length, 2);
  assert.equal(code(() => store.activate(ch.release(records, { keep: false }))), "release_contains_revoked");
});
test("a source is revoked as a whole", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three);
  ch.time += HOUR;
  store.applyNotice(ch.notice({ sources: [{ source_id: JSON.parse(records[0].data.citation).source_id, reason_code: "rights-withdrawn" }] }, { records }));
  assert.equal(texts(store).length, 2);
});
test("a revocation during a query is seen before the answer is shown", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three);
  const view = store.view(USE), ids = view.passages.map((p) => p.id);
  assert.deepEqual(store.recheck(view, ids), { same_state: true, live: ids });
  ch.time += HOUR; store.applyNotice(ch.notice({ records: [{ record_id: records[0].record_id, reason_code: "poisoned" }] }));
  const r = store.recheck(view, ids);
  assert.equal(r.same_state, false); assert.deepEqual(r.live, ids.filter((id) => id !== records[0].record_id));
});
test("older, equivocating and expired releases and notices are refused", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three);
  const old = ch.release(records, { generation: 1, previous: null, keep: false });
  const first = ch.lastNotice, n1 = sealEnvelope({ type: TYPES.notice, payload: first.notice, ...ch.signer });
  store.activate(ch.release(records.slice(0, 2)));
  assert.equal(texts(store).length, 2);
  assert.equal(code(() => store.activate(old)), "release_rollback");
  assert.equal(code(() => store.activate(ch.release(records, { generation: 2, previous: null, keep: false }))), "release_equivocation");
  ch.time += HOUR; store.applyNotice(ch.notice());
  assert.equal(code(() => store.applyNotice(n1)), "notice_rollback");
  ch.time += 48 * HOUR; assert.equal(code(() => store.view(USE)), "notice_expired");
  ch.time += 240 * HOUR; store.applyNotice(ch.notice()); assert.equal(code(() => store.view(USE)), "manifest_expired");
});
test("a notice may not drop an entry or skip its chain", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three);
  ch.time += HOUR; store.applyNotice(ch.notice({ records: [{ record_id: records[0].record_id, reason_code: "incorrect" }] }));
  const seal = (over) => sealEnvelope({ type: TYPES.notice, payload: { ...ch.lastNotice.notice, sequence: 3, previous_notice_sha256: ch.lastNotice.sha256, ...over }, ...ch.signer });
  assert.equal(code(() => store.applyNotice(seal({ revoked_records: [] }))), "notice_drops_entry");
  assert.equal(code(() => store.applyNotice(seal({ previous_notice_sha256: "0".repeat(64) }))), "notice_chain_mismatch");
  assert.equal(code(() => store.applyNotice(seal({ sequence: 2 }))), "notice_equivocation");
});
test("a revoked generation rolls back only to a named, stored target; otherwise nothing is served", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), g1 = ch.last;
  store.activate(ch.release(records.slice(0, 1)));
  ch.time += HOUR;
  assert.equal(store.applyNotice(ch.notice({ generations: [{ generation: 2, reason_code: "poisoned" }] }, { rollback_to: g1 })).rolled_back, true);
  assert.equal(texts(store).length, 3);
  assert.equal(store.applyNotice(ch.notice({ generations: [{ generation: 1, reason_code: "poisoned" }] })).active, null);
  assert.equal(code(() => store.view(USE)), "no_release");
});
test("a store restored from before a revocation refuses until the current notice is applied again", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), dir = path.join(ch.base, "release"), backup = path.join(ch.base, "backup");
  fs.cpSync(dir, backup, { recursive: true });
  ch.time += HOUR; const current = ch.notice({ records: [{ record_id: records[0].record_id, reason_code: "poisoned" }] });
  store.applyNotice(current);
  fs.rmSync(dir, { recursive: true }); fs.cpSync(backup, dir, { recursive: true });
  const restored = ch.open();
  assert.equal(code(() => restored.view(USE)), "stale_revocation_state");
  restored.applyNotice(current); assert.equal(texts(restored).length, 2);
  fs.rmSync(path.join(ch.base, "mark"), { recursive: true });
  assert.equal(code(() => ch.open().view(USE)), "watermark_missing");
  assert.equal(code(() => ch.open({ watermark: path.join(dir, "mark.json") })), "watermark_inside_store");
});
test("an interrupted activation leaves the earlier release in use", (t) => {
  let stop = null;
  const ch = channel(t, { faults: (s) => { if (s === stop) throw new Error("crash"); } }), { store, records } = ch.ready(three);
  const next = ch.release(records.slice(0, 1));
  for (stop of ["staged", "promoted"]) { assert.throws(() => store.activate(next), /crash/); assert.equal(texts(store).length, 3); }
  stop = null; store.activate(next); assert.equal(texts(store).length, 1);
});
test("missing, extra and swapped objects refuse a release", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), r = ch.release(records.slice(0, 2)), [[k1, v1], [k2, v2]] = [...r.objects];
  assert.equal(code(() => store.activate({ ...r, objects: new Map([[k1, v1]]) })), "object_unlisted");
  assert.equal(code(() => store.activate({ ...r, objects: new Map([[k1, v2], [k2, v1]]) })), "object_digest_mismatch");
  assert.equal(texts(store).length, 3);
});
test("a grant is bound to its use, purpose, audience and dates", (t) => {
  const ch = channel(t), { store } = ch.ready([{ path: "a.md", data: "Quotable, no vectors.", grant: { rights: { embedding: false } } }, { path: "b.md", data: "Short grant.", grant: { expires_at: "2026-02-01T12:00:00Z" } }]);
  assert.equal(texts(store).length, 2);
  assert.deepEqual(texts(store, { ...USE, use: "embedding" }), ["Short grant."]);
  assert.deepEqual(store.view({ ...USE, use: "training" }).excluded.map((x) => x.reason), ["right_not_granted", "right_not_granted"]);
  assert.deepEqual(store.view({ ...USE, purpose: "marketing" }).excluded.map((x) => x.reason), ["purpose_not_granted", "purpose_not_granted"]);
  assert.equal(texts(store, { ...USE, audience: "public" }).length, 0);
  ch.time += 13 * HOUR; assert.deepEqual(texts(store), ["Quotable, no vectors."]);
});
test("evaluation material and what derives from it are never served, and a missing exclusion list serves nothing", (t) => {
  const ch = channel(t), { records, a } = family(ch), store = ch.open();
  store.applyNotice(ch.notice()); store.activate(ch.release(records));
  assert.deepEqual(texts(ch.open({ exclusion: exclusionList({ version: "2", ids: [a.record_id] }) })), ["Unrelated text about liquidation."]);
  assert.equal(texts(ch.open({ exclusion: null })).length, 0);
  assert.equal(texts(ch.open({ exclusion: { isExcluded: () => { throw new Error("x"); } } })).length, 0);
});
test("a release cannot be built with a dangling dependency or an altered record", (t) => {
  const ch = channel(t), { records, b } = family(ch);
  assert.equal(code(() => ch.release([b])), "release_dangling_dependency");
  const r = structuredClone(records[0]); r.data.text += "!";
  assert.equal(code(() => ch.release([r])), "record_malformed");
});
test("a withdrawal reaches chunks, vectors, caches, memories and drafts, also when they arrive late", () => {
  const m = createImpactMap();
  const reg = (id, kind, ...parents) => m.register({ id, kind, parents });
  reg("chunk1", "chunk", "doc.a"); reg("vec1", "embedding", "chunk1"); reg("cache1", "cache", "vec1", "doc.b"); reg("mem1", "memory", "doc.a"); reg("plan1", "plan", "mem1"); reg("answer2", "answer", "doc.b");
  assert.deepEqual(m.withdraw(["doc.a"]), { purge: ["cache1", "chunk1", "vec1"], invalidate: ["mem1"], stale: ["plan1"] });
  assert.ok(m.isLive("answer2") && !m.isLive("vec1") && !m.isLive("never-registered"));
  assert.equal(reg("late", "draft", "doc.a"), "stale"); assert.equal(reg("later", "answer", "mem1"), "stale");
  const s = m.snapshot(); assert.equal(createImpactMap(s).register({ id: "x", kind: "memory", parents: ["doc.a"] }), "invalidate");
  assert.equal(code(() => createImpactMap({ ...s, withdrawn: [] })), "impact_map_corrupt");
});
test("releases and notices are interchangeable with the website's own code", { skip: !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website checkout" }, async (t) => {
  const lib = `${process.env.DSI_WEBSITE_REPO}/tools/intel/lib`;
  const [env, sync, rev] = await Promise.all(["signed-envelope", "sync-client", "revocation"].map((n) => import(`${lib}/${n}.mjs`)));
  const ch = channel(t), records = admitAll(ch.intake, three), nowS = ch.time / 1000;
  const n = await env.verifyEnvelope(ch.notice({ records: [{ record_id: records[0].record_id, reason_code: "incorrect" }] }), { keyring: ch.keyring, expectType: TYPES.notice, nowS });
  assert.ok(n.ok && rev.validateNotice(n.payload, { channel: "synthetic", nowS }).ok);
  const r = ch.release(records), m = await env.verifyEnvelope(r.envelope, { keyring: ch.keyring, expectType: TYPES.manifest, nowS });
  assert.equal(m.payload_sha256, ch.last.manifest_sha256); assert.ok(sync.validateManifest(m.payload, { channel: "synthetic", nowS }).ok);
  for (const o of m.payload.objects) assert.deepEqual(sync.validateRecord(JSON.parse(Buffer.from(r.objects.get(o.digest.slice(7)))), o), { ok: true });
  const pair = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
  const theirs = rev.buildNotice({ channel: "synthetic", issuedAt: iso(ch.time), ttlS: 3600, addRecords: [{ record_id: "doc.x", reason_code: "other" }] });
  const signed = await rev.signNotice(theirs, { privateKey: pair.privateKey, keyId: "web" }), x = (await crypto.subtle.exportKey("jwk", pair.publicKey)).x;
  assert.equal(openEnvelope(signed, { keyring: { web: { ...ch.keyring["test-key"], public_key: x } }, type: TYPES.notice, at: ch.time }).sha256, digest(theirs));
});
test("the same records always give the same release bytes", (t) => {
  const ch = channel(t), records = admitAll(ch.intake, three);
  const go = (rs) => { const { manifest, objects } = buildRelease({ simulated: true, channel: "synthetic", generation: 1, records: rs, created_at: iso(ch.time), expires_at: iso(ch.time + HOUR), release_id: "rel_same" }); return digest(manifest) + sha256([...objects.keys()].sort().join()); };
  assert.equal(go(records), go([...records].reverse()));
});

// Cases from the independent review of this module.
const revoke = (ch, store, add, o) => { ch.time += HOUR; return store.applyNotice(ch.notice(add, o)); };
const parse = (m) => ({ ok: true, result: parseMember(m) });
test("revoking an archive or a parent document reaches what came from it", (t) => {
  const zip = makeZip([{ name: "one.md", data: "Zip one." }, { name: "two.md", data: "Zip two." }]);
  const ch = channel(t), { store, records } = ch.ready([{ path: "z.zip", data: zip }, { path: "parent.md", data: "Parent." }, { path: "kid.md", data: "Kid.", parent_key: key("parent.md") }, { path: "other.md", data: "Other." }]);
  revoke(ch, store, { sources: [{ source_id: key("z.zip"), reason_code: "rights-withdrawn" }] }, { records }); assert.deepEqual(texts(store), ["Kid.", "Other.", "Parent."]);
  revoke(ch, store, { sources: [{ source_id: key("parent.md"), reason_code: "incorrect" }] }, { records }); assert.deepEqual(texts(store), ["Other."]);
  assert.equal(code(() => buildNotice({ channel: "synthetic", issued_at: iso(ch.time), expires_at: iso(ch.time + HOUR), add: { sources: [{ source_id: key("x"), reason_code: "other" }] } })), "revocation_needs_records");
});
test("a revoked generation withdraws its records, and descendants stay withdrawn after a clean release", (t) => {
  const ch = channel(t), { records, a, b, c } = family(ch), store = ch.open(); store.applyNotice(ch.notice()); store.activate(ch.release(records));
  revoke(ch, store, { records: [{ record_id: a.record_id, reason_code: "incorrect" }] }); store.activate(ch.release([c]));
  assert.deepEqual(store.revoked(), [a.record_id, b.record_id].sort());
  revoke(ch, store, { generations: [{ generation: 2, reason_code: "poisoned" }] }); assert.deepEqual(store.revoked(), records.map((r) => r.record_id).sort());
  store.activate(ch.release([c])); assert.deepEqual(store.revoked(), [a.record_id, b.record_id].sort());
});
test("the impact map marks a grandchild that was registered before its parent", () => {
  const m = createImpactMap(); m.withdraw(["doc.a"]); m.register({ id: "answer", kind: "answer", parents: ["memory"] }); assert.equal(m.isLive("answer"), true);
  m.register({ id: "memory", kind: "memory", parents: ["doc.a"] }); assert.equal(m.isLive("answer"), false);
  m.reinstate(["doc.a"]); assert.equal(m.isLive("memory"), false); m.register({ id: "new", kind: "answer", parents: ["doc.a"] }); assert.equal(m.isLive("new"), true);
});
test("an exclusion of a candidate or an archive holds at admission and at every view", (t) => {
  const zip = makeZip([{ name: "one.md", data: "Zip one." }]), ch = channel(t), { records } = ch.ready([{ path: "z.zip", data: zip }, { path: "other.md", data: "Other." }]), id = records.find((r) => r.data.text === "Zip one.").provenance.candidate_id;
  for (const x of [id, key("z.zip")]) assert.deepEqual(texts(ch.open({ exclusion: exclusionList({ version: "1", ids: [x] }) })), ["Other."]);
  assert.throws(() => admitAll(channel(t).intake, [{ path: "z.zip", data: zip }], { exclusion: exclusionList({ version: "1", ids: [key("z.zip")] }) }), { code: "evaluation_material" });
  assert.throws(() => admitAll(channel(t).intake, [{ path: "holdout/answers.md", data: "THE ANSWER" }]), { code: "evaluation_material" });
});
test("restoring only the store never brings back an older release", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), dir = path.join(ch.base, "release"), backup = path.join(ch.base, "backup"); fs.cpSync(dir, backup, { recursive: true });
  store.activate(ch.release(records.slice(0, 1))); fs.rmSync(dir, { recursive: true }); fs.cpSync(backup, dir, { recursive: true }); assert.equal(code(() => ch.open().view(USE)), "generation_missing");
});
test("a passage that was withheld or corrected after listing is refused, and its record is reported", (t) => {
  const ch = channel(t), [record] = admitAll(ch.intake, [{ path: "a.md", data: "Now withheld." }]), [c] = listCandidates(ch.intake); assert.deepEqual(outdated([record], listCandidates(ch.intake)), []); assert.equal(record.data.access_class, "programme-internal");
  importExport({ store: ch.intake, parse, ...makeExport([{ path: "a.md", data: "Now withheld.", access_class: "withheld" }], { id: "syn-2", at: "2026-01-12T00:00:00Z" }) });
  const grant = grantFor(c.citation.source_id), framing = framingFor(); assert.equal(code(() => admit({ simulated: true, candidate: c, grant, framing, decision: decisionFor(admissionSubject({ candidate: c, grant, framing })), decision_id: 1, exclusion: exclusionList({ version: "none" }), resolve: (x) => resolveCitation(ch.intake, x), current: (x) => currentCandidate(ch.intake, x), at: iso(ch.time) })), "candidate_not_current");
  assert.deepEqual(outdated([record], listCandidates(ch.intake)).map((x) => x.record_id), [record.record_id]);
});
test("a revocation can be applied after the old key was revoked, after damage and after a kill", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), pair = generateKeyPairSync("ed25519"), good = sealEnvelope({ type: TYPES.notice, payload: ch.lastNotice.notice, ...ch.signer });
  const file = path.join(ch.base, "release", "notices", `${ch.lastNotice.sha256}.json`); fs.writeFileSync(file, "damaged"); assert.throws(() => store.view(USE)); store.applyNotice(good); assert.equal(texts(store).length, 3);
  killedWriter(path.join(ch.base, "release", "writer.lockdb"));
  ch.keyring["test-key"].status = "revoked"; ch.keyring["new-key"] = { ...ch.keyring["test-key"], status: "active", public_key: pair.publicKey.export({ format: "jwk" }).x }; ch.signer.key_id = "new-key"; ch.signer.sign = (m) => sign(null, m, pair.privateKey);
  revoke(ch, store, { records: [{ record_id: records[0].record_id, reason_code: "compromised-key" }] }); assert.deepEqual(store.revoked(), [records[0].record_id]); assert.throws(() => store.view(USE), { code: "key_not_usable" });
  store.activate(ch.release(records.slice(1))); assert.equal(texts(store).length, 2);
});
test("a running writer keeps its lock, against this process and another one", (t) => {
  const lock = path.join(channel(t).base, "x.lockdb"), other = () => spawnSync(process.execPath, ["--no-warnings", "--input-type=module", "-e", `import { withLock } from ${JSON.stringify(LOCK)}; try { withLock(${JSON.stringify(lock)}, () => console.log("in")); } catch (e) { console.log(e.code); }`], { encoding: "utf8" }).stdout.trim();
  withLock(lock, () => { assert.equal(code(() => withLock(lock, () => {})), "store_locked"); assert.equal(other(), "store_locked"); }); assert.equal(other(), "in"); assert.equal(withLock(lock, () => 7), 7); assert.throws(() => withLock(lock, () => { throw new Error("x"); }), /x/); assert.equal(withLock(lock, () => 8), 8);
  fs.writeFileSync(lock, "not a lock ".repeat(200)); assert.equal(code(() => withLock(lock, () => {})), "store_lock_damaged");
});
test("many writers never overlap", async (t) => {
  const dir = channel(t).base, script = `import fs from "node:fs"; import { withLock } from ${JSON.stringify(LOCK)}; const [d] = process.argv.slice(1), end = Date.now() + 700; let n = 0; while (Date.now() < end) { try { withLock(d + "/x.lockdb", () => { fs.writeFileSync(d + "/inside", "", { flag: "wx" }); fs.rmSync(d + "/inside"); n++; }); } catch (e) { if (e.code !== "store_locked") { console.log("OVERLAP " + e.code); process.exit(1); } } } console.log(n);`;
  const out = await Promise.all([1, 2, 3].map(() => new Promise((ok) => execFile(process.execPath, ["--no-warnings", "--input-type=module", "-e", script, dir], (_e, stdout) => ok(stdout.trim()))))); assert.ok(out.every((x) => /^\d+$/.test(x)), out.join()); assert.ok(out.reduce((s, x) => s + Number(x), 0) > 10);
});
test("an emoji at the cut and source code about surrogates do not break a release", (t) => {
  const data = [`${"a".repeat(199)}\u{1f600} tail`, 'if (x === "\\ud83d") return;'], { store } = channel(t).ready(data.map((d, i) => ({ path: `${i}.md`, data: d }))); assert.deepEqual(texts(store), [...data].sort());
});
// Cases from the second independent review.
test("a record with an outdated label is reported, only that version is revoked, and it can be admitted again", (t) => {
  const member = { path: "a.md", data: "Labelled text." }, ch = channel(t), { store, records: [r] } = ch.ready([member, { path: "p.md", data: "Parent." }]); let n = 11;
  const relabel = (o) => { importExport({ store: ch.intake, parse, ...makeExport([{ ...member, ...o }], { id: `syn-l${++n}`, at: `2026-01-${n}T00:00:00Z` }) }); return outdated([r], listCandidates(ch.intake)); };
  for (const o of [{ access_class: "restricted" }, { eval_holdout: true }, { source_state: "rejected" }, { parent_key: key("p.md") }]) assert.match(relabel(o)[0]?.digest ?? "", /^sha256:/, JSON.stringify(o)); assert.deepEqual(relabel({}), []);
  revoke(ch, store, { records: relabel({ source_state: "rejected" }) }); assert.deepEqual(texts(store), ["Parent."]); assert.deepEqual(store.revoked(), [r.record_id]);
  const again = admitAll(ch.intake, [{ ...member, source_state: "rejected" }], { exportId: "syn-again" }).filter((x) => x.record_id === r.record_id); assert.equal(again.length, 1); store.activate(ch.release(again)); assert.deepEqual(texts(store), ["Labelled text."]); assert.deepEqual(store.revoked(), []);
});
test("an expired notice and a damaged object are repaired by the same signed files, and a lost generation is reported", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), dir = path.join(ch.base, "release"), first = sealEnvelope({ type: TYPES.notice, payload: ch.lastNotice.notice, ...ch.signer }), file = path.join(dir, "notices", `${ch.lastNotice.sha256}.json`);
  const again = ch.release(records, { generation: 1, previous: null }), gen = path.join(dir, "generations", fs.readdirSync(path.join(dir, "generations"))[0]), obj = path.join(gen, "objects", fs.readdirSync(path.join(gen, "objects"))[0]); fs.writeFileSync(obj, "damaged"); assert.throws(() => store.view(USE)); store.activate(again); assert.equal(texts(store).length, 3);
  ch.time += 72 * 3_600_000; fs.writeFileSync(file, "damaged"); assert.equal(code(() => store.applyNotice(ch.notice({}, { previous: ch.lastNotice }))), "envelope_malformed"); store.applyNotice(first); revoke(ch, store, { records: [{ record_id: records[0].record_id, reason_code: "incorrect" }] }); assert.deepEqual(store.revoked(), [records[0].record_id]);
  store.activate(ch.release(records.slice(1), { generation: 2 })); fs.rmSync(gen, { recursive: true }); assert.equal(code(() => store.revoked()), "generation_missing");
});
test("revoking an unknown source is refused, and a repeated parent registers twice without a change", (t) => {
  const { records } = channel(t).ready(three); assert.throws(() => buildNotice({ channel: "synthetic", issued_at: iso(T0), expires_at: iso(T0 + 3_600_000), records, add: { sources: [{ source_id: key("nowhere"), reason_code: "other" }] } }), { code: "revocation_matches_nothing" });
  const m = createImpactMap(); for (let i = 0; i < 2; i++) m.register({ id: "x", kind: "answer", parents: ["p", "p"] }); assert.equal(m.isLive("x"), true);
});
test("the signed files of any earlier generation repair it, and change nothing else", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), first = ch.release(records, { generation: 1, previous: null }), dir = path.join(ch.base, "release", "generations"), [old] = fs.readdirSync(dir);
  revoke(ch, store, { records: [{ record_id: records[0].record_id, reason_code: "incorrect" }] }); store.activate(ch.release(records.slice(1), { generation: 2 })); const before = store.status(); ch.time += 1; fs.rmSync(path.join(dir, old), { recursive: true });
  assert.equal(store.activate(first).repaired, true); assert.deepEqual(store.status(), before); assert.deepEqual(store.revoked(), [records[0].record_id]); assert.equal(code(() => store.activate(first)), "release_rollback");
});
test("a repair with a wrong signature is replaced by the correct file", (t) => {
  const ch = channel(t), { store, records } = ch.ready(three), first = ch.release(records, { generation: 1, previous: null }), dir = path.join(ch.base, "release", "generations"), [old] = fs.readdirSync(dir); store.activate(ch.release(records.slice(1), { generation: 2 })); fs.rmSync(path.join(dir, old), { recursive: true });
  const forged = sealEnvelope({ type: TYPES.manifest, payload: first.manifest, key_id: "test-key", sign: () => Buffer.alloc(64) }); store.activate({ ...first, envelope: forged }); assert.equal(store.activate(first).repaired, true); assert.ok(fs.readFileSync(path.join(dir, old, "envelope.json")).equals(Buffer.from(first.envelope)));
});
test("an authenticator proves who decided, and registered names catch a second spelling", (t) => {
  const ch = channel(t); admitAll(ch.intake, three.slice(0, 1));
  const [c] = listCandidates(ch.intake), grant = grantFor(c.citation.source_id), framing = framingFor(), decision = decisionFor(admissionSubject({ candidate: c, grant, framing }));
  const go = (o) => code(() => admit({ simulated: true, candidate: c, grant, framing, decision, decision_id: 1, exclusion: exclusionList({ version: "none" }), resolve: (x) => resolveCitation(ch.intake, x), current: (x) => currentCandidate(ch.intake, x), at: "2026-02-01T00:00:00Z", ...o }));
  let seen = null; const authenticate = (e, context) => { seen = context; if (e.proof !== true) throw Object.assign(new Error("bad"), { code: "signature_invalid" }); return e.decision; };
  assert.equal(go({ authenticate }), "signature_invalid");
  assert.equal(go({ authenticate, decision: { proof: true, decision } }), null);
  assert.deepEqual([seen.purpose, seen.at], ["knowledge_admit", "2026-02-01T00:00:00Z"]); assert.deepEqual(seen.subject, admissionSubject({ candidate: c, grant, framing }));
  const ids = { [decision.decided_by.id]: "p.reviewer", [c.exported_by]: "p.exporter", [grant.granted_by]: "p.owner", [grant.reviewer]: "p.rights" };
  assert.equal(go({ principal: (n) => ids[n] ?? null }), null);
  for (const name of [c.exported_by, grant.granted_by]) assert.equal(go({ principal: (n) => (n === name ? "p.reviewer" : ids[n] ?? null) }), "self_review");
  assert.equal(go({ principal: () => null }), "person_not_registered"); assert.equal(go({ principal: (n) => (n === grant.reviewer ? "p.exporter" : ids[n] ?? null) }), "self_review", "the exporter checked the rights"); assert.equal(go({ principal: (n) => (n === grant.reviewer ? null : ids[n] ?? null) }), "person_not_registered");
});
test("a revocation with a misspelled field is refused and not signed as an empty notice", (t) => {
  const ch = channel(t), id = { record_id: "doc.x", reason_code: "incorrect" };
  for (const add of [{ revoked_records: [id] }, { records: id }, { records: [{ id: "doc.x", reason_code: "incorrect" }] }, { records: [{ record_id: "doc.x", reason: "incorrect" }] }, { sources: [{ source: "src_x", reason_code: "incorrect" }] }, null]) assert.equal(code(() => ch.notice(add)), "revocation_malformed", JSON.stringify(add));
});
test("a notice needs text for each ID and digest, and takes no unknown argument", (t) => {
  const ch = channel(t), D = `sha256:${"a".repeat(64)}`, one = (o) => code(() => ch.notice({ records: [{ record_id: "doc.x", reason_code: "incorrect", ...o }] }));
  for (const o of [{ record_id: null }, { record_id: ["doc.x"] }, { record_id: true }, { digest: [D] }]) assert.equal(one(o), "notice_malformed", JSON.stringify(o));
  assert.equal(one({ digest: D }), null); const { records } = channel(t).ready(three); assert.equal(code(() => ch.notice({ records: [{ record_id: "doc.typo", reason_code: "incorrect" }] }, { records })), "revocation_matches_nothing"); assert.equal(code(() => ch.notice({ records: [{ record_id: records[0].record_id, reason_code: "incorrect" }] }, { records })), null); assert.equal(code(() => ch.notice({}, { adds: { records: [] } })), "revocation_malformed"); assert.equal(code(() => ch.notice({})), null, "a renewal revokes nothing new");
});
