// The approved sources of a dossier: released research (#8), reviewed engineering memory (#27) and the code of the base commit (#9).
// Everything is opened for reading. A source that cannot be opened stops the command. It never counts as "nothing found".
import { existsSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { compare, digest, sha256 } from "../../lib/canonical.mjs";
import { DsiError, fail } from "../../lib/errors.mjs";
import { problems } from "../../contracts/index.mjs";
import { listTree, readBlobs } from "../../git/objects.mjs";
import { exclusionList } from "../../knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../knowledge/release/impact.mjs";
import { openReleaseStore } from "../../knowledge/release/store.mjs";
import { openMemory, revocationsOf } from "../../memory/store.mjs";
import { codePool } from "../../retrieval/code-pool.mjs";
import { createRetriever } from "../../retrieval/retriever.mjs";

export const SOURCES = "dsi.engineering-sources.v1";
export const EVIDENCE = "dsi.engineering-evidence.v1";
const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
const only = (x, keys, what) => { if (!isObj(x) || Object.keys(x).some((k) => !keys.includes(k)) || keys.some((k) => !Object.hasOwn(x, k))) fail("usage", "sources_not_valid", what); return x; };
const readable = (file) => { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return fail("unavailable", "sources_not_readable"); } };
/** These stores create a missing directory. A typing error would then look like an empty memory. */
const present = (dir, what) => (typeof dir === "string" && path.isAbsolute(dir) && existsSync(dir) && statSync(dir).isDirectory() ? dir : fail("unavailable", "source_not_found", what));

/**
 * config: { schema, release: { dir, watermark, keyring, channel, purpose, audience }, exclusions, memory: { attempts, verified, watermarks } or null }
 * `keyring` and `exclusions` are files. `exclusions` holds the opaque IDs of evaluation material: { version, ids, digests, families }.
 * @returns { documents, exclusion, memory } for collectEvidence() and prepareWork()
 */
export function openSources(config, { now = () => Date.now() } = {}) {
  const c = only(config, ["schema", "release", "exclusions", "memory"], "fields");
  if (c.schema !== SOURCES) fail("usage", "sources_not_valid", "schema");
  const r = only(c.release, ["dir", "watermark", "keyring", "channel", "purpose", "audience"], "release"), list = only(readable(c.exclusions), ["version", "ids", "digests", "families"], "exclusions");
  if (typeof list.version !== "string" || !["ids", "digests", "families"].every((k) => Array.isArray(list[k]) && list[k].every((x) => typeof x === "string"))) fail("usage", "sources_not_valid", "exclusions");
  const exclusion = exclusionList(list);
  const store = openReleaseStore({ dir: present(r.dir, "release"), watermark: r.watermark, keyring: readable(r.keyring), channel: r.channel, exclusion, now });
  let memory = null;
  if (c.memory !== null) {
    const m = only(c.memory, ["attempts", "verified", "watermarks"], "memory"); for (const k of Object.keys(m)) present(m[k], k);
    memory = openMemory({ ...m, impact: createImpactMap(), revocations: revocationsOf(store), exclusion, now });
    memory.refresh();
  }
  return { documents: { store, purpose: r.purpose, audience: r.audience }, exclusion, memory };
}

/** The files of the index, read from Git objects. */
const reader = (clone, commit) => (paths) => { const want = new Set(paths), rows = listTree(clone, commit).filter((e) => want.has(e.path)), blobs = readBlobs(clone, rows.map((e) => e.oid)); return new Map(rows.map((e) => [e.path, blobs.get(e.oid)])); };
const words = (text) => text.replace(/[^\p{L}\p{N}_ -]+/gu, " ").replace(/\s+/g, " ").trim().slice(0, 500);
/** One question from the issue title and one for each target name. Only words, so that the text of an issue cannot carry a filter or a command. */
export const questionsOf = ({ title, targets }) => [...new Set([title, ...targets.map((t) => { const [p, symbol] = t.split("#"); return symbol ?? path.posix.basename(p).replace(/\.[^.]*$/, ""); })].map(words))].filter(Boolean).slice(0, 6);

