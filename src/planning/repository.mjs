// Reads planning facts from one repository at one commit. Git objects only: nothing is checked out or run.
// Symbols, routes, tables and test links come from the code index (#9) when it is supplied. Without it they are unknown, not empty.
import { assertContract } from "../contracts/index.mjs";
import { gitRead, isAncestor, listTree, readBlobs, resolveCommit } from "../git/objects.mjs";
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";
import { classifyDefect } from "./history.mjs";
import { isPath, isSymbol, mask, sections } from "./text.mjs";

export const FACTS = "dsi.planning-facts.v1";
/* Evaluation content and secrets never reach a plan, with or without an index. A different spelling is no way in. */
export const excluded = (p) => NEVER.test(p);
const NEVER = /^(?:test\/)?evaluation\/|(?:^|\/)(?:heldout|held-out|holdout|eval-answers|blind|node_modules|vendor)\/|(?:^|\/)(?:\.env|\.dev\.vars|\.npmrc|answer-key)|\.(?:pem|key|p12)$/i;
const MAX_BYTES = 512 * 1024;
const CODE = /\.(?:mjs|cjs|js|ts|jsx|tsx)$/;
const isDecision = (p) => /(?:^|\/)(?:adrs?|decisions)\/[^/]+\.md$/i.test(p) || /(?:^|\/)adr-?\d+[^/]*\.md$/i.test(p);
function roleOf(p) {
  if (/(?:^|\/)(?:tests?|__tests__)\/|\.(?:test|spec)\.[a-z]+$/.test(p)) return "test";
  if (/(?:^|\/)migrations\/.*\.sql$/.test(p)) return "migration";
  if (isDecision(p)) return "decision";
  if (p.endsWith(".md")) return "doc";
  if (/^\.github\/workflows\//.test(p)) return "workflow";
  if (/(?:^|\/)(?:package\.json|wrangler\.jsonc?)$/.test(p)) return "manifest";
  return CODE.test(p) || p.endsWith(".sql") ? "source" : "other";
}

function documentFacts(path, source) {
  const text = mask(source), heads = sections(text), top = text.slice(0, 1500);
  const status = /^[^\w\n]{0,20}status\W{1,6}(accepted|proposed|rejected|deprecated|superseded|decided|draft|approved)\b/im.exec(top)?.[1].toLowerCase() ?? null;
  // Only a line that starts with the statement is about this decision. "X is superseded by this" is about X.
  const by = /^[^\w\n]{0,20}(?:status\W{1,6})?superseded by\b[^\n]{0,200}/im.exec(text), target = by && /\]\(([^)\s]+)\)|`([^`]+)`|\b(ADR-?\d+)\b/i.exec(by[0]);
  const ticks = [...text.matchAll(/`([^`\n]{1,300})`|\]\(([^)\s#]{1,300})(?:#[^)\n]{0,300})?\)/g)];
  const dir = path.split("/").slice(0, -1);
  const resolve = (p) => { const out = [...dir]; for (const s of p.split("/")) if (s === "..") out.pop(); else if (s !== "." && s) out.push(s); return out.join("/"); };
  const paths = [], names = [], values = [];
  for (const m of ticks) {
    const span = { start: m.index, end: m.index + m[0].length };
    if (m[2] !== undefined) { if (!/^[a-z][a-z+.-]*:|^\//i.test(m[2]) && /^[\w@./+-]+$/.test(m[2])) paths.push({ path: resolve(m[2]), link: true, span }); }
    else if (isPath(m[1])) paths.push({ path: m[1], link: false, span });
    else if (isSymbol(m[1])) names.push({ name: m[1].replace(/\(\)$/, ""), span });
  }
  values.push(...statedValues(text));
  return { path, title: sanitize(heads[0]?.name ?? "", 200).text, status, superseded_by: by ? (target ? (target[1] ? resolve(target[1]) : target[2] ?? target[3]) : "unnamed") : null, superseded_span: by ? { start: by.index, end: by.index + by[0].length } : null, paths, names, values };
}
/** One spelling per literal: quotes and digit separators do not matter. */
const literal = (s) => { const v = s.replace(/^[`"']|[`"']$/g, "").trim(); return /^-?(?:\d[\d_]*|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(v) ? String(Number(v.replace(/[_,]/g, ""))) : v; };
/** Only numbers, versions and booleans are compared. A word can be a type or an example. */
export const comparable = (v) => /^-?\d+(?:\.\d+)*$|^(?:true|false)$/.test(v);
const UNIT = /^\s{0,2}(?:%|°|[a-zµ]{1,2}\b|m?secs?\b|mins?\b|hrs?\b|hours?\b|days?\b|weeks?\b|months?\b|years?\b|(?:milli)?seconds?\b|minutes?\b|[KMGT]i?B\b|bytes?\b|bps\b|percent\b)/i;
const NAME = /^[A-Za-z_$][\w$]*[_A-Z][\w$]*$/;

/** `NAME` is 300, `NAME` = 300, and tables with a value column. A number with a unit is left out, because the code can use another one. */
function statedValues(text) {
  const out = []; let at = 0, column = null, last = null;
  for (const line of text.split("\n")) {
    if (line.trimStart().startsWith("|") && line.length <= 2000) {
      const cells = []; let from = line.indexOf("|") + 1; for (let i = line.indexOf("|", from); i >= 0; i = line.indexOf("|", from)) { cells.push({ text: line.slice(from, i), from }); from = i + 1; }
      if (cells.every((c) => /^\s*:?-+:?\s*$/.test(c.text))) { const named = (last ?? []).map((c, i) => [c.text, i]).filter(([t, i]) => i > 0 && /^\W*(?:default(?: value)?|value)\W*$/i.test(t)); column = named.length === 1 ? named[0][1] : cells.length === 2 && !/type|unit|meaning|description/i.test(last?.[1]?.text ?? "") ? 1 : null; }
      const name = /^\s*`([^`]{1,100})`\s*$/.exec(cells[0]?.text ?? "")?.[1], value = column === null ? null : cells[column];
      if (name && NAME.test(name) && value) { const v = literal(value.text.trim()); if (comparable(v)) out.push({ name, value: v, span: { start: at + cells[0].from, end: at + value.from + value.text.length } }); }
      last = cells;
    } else {
      column = null; last = null;
      for (const m of line.matchAll(/`([^`]{1,100})`/g)) {
        if (!NAME.test(m[1])) continue;
        const rest = line.slice(m.index + m[0].length, m.index + m[0].length + 100), v = /^\s{0,3}(?:is(?: set to)?|=|:|defaults to)\s{0,3}(`[^`]{1,60}`|"[^"]{1,60}"|[^\s]{1,60})/.exec(rest); if (!v) continue;
        const raw = v[1].replace(/[.,;:)]+$/, ""), value = literal(raw);
        if (comparable(value) && !(raw === v[1] && UNIT.test(rest.slice(v[0].length)))) out.push({ name: m[1], value, span: { start: at + m.index, end: at + m.index + m[0].length + v[0].length - (v[1].length - raw.length) } });
      }
    }
    at += line.length + 1;
  }
  return out;
}

/** `git log` without patches. Names come with their rename source. */
function history(repo, commit, limit) {
  const out = gitRead(repo, ["log", "-z", `--max-count=${limit}`, "--no-merges", "-M", "--name-status", "--format=commit%x00%H%x00%cI%x00%s%x00%b%x00", commit]).stdout.toString("utf8");
  // A message cannot hold a NUL, so the fields can be counted. Nothing in a message can look like a boundary.
  const t = out.split("\0"), commits = [], bad = () => fail("internal", "unreadable_history");
  for (let i = 0; i < t.length;) {
    if (!t[i].replace(/^\n+/, "")) { i++; continue; }
    if (t[i].replace(/^\n+/, "") !== "commit" || !/^[0-9a-f]{40}$/.test(t[i + 1] ?? "")) bad();
    const [sha, at, subject, message] = t.slice(i + 1, i + 5), files = []; i += 5;
    while (i < t.length) {
      const s = t[i].replace(/^\n+/, "");
      if (!s) { i++; continue; }
      if (s === "commit") break;
      if (/^[RC]\d*$/.test(s)) { files.push({ status: s[0], previous: t[i + 1], path: t[i + 2] }); i += 3; } else if (/^[AMDTUX]$/.test(s)) { files.push({ status: s, previous: null, path: t[i + 1] }); i += 2; } else bad();
    }
    commits.push({
      sha, at: new Date(at).toISOString(), subject: sanitize(subject, 200).text, pull: Number(/\(#(\d{1,9})\)\s*$/.exec(subject)?.[1] ?? 0) || null,
      reverts: [...message.matchAll(/^This reverts commit ([0-9a-f]{40})\b/gm)].map((m) => m[1]), reverts_pulls: [...message.matchAll(/^Reverts ([\w.-]{1,100}\/[\w.-]{1,100})?#(\d{1,9})\b/gm)].map((m) => ({ repo: m[1] ?? null, number: Number(m[2]) })), files: files.filter((f) => !excluded(f.path) && !(f.previous && excluded(f.previous))),
    });
  }
  return commits;
}

/**
 * @param clone a Git directory
 * @param name owner/repository, used in citations
 * @param index a dsi.code-index.v1 of the same commit, or null
 */
export function readRepository({ clone, name, rev, index = null, history_limit = 500 }) {
  const commit = resolveCommit(clone, rev), gaps = new Set();
  if (index && (index.schema !== "dsi.code-index.v1" || index.repo !== name)) fail("usage", "bad_index");
  if (index && index.commit !== commit) fail("drift", "index_revision_mismatch");
  const files = {}, all = new Set();
  let skipped = 0;
  for (const e of listTree(clone, commit)) {
    all.add(e.path);
    if (e.type !== "blob" || e.mode === "120000" || !e.validPath || excluded(e.path)) { skipped++; continue; }
    files[e.path] = { blob: e.oid, bytes: e.bytes, role: index?.files[e.path]?.role ?? roleOf(e.path) };
  }
  const wanted = Object.entries(files).filter(([p, f]) => f.bytes <= MAX_BYTES && (p.endsWith(".md") || CODE.test(p) || /(?:^|\/)package\.json$/.test(p)));
  const blobs = readBlobs(clone, wanted.map(([, f]) => f.blob));
  const documents = [], dependencies = [], constants = [], debt = [];
  for (const [path, f] of wanted) {
    const text = blobs.get(f.blob).toString("utf8");
    if (path.endsWith(".md")) documents.push(documentFacts(path, text));
    else if (path.endsWith("package.json")) {
      let m; try { m = JSON.parse(text); } catch { gaps.add("manifest_unreadable"); continue; }
      for (const [group, dev] of [["dependencies", false], ["devDependencies", true]]) for (const [dep, range] of Object.entries(m?.[group] ?? {})) if (typeof range === "string") dependencies.push({ path, name: dep, range, dev, span: entrySpan(text, group, dep) });
    } else {
      if (f.role !== "test") for (const m of text.matchAll(/^export const ([A-Za-z_$][\w$]*)\s*=\s*("[^"\n]{0,80}"|'[^'\n]{0,80}'|-?\d[\d_]*(?:\.\d+)?|true|false);?[ \t]*(?:\/\/.*)?$/gm)) constants.push({ path, name: m[1], value: literal(m[2]), span: { start: m.index, end: m.index + m[0].length } });
      let at = 0;
      for (const line of text.split("\n")) {
        if (line.length <= 1000) {
          const mark = /(?:\/\/|\/\*|^\s*\*).{0,900}?\b(TODO|FIXME|HACK|XXX)\b/.exec(line), off = /\b(?:test|it|describe)\.(skip|todo|only)\b/.exec(line);
          if (mark) debt.push({ path, kind: mark[1].toLowerCase(), span: { start: at + mark.index, end: at + line.trimEnd().length } });
          if (off) debt.push({ path, kind: `test_${off[1]}`, span: { start: at + off.index, end: at + off.index + off[0].length } });
        }
        at += line.length + 1;
      }
    }
  }
  const commits = history(clone, commit, history_limit);
  if (commits.length === history_limit) gaps.add("history_truncated");
  if (gitRead(clone, ["rev-parse", "--is-shallow-repository"]).stdout.toString("latin1").trim() === "true") gaps.add("history_truncated");
  if (!index) gaps.add("code_index_not_supplied");
  // An index can hold files that planning must not show.
  const known = (x) => !x?.path || Object.hasOwn(files, x.path), edges = (index?.edges ?? []).filter((e) => known(e.from) && known(e.to) && (!e.source || Object.hasOwn(files, e.source))), routes = [], tables = new Map();
  for (const e of edges) {
    if (e.type === "implements-route") { const r = e.to.route ? e : { ...e, to: e.from, from: e.to }; routes.push({ route: r.to.route, handler: r.from, source: e.source, span: e.span }); }
    if (e.type === "migrates") { const t = e.to.table ? e.to : e.from, k = `${t.schema}\0${t.table}`; (tables.get(k) ?? tables.set(k, { name: t.table, schema: t.schema, migrations: new Set() }).get(k)).migrations.add(e.source); }
  }
  const data = {
    schema: FACTS, repo: name, commit, files, documents, decisions: documents.filter((d) => files[d.path].role === "decision").map((d) => d.path), dependencies, constants, debt,
    symbols: index ? index.symbols.filter(known).map(({ path, name: n, kind, span }) => ({ path, name: n, kind, span })) : null, routes: index ? routes : null, tables: index ? [...tables.values()].map((t) => ({ ...t, migrations: [...t.migrations].sort(compare) })) : null,
    edges: index ? edges.filter((e) => e.from.path && e.to.path).map((e) => ({ type: e.type, from: e.from.path, to: e.to.path, confidence: e.confidence })) : null,
    commits, defects: commits.map((c) => ({ sha: c.sha, at: c.at, ...classifyDefect(c) })).filter((d) => d.defect), skipped, gaps: [...gaps].sort(compare),
  };
  return withAccess(clone, data, all);
}

/** The line of one dependency in a manifest. */
function entrySpan(text, group, name) {
  const start = text.indexOf(JSON.stringify(name), Math.max(0, text.indexOf(`"${group}"`)));
  if (start < 0) return null;
  const value = /^"[^\n]{0,300}?"\s*:\s*"[^"\n]{0,300}"/.exec(text.slice(start, start + 700));
  return value ? { start, end: start + value[0].length } : null;
}

/** Adds lookups that read Git again. They are not part of the digest. */
const folder = (p) => (p.endsWith("/") ? p : `${p}/`);
function withAccess(clone, data, all) {
  const bySymbol = new Map();
  for (const s of data.symbols ?? []) for (const n of new Set([s.name, s.name.split(".").at(-1)])) (bySymbol.get(n) ?? bySymbol.set(n, []).get(n)).push(s);
  // Built on first use. Each answers the same question as a walk over all files or commits.
  const lazy = (f) => { let v; return () => (v ??= f()); }, parents = (p) => { const out = []; for (let i = p.indexOf("/"); i >= 0; i = p.indexOf("/", i + 1)) out.push(p.slice(0, i + 1)); return out; };
  const folders = lazy(() => { const m = new Map(); for (const p of Object.keys(data.files)) for (const d of parents(p)) (m.get(d) ?? m.set(d, []).get(d)).push(p); return m; }), allFolders = lazy(() => new Set([...all].flatMap(parents)));
  const position = lazy(() => new Map(data.commits.map((c, i) => [c.sha, i]))), undoing = lazy(() => data.commits.flatMap((c, i) => (c.reverts.length || c.reverts_pulls.length ? [i] : [])));
  const changes = () => data.commits.flatMap((c) => c.files), movedFrom = lazy(() => new Set(changes().filter((f) => f.status === "R").map((f) => f.previous))), removed = lazy(() => new Set(changes().filter((f) => f.status === "D").map((f) => f.path)));
  /* One Git process instead of two for each commit that is asked about. */
  const ancestors = lazy(() => new Set(gitRead(clone, ["rev-list", data.commit]).stdout.toString("latin1").split("\n")));
  const at = (commit, path) => { const r = gitRead(clone, ["rev-parse", "--verify", "--quiet", "--end-of-options", `${commit}:${path}`], { ok: [0, 1, 128] }); return r.status === 0 ? r.stdout.toString("latin1").trim() : null; };
  const seen = new Map(), memo = (k, f) => { if (!seen.has(k)) seen.set(k, f()); return seen.get(k); };
  return Object.freeze({
    data, digest: digest(data), repo: data.repo, commit: data.commit,
    symbol: (n) => bySymbol.get(n) ?? [],
    /** Files under a scope: an exact path, or a prefix that ends in "/". */
    under: (scope) => (Object.hasOwn(data.files, scope) ? [scope] : [...(folders().get(folder(scope)) ?? [])]),
    /** Whether the revision holds a path, also one that planning does not read. */
    exists: (path) => all.has(path) || allFolders().has(folder(path)),
    /** The path today of a file that was renamed after a commit. null when it was not, or when another file took its old name. */
    renamed(path, since = null) {
      if (!movedFrom().has(path)) return null;
      const from = since === null ? data.commits.length : data.commits.findIndex((c) => c.sha === since);
      if (from < 0) return null;
      let p = path, moved = false;
      for (const c of data.commits.slice(0, from).reverse()) for (const f of c.files) {
        if (f.status === "R" && f.previous === p) { p = f.path; moved = true; } else if (f.path === p && f.status === "D") return null; else if (since === null && moved && f.path === path && f.status !== "D") return null;
      }
      return moved && Object.hasOwn(data.files, p) ? p : null;
    },
    /** Whether history shows that a path was here and went away. */
    left: (path) => removed().has(path) || movedFrom().has(path),
    /** Whether every later commit was read, so that a missing revert means that there is none. */
    covered: (sha) => !data.gaps.includes("history_truncated") || position().has(sha),
    /** true, false, or null when the commit is not in this clone */
    contains: (sha) => (/^[0-9a-f]{40}$/.test(sha) && ancestors().has(sha)) || memo(`c${sha}`, () => { try { return resolveCommit(clone, sha) === sha && isAncestor(clone, sha, data.commit); } catch { return null; } }),
    /** The commit that undid this one and still stands. A revert can itself be reverted, any number of times. */
    revertOf(sha, pull = null) {
      const find = (target, number, before) => {
        for (const i of undoing()) { if (i >= before) break; const c = data.commits[i]; if ((c.reverts.includes(target) || (number !== null && c.reverts_pulls.some((r) => r.number === number && (r.repo ?? data.repo).toLowerCase() === data.repo.toLowerCase()))) && find(c.sha, c.pull, i) === null) return c.sha; }
        return null;
      };
      return find(sha, pull, position().get(sha) ?? data.commits.length);
    },
    /** The blob of a path at another commit: { known: false } when that commit is not in this clone. */
    blobAt: (sha, path) => memo(`b${sha}:${path}`, () => { try { resolveCommit(clone, sha); } catch { return { known: false, blob: null }; } return { known: true, blob: at(sha, path) }; }),
    /** A Citation for character offsets in the decoded text of a file. */
    cite(path, span = null) {
      const f = data.files[path] ?? fail("usage", "path_not_in_revision");
      const bytes = readBlobs(clone, [f.blob]).get(f.blob), text = bytes.toString("utf8");
      const start = span ? Buffer.byteLength(text.slice(0, span.start)) : 0, stop = span ? Buffer.byteLength(text.slice(0, span.end)) : Math.max(1, bytes.indexOf(10) < 0 ? bytes.length : bytes.indexOf(10));
      if (!bytes.length || Buffer.byteLength(text) !== bytes.length || stop <= start || stop > bytes.length) return null;
      const lineOf = (n) => { let c = 1; for (let i = bytes.indexOf(10); i >= 0 && i < n; i = bytes.indexOf(10, i + 1)) c++; return c; };
      return assertContract("citation", { schema: "dsi.citation.v1", kind: "git", repo: data.repo, commit: data.commit, path, blob: f.blob, start_line: lineOf(start), end_line: lineOf(stop - 1), start_byte: start, end_byte: stop, span_sha256: sha256(bytes.subarray(start, stop)) });
    },
    /** A Citation for a byte span of the code index. */
    citeBytes(path, span) {
      const f = data.files[path] ?? fail("usage", "path_not_in_revision"), bytes = readBlobs(clone, [f.blob]).get(f.blob);
      if (!(span?.start >= 0 && span.end > span.start && span.end <= bytes.length)) return null;
      const line = (n) => { let c = 1; for (let i = bytes.indexOf(10); i >= 0 && i < n; i = bytes.indexOf(10, i + 1)) c++; return c; };
      return assertContract("citation", { schema: "dsi.citation.v1", kind: "git", repo: data.repo, commit: data.commit, path, blob: f.blob, start_line: line(span.start), end_line: line(span.end - 1), start_byte: span.start, end_byte: span.end, span_sha256: sha256(bytes.subarray(span.start, span.end)) });
    },
    /** null when a citation still resolves in this repository, otherwise a reason. */
    check(c) {
      if (c.repo !== data.repo) return "other_repository";
      let blob; try { blob = at(resolveCommit(clone, c.commit), c.path); } catch { return "commit_not_available"; }
      if (blob !== c.blob) return "blob_mismatch";
      const span = readBlobs(clone, [blob]).get(blob).subarray(c.start_byte, c.end_byte);
      return span.length === c.end_byte - c.start_byte && sha256(span) === c.span_sha256 ? null : "span_mismatch";
    },
  });
}
