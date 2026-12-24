// Reads planning facts from one repository at one commit. Git objects only: nothing is checked out or run.
// Symbols, routes, tables and test links come from the code index (#9) when it is supplied. Without it they are unknown, not empty.
import { assertContract } from "../contracts/index.mjs";
import { gitRead, isAncestor, listTree, readBlobs, resolveCommit } from "../git/objects.mjs";
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";
import { classifyDefect } from "./history.mjs";
import { isPath, isSymbol, sections } from "./text.mjs";

export const FACTS = "dsi.planning-facts.v1";
/* Evaluation content and secrets never reach a plan, with or without an index. */
const NEVER = /^(?:test\/)?evaluation\/|(?:^|\/)(?:heldout|held-out|holdout|eval-answers|blind|node_modules|vendor)\/|(?:^|\/)(?:\.env|\.dev\.vars|\.npmrc|answer-key)|\.(?:pem|key|p12)$/;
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

function documentFacts(path, text) {
  const heads = sections(text), top = text.slice(0, 1500);
  const status = /^\W*status\W{1,6}(accepted|proposed|rejected|deprecated|superseded|decided|draft|approved)\b/im.exec(top)?.[1].toLowerCase() ?? null;
  const by = /\bsuperseded by\b[^\n]{0,200}/i.exec(text), target = by && /\]\(([^)\s]+)\)|`([^`]+)`|\b(ADR-?\d+)\b/i.exec(by[0]);
  const ticks = [...text.matchAll(/`([^`\n]{1,300})`|\]\(([^)\s#]+)(?:#[^)]*)?\)/g)];
  const dir = path.split("/").slice(0, -1);
  const resolve = (p) => { const out = [...dir]; for (const s of p.split("/")) if (s === "..") out.pop(); else if (s !== "." && s) out.push(s); return out.join("/"); };
  const paths = [], names = [], values = [];
  for (const m of ticks) {
    const span = { start: m.index, end: m.index + m[0].length };
    if (m[2] !== undefined) { if (!/^[a-z][a-z+.-]*:|^\//i.test(m[2]) && /^[\w@./+-]+$/.test(m[2])) paths.push({ path: resolve(m[2]), link: true, span }); }
    else if (isPath(m[1])) paths.push({ path: m[1], link: false, span });
    else if (isSymbol(m[1])) names.push({ name: m[1].replace(/\(\)$/, ""), span });
  }
  /* A value with a unit is left out, because the code can use another unit. `NAME` is 300, `NAME` = "x", | `NAME` | 300 | */
  for (const m of text.matchAll(/`([A-Za-z_$][\w$]*(?:[_A-Z][\w$]*))`\s*(?:\||is(?: set to)?|=|:|defaults to)\s*(`[^`\n]{1,60}`|"[^"\n]{1,60}"|-?\d[\d_]*(?:,\d{3})*(?:\.\d+)*(?![\w%]|\s?(?:ms|m?sec|s|min|h|hours?|days?|weeks?|seconds?|minutes?|[KMG]i?B|bytes|bps|percent)\b)|true\b|false\b)/g)) values.push({ name: m[1], value: literal(m[2]), span: { start: m.index, end: m.index + m[0].length } });
  return { path, title: sanitize(heads[0]?.name ?? "", 200).text, status, superseded_by: by ? (target ? (target[1] ? resolve(target[1]) : target[2] ?? target[3]) : "unnamed") : null, superseded_span: by ? { start: by.index, end: by.index + by[0].length } : null, paths, names, values };
}
/** One spelling per literal: quotes and digit separators do not matter. */
const literal = (s) => { const v = s.replace(/^[`"']|[`"']$/g, "").trim(); return /^-?\d[\d_,]*(?:\.\d+)?$/.test(v) ? String(Number(v.replace(/[_,]/g, ""))) : v; };

/** `git log` without patches. Names come with their rename source. */
function history(repo, commit, limit) {
  const out = gitRead(repo, ["log", "-z", `--max-count=${limit}`, "--no-merges", "-M", "--name-status", "--format=%x01%H%x02%cI%x02%s%x02%b%x02", commit]).stdout.toString("utf8");
  const commits = [];
  for (const chunk of out.split("\u0001").slice(1)) {
    const [head, ...rest] = chunk.split("\0");
    const [sha, at, subject, message] = head.split("\u0002"), files = [];
    const f = rest.map((x) => x.replace(/^\n/, "")).filter(Boolean);
    for (let i = 0; i < f.length;) if (/^[RC]\d+$/.test(f[i])) { files.push({ status: f[i][0], previous: f[i + 1], path: f[i + 2] }); i += 3; } else { files.push({ status: f[i], previous: null, path: f[i + 1] }); i += 2; }
    commits.push({ sha, at: new Date(at).toISOString(), subject: sanitize(subject, 200).text, reverts: [...message.matchAll(/^This reverts commit ([0-9a-f]{40})\b/gm)].map((m) => m[1]), files });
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
  const files = {};
  let skipped = 0;
  for (const e of listTree(clone, commit)) {
    if (e.type !== "blob" || e.mode === "120000" || !e.validPath || NEVER.test(e.path)) { skipped++; continue; }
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
      for (const [group, dev] of [["dependencies", false], ["devDependencies", true]]) for (const [dep, range] of Object.entries(m?.[group] ?? {})) if (typeof range === "string") dependencies.push({ path, name: dep, range, dev });
    } else {
      if (f.role !== "test") for (const m of text.matchAll(/^export const ([A-Za-z_$][\w$]*)\s*=\s*("[^"\n]{0,80}"|'[^'\n]{0,80}'|-?\d[\d_]*(?:\.\d+)?|true|false);?[ \t]*(?:\/\/.*)?$/gm)) constants.push({ path, name: m[1], value: literal(m[2]), span: { start: m.index, end: m.index + m[0].length } });
      for (const m of text.matchAll(/(?:\/\/|\/\*|^\s*\*)[^\n]*?\b(TODO|FIXME|HACK|XXX)\b[^\n]*/gm)) debt.push({ path, kind: m[1].toLowerCase(), span: { start: m.index, end: m.index + m[0].length } });
      for (const m of text.matchAll(/\b(?:test|it|describe)\.(skip|todo|only)\b/g)) debt.push({ path, kind: `test_${m[1]}`, span: { start: m.index, end: m.index + m[0].length } });
    }
  }
  const commits = history(clone, commit, history_limit);
  if (commits.length === history_limit) gaps.add("history_truncated");
  if (gitRead(clone, ["rev-parse", "--is-shallow-repository"]).stdout.toString("latin1").trim() === "true") gaps.add("history_truncated");
  if (!index) gaps.add("code_index_not_supplied");
  const edges = index?.edges ?? [], routes = [], tables = new Map();
  for (const e of edges) {
    if (e.type === "implements-route") { const r = e.to.route ? e : { ...e, to: e.from, from: e.to }; routes.push({ route: r.to.route, handler: r.from, source: e.source, span: e.span }); }
    if (e.type === "migrates") { const t = e.to.table ? e.to : e.from, k = `${t.schema}\0${t.table}`; (tables.get(k) ?? tables.set(k, { name: t.table, schema: t.schema, migrations: new Set() }).get(k)).migrations.add(e.source); }
  }
  const renames = {};
  for (const c of [...commits].reverse()) for (const f of c.files) if (f.status === "R") renames[f.previous] = f.path;
  const data = {
    schema: FACTS, repo: name, commit, files, documents, decisions: documents.filter((d) => files[d.path].role === "decision").map((d) => d.path), dependencies, constants, debt,
    symbols: index ? index.symbols.map(({ path, name: n, kind, span }) => ({ path, name: n, kind, span })) : null, routes: index ? routes : null, tables: index ? [...tables.values()].map((t) => ({ ...t, migrations: [...t.migrations].sort(compare) })) : null,
    edges: index ? edges.filter((e) => e.from.path && e.to.path).map((e) => ({ type: e.type, from: e.from.path, to: e.to.path, confidence: e.confidence })) : null,
    commits, renames, defects: commits.map((c) => ({ sha: c.sha, at: c.at, ...classifyDefect(c) })).filter((d) => d.defect), skipped, gaps: [...gaps].sort(compare),
  };
  return withAccess(clone, data);
}

/** Adds lookups that read Git again. They are not part of the digest. */
function withAccess(clone, data) {
  const bySymbol = new Map();
  for (const s of data.symbols ?? []) for (const n of new Set([s.name, s.name.split(".").at(-1)])) (bySymbol.get(n) ?? bySymbol.set(n, []).get(n)).push(s);
  const paths = Object.keys(data.files);
  const at = (commit, path) => { const r = gitRead(clone, ["rev-parse", "--verify", "--quiet", "--end-of-options", `${commit}:${path}`], { ok: [0, 1, 128] }); return r.status === 0 ? r.stdout.toString("latin1").trim() : null; };
  const seen = new Map(), memo = (k, f) => { if (!seen.has(k)) seen.set(k, f()); return seen.get(k); };
  return Object.freeze({
    data, digest: digest(data), repo: data.repo, commit: data.commit,
    symbol: (n) => bySymbol.get(n) ?? [],
    /** Files under a scope: an exact path, or a prefix that ends in "/". */
    under: (scope) => (scope.endsWith("/") ? paths.filter((p) => p.startsWith(scope)) : Object.hasOwn(data.files, scope) ? [scope] : paths.filter((p) => p.startsWith(`${scope}/`))),
    /** The path today of a file that was renamed, following several renames. */
    renamed(path) { let p = path; for (let i = 0; i < 20 && !Object.hasOwn(data.files, p) && Object.hasOwn(data.renames, p); i++) p = data.renames[p]; return p !== path && Object.hasOwn(data.files, p) ? p : null; },
    /** true, false, or null when the commit is not in this clone */
    contains: (sha) => memo(`c${sha}`, () => { try { return resolveCommit(clone, sha) === sha && isAncestor(clone, sha, data.commit); } catch { return null; } }),
    /** The commit that reverted this one and was not reverted itself. */
    revertOf: (sha) => data.commits.find((c) => c.reverts.includes(sha) && !data.commits.some((d) => d.reverts.includes(c.sha)))?.sha ?? null,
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