/**
 * Asks the retrieval interface (#12). The result names passages and holds no text, because a dossier is kept longer than an
 * approval. `retriever` is for a host that has its own. Any status except "ok" is an abstention with its reason.
 */
export async function collectEvidence({ index, clone, title, targets, as_of, sources = null, retriever = null, k = 6 }) {
  const base = { schema: EVIDENCE, revision: index.commit, as_of }, none = (reason) => ({ ...base, known: false, reason, release: null, questions_digest: null, passages: [], excluded: 0 });
  if (!sources && !retriever) return none("sources_not_supplied");
  const r = retriever ?? createRetriever({ documents: sources.documents, code: codePool({ index, read: reader(clone, index.commit) }), exclusion: sources.exclusion });
  const questions = questionsOf({ title, targets }), questions_digest = digest(questions), found = new Map(), refusals = []; let release = null, excluded = 0;
  for (const query of questions) {
    const a = await r.search({ query, revision: index.commit, as_of, k });
    if (a?.status !== "ok") { refusals.push(typeof a?.code === "string" && /^[a-z_]{1,60}$/.test(a.code) ? a.code : "retrieval_not_valid"); continue; }
    if (a.revision !== index.commit) fail("drift", "evidence_of_another_revision");
    if (release && digest(a.release) !== digest(release)) fail("drift", "release_changed_between_questions");
    release = a.release ?? null; excluded = Math.max(excluded, a.excluded.length);
    for (const p of a.passages) {
      if (typeof p?.text !== "string" || sha256(p.text) !== p.digest || problems("citation", p.source).length) fail("refused", "evidence_not_valid");
      // A dispute or a warning in one answer stays, whatever another answer says.
      const old = found.get(p.id), row = { id: p.id, kind: p.kind, source: p.source, digest: p.digest, state: p.state, trust: p.trust, supported: p.supported === true, disputed: p.disputed === true, injection_suspect: p.injection_suspect === true };
      found.set(p.id, old ? { ...row, supported: old.supported || row.supported, disputed: old.disputed || row.disputed, injection_suspect: old.injection_suspect || row.injection_suspect } : row);
    }
  }
  // A record can be withdrawn between two questions, so each one is looked up again at the end.
  if (typeof r.resolve === "function") for (const p of [...found.values()]) {
    let now; try { now = r.resolve(p.source, { as_of }); } catch (e) { if (!(e instanceof DsiError)) throw e; now = null; }
    if (!now?.ok || now.digest !== p.digest) { found.delete(p.id); excluded += 1; if (!found.size) refusals.unshift("evidence_was_withdrawn"); }
  }
  if (!found.size) return { ...none(refusals[0] ?? "no_question"), questions_digest };
  return { ...base, known: true, reason: null, release, questions_digest, passages: [...found.values()].sort((a, b) => compare(a.id, b.id)), excluded };
}

/** Why evidence cannot be part of a dossier for this commit and time, or null. */
export function evidenceProblem(e, { commit, as_of }) {
  if (!isObj(e) || e.schema !== EVIDENCE || !Array.isArray(e.passages)) return "evidence_not_valid";
  if (e.revision !== commit) return "evidence_of_another_revision";
  if (e.as_of !== as_of) return "evidence_of_another_time";
  if (e.passages.some((p) => "text" in p || !/^[0-9a-f]{64}$/.test(p.digest) || problems("citation", p.source).length || (p.source.kind === "git" && p.source.commit !== commit))) return "evidence_not_valid";
  return null;
}

/**
 * The text of the passages again, right before somebody uses it. What was withdrawn since is left out and named.
 * Rejected, superseded, proposed and suspicious passages are for a person only.
 */
export function currentPassages(evidence, { resolve, as_of }) {
  const usable = [], gone = [];
  for (const p of evidence?.passages ?? []) {
    if (!p.supported || p.disputed || p.injection_suspect || p.kind === "proposal" || !["current", "verified"].includes(p.state)) continue;
    let now; try { now = resolve(p.source, { as_of }); } catch (e) { if (!(e instanceof DsiError)) throw e; now = null; }
    if (now?.ok && now.digest === p.digest && sha256(now.text) === p.digest) usable.push({ id: p.id, kind: p.kind, text: now.text }); else gone.push(p.id);
  }
  return { usable, gone };
}
