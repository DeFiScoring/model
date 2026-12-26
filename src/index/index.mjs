// Builds and updates a revision-pinned code index from Git objects. Nothing in the revision is executed.
import { digest, compare } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { listTree, readBlobs, resolveCommit } from "../git/objects.mjs";
import { DEFAULT_POLICY, compilePolicy } from "./policy.mjs";
import { EXTRACTOR, extractFacts } from "./facts.mjs";
import { link } from "./link.mjs";
import { isIntact } from "./store.mjs";

export { EXTRACTOR };

/** Selects files, then extracts facts for each blob that `reuse` does not already cover. */
function collect(repo, commit, policy, reuse) {
  const p = compilePolicy(policy);
  const files = {};
  const excluded = [];
  const wanted = [];
  for (const e of listTree(repo, commit)) {
    const reason = e.path === "__proto__" ? "unsafe-path" : p.excluded(e);
    if (reason) { excluded.push({ path: e.path, reason }); continue; }
    const language = p.language(e.path);
    files[e.path] = { blob: e.oid, bytes: e.bytes, language };
    if (language) wanted.push(e.path);
  }
  const facts = {};
  const fresh = [];
  for (const path of wanted) {
    const old = reuse && Object.hasOwn(reuse.files, path) && reuse.files[path].blob === files[path].blob ? reuse.facts[path] : undefined;
    if (old) facts[path] = old; else fresh.push(path);
  }
  const blobs = readBlobs(repo, fresh.map((path) => files[path].blob));
  for (const path of fresh) facts[path] = extractFacts(path, files[path].language, blobs.get(files[path].blob));
  return { p, files, excluded, facts, parsed: fresh };
}

function assemble(name, commit, c) {
  const readable = {};
  const unreadable = [];
  for (const [path, f] of Object.entries(c.facts)) if (f.unreadable) unreadable.push({ path, reason: f.unreadable }); else readable[path] = f;
  const excluded = [...c.excluded, ...unreadable].sort((a, b) => compare(a.path, b.path));
  const others = Object.keys(c.files).filter((path) => !c.files[path].language);
  const EMPTY = { imports: [], exports: [], symbols: [], calls: [], uses: [], queries: [], routes: [], route_refs: [], paths: [], npm_runs: [], schema: [], role: "source", module: null };
  // Files without a parser still exist, so an import or a mention can resolve to them.
  const graph = link({ facts: { ...readable, ...Object.fromEntries(others.map((path) => [path, EMPTY])) }, excluded: new Map(excluded.map((e) => [e.path, e.reason])) });
  const files = {};
  const symbols = [];
  for (const path of Object.keys(c.files).sort(compare)) {
    // A file can be named like a property that every object has, such as "constructor".
    const f = Object.hasOwn(readable, path) ? readable[path] : undefined;
    files[path] = { ...c.files[path], role: f?.role ?? null, module: f?.module ?? null, unresolved_member_calls: f?.unresolved_member_calls ?? 0, errors: f?.errors ?? [], tests: f?.tests.length ?? 0 };
    for (const s of f?.symbols ?? []) symbols.push({ path, name: s.name, kind: s.kind, exported: s.exported, span: s.span });
  }
  const index = { schema: "dsi.code-index.v1", repo: name, commit, extractor: EXTRACTOR, policy_digest: c.p.digest, files, excluded, symbols, ...graph };
  return { index, digest: digest(index), facts: c.facts, facts_digest: digest(c.facts), stats: { files: Object.keys(files).length, parsed: c.parsed.length, reused: Object.keys(c.facts).length - c.parsed.length } };
}

/** Full build. `name` is the owner/repository the citations carry. */
export function buildIndex({ repo, name, rev, policy = DEFAULT_POLICY }) {
  const commit = resolveCommit(repo, rev);
  return assemble(name, commit, collect(repo, commit, policy, null));
}

/** Files that depend on any of `paths`, through any edge, in either graph. Tables and routes connect files too. */
export function dependents(edges, paths) {
  const back = new Map();
  const add = (to, from) => (back.get(to) ?? back.set(to, new Set()).get(to)).add(from);
  for (const e of edges) {
    const target = e.to.path ?? digest(e.to);
    if (e.type === "tested-by") add(e.from.path, e.to.path);
    else if (e.type === "migrates" || e.type === "implements-route") add(target, e.from.path), add(e.from.path, target);
    else add(target, e.from.path);
  }
  const seen = new Set(paths);
  const queue = [...paths];
  while (queue.length) for (const d of back.get(queue.pop()) ?? []) if (!seen.has(d)) { seen.add(d); queue.push(d); }
  return [...seen].filter((x) => !/^[0-9a-f]{64}$/.test(x)).sort(compare);
}

/** Files whose own edges or gaps differ between two indexes. A new route or a removed script changes files that nobody edited. */
function relinked(old, next) {
  const rows = (index) => new Map([...index.edges.map((e) => [e, e.source]), ...index.unresolved.map((u) => [u, u.from.path])].map(([row, file]) => [JSON.stringify(row), file]));
  const before = rows(old), files = new Set();
  for (const [key, file] of rows(next)) if (!before.delete(key)) files.add(file);
  for (const file of before.values()) files.add(file);
  return files;
}

/**
 * Moves an index to another revision. Only changed blobs are parsed again, and every edge is linked again
 * from facts, so the result equals a full build. `invalidated` lists each file that reaches a change.
 * It is no list of stale impact answers: a lost edge also changes the answer about the file that it pointed to.
 */
export function updateIndex(previous, { repo, rev, policy = DEFAULT_POLICY }) {
  const old = previous.index;
  if (old.extractor.digest !== EXTRACTOR.digest || old.policy_digest !== compilePolicy(policy).digest) fail("drift", "index_not_reusable", "the extractor or policy changed, run a full build");
  // The digests take as long as the rest of an update, so an index that was checked while it was read is not checked again.
  if (!isIntact(previous) && (digest(old) !== previous.digest || digest(previous.facts) !== previous.facts_digest)) fail("drift", "index_corrupt");
  const commit = resolveCommit(repo, rev);
  const next = assemble(old.repo, commit, collect(repo, commit, policy, { files: old.files, facts: previous.facts }));
  const all = new Set([...Object.keys(old.files), ...Object.keys(next.index.files)]);
  const blob = (files, p) => (Object.hasOwn(files, p) ? files[p].blob : undefined);
  const changed = [...all].filter((p) => blob(old.files, p) !== blob(next.index.files, p)).sort(compare);
  const removed = changed.filter((p) => !Object.hasOwn(next.index.files, p));
  const start = [...new Set([...changed, ...relinked(old, next.index)])];
  return { ...next, delta: { from: old.commit, to: commit, changed, removed, invalidated: dependents([...old.edges, ...next.index.edges], start) } };
}

