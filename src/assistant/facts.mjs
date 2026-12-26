// Answers that need no model (#13): facts of the code index (#9) and of Git history, each with the lines that show it.
//
//   answer(question, { as_of }) -> null | { workflow, targets, items, facts, gaps, answers, reason? }
//   fact: { text, basis, confidence, evidence: id, note? }
//
// The sentences are templates filled with index facts, so a sentence cannot say more than the index does. Confidence is
// the index's own. An empty result is never reported as "there is none": the index cannot see every link.
import { assertContract } from "../contracts/index.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";
import { gitRead, isAncestor, readBlobs } from "../git/objects.mjs";
import { extractFacts } from "../index/facts.mjs";
import { impact } from "../index/query.mjs";
import { excluded } from "../knowledge/release/exclusion.mjs";
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { citationProblem, gitCitation, heldOutPath } from "./evidence.mjs";
import { interpret } from "./question.mjs";
import { statedValues } from "./values.mjs";

const TOOL = Object.freeze({ id: "tool.repository-facts", role: "repository-analyst", kind: "tool" });
const LOW = new Set(["test", "fixture", "test-support"]);
/** A name with more definitions than this is too vague to follow links from. */
const MAX_DEFINITIONS = 3;
const keyOf = (n) => `${n.path}#${n.symbol ?? ""}`;
const nameOf = (n) => (n.route ? `route ${n.route.method ?? "ANY"} ${n.route.path}` : n.table ? `table \`${n.table}\`` : n.symbol ? `\`${n.symbol}\` in ${n.path}` : n.path);
const sure = (c, plain, hedged) => (c >= 0.85 ? plain : hedged);

export function createRepositoryFacts({ index, clone, exclusion, now, limit = 24, max_history = 400 }) {
  if (index?.schema !== "dsi.code-index.v1") fail("usage", "code_index_malformed");
  const role = (p) => index.files[p]?.role ?? null;
  const blobs = new Map();
  /** Bytes of a file at the indexed commit, or of a named blob of an older one. */
  const load = (oids) => { const need = [...new Set(oids)].filter((o) => !blobs.has(o)); if (need.length) for (const [o, b] of readBlobs(clone, need)) blobs.set(o, b); };

  function item({ commit = index.commit, path, blob = index.files[path].blob, line, end_line }, historical = false) {
    load([blob]);
    const bytes = blobs.get(blob), citation = gitCitation({ repo: index.repo, commit, path, blob, bytes, start_line: line, end_line });
    const text = bytes.subarray(citation.start_byte, citation.end_byte).toString("utf8");
    return {
      evidence: assertContract("evidence", {
        schema: "dsi.evidence.v1", id: `evidence.${digest(citation).slice(0, 16)}`, kind: "source-code", trust: "deterministic", admission: "admitted", classification: "public",
        summary: "Source lines at a pinned commit.", content_digest: sha256(text), citations: [citation], produced_by: TOOL, produced_at: now, parents: [],
      }),
      text, proposal: null, conflicts_with: [], ...(historical ? { historical: true } : {}),
    };
  }

  function collect(workflow, targets, rows, { gaps = [], answers = true, reason = null, ...more } = {}) {
    const g = new Set(gaps), items = new Map(), facts = [];
    // Code first, then documents and decisions, then tests. Within a group the surest link comes first.
    const rank = (r) => (LOW.has(role(r.at.path)) ? 2 : ["doc", "decision"].includes(role(r.at.path)) ? 1 : 0);
    const order = rows.every((r) => r.order !== undefined) ? [...rows].sort((a, b) => a.order - b.order) : [...rows].sort((a, b) => rank(a) - rank(b) || b.confidence - a.confidence || compare(a.at.path, b.at.path) || a.at.line - b.at.line || compare(a.text, b.text));
    load(order.slice(0, limit).map((r) => r.at.blob ?? index.files[r.at.path].blob));
    const seen = new Set();
    for (const r of order) {
      if (seen.has(r.text)) continue;
      seen.add(r.text);
      if (facts.length === limit) continue;
      const it = item(r.at, r.historical === true), c = it.evidence.citations[0];
      if (heldOutPath(c.path) || excluded(exclusion, { citation: c, digest: it.evidence.content_digest })) { g.add("evaluation_material_left_out"); continue; }
      items.set(it.evidence.id, it);
      facts.push({ text: r.text, basis: r.basis, confidence: r.confidence, evidence: it.evidence.id, ...(r.note ? { note: r.note } : {}) });
    }
    if (seen.size > limit) g.add("list_truncated");
    if (!facts.length) { answers = false; reason ??= "index_found_nothing"; }
    return { workflow, targets: targets.map((t) => ({ kind: t.kind, name: t.name })), items: [...items.values()], facts, found: seen.size, gaps: [...g].sort(), answers, reason: answers ? null : reason, ...more };
  }

  const definitions = (t) => t.matches.map((s) => ({ text: `\`${s.name}\` is defined as ${s.kind === "function" ? "a function" : `a ${s.kind}`} in ${s.path}, lines ${s.span.line} to ${s.span.end_line}.`, basis: "definition", confidence: 1, at: { path: s.path, line: s.span.line, end_line: s.span.end_line } }));
  const at = (e) => ({ path: e.source, line: e.span.line, end_line: e.span.end_line });
  /** Test and fixture definitions only count when nothing else has the name. */
  const mainly = (ms) => { const real = ms.filter((m) => !LOW.has(role(m.path))); return real.length ? real : ms; };
  const nodesOf = (ts) => ts.flatMap((t) => (t.kind === "path" ? [{ path: t.name, symbol: null }] : t.kind === "symbol" ? t.matches.map((s) => ({ path: s.path, symbol: s.name })) : []));

  const VERBS = { calls: ["calls", "appears to call"], imports: ["imports", "appears to import"], runs: ["runs", "appears to run"], cites: ["mentions", "mentions"] };
  function links(ts, side, types) {
    const own = nodesOf(ts), keys = new Set(own.map(keyOf)), files = new Set(own.filter((n) => !n.symbol).map((n) => n.path));
    const hit = (n) => n.path && (keys.has(keyOf(n)) || files.has(n.path));
    return index.edges.filter((e) => types.includes(e.type) && hit(e[side]) && !(hit(e.from) && hit(e.to))).map((e) => ({
      text: `${nameOf(e.from)} ${sure(e.confidence, ...(VERBS[e.type] ?? [e.type, e.type]))} ${nameOf(e.to)}.`, basis: e.basis, confidence: e.confidence, at: at(e),
    }));
  }

  const RUN = {
    definition: (ts) => ts.flatMap((t) => (t.kind === "symbol" ? definitions(t) : [])),
    callers: (ts) => links(ts, "to", ["calls", "imports", "runs", "cites"]),
    dependencies: (ts) => [...links(ts, "from", ["calls", "imports", "runs"]), ...storage(nodesOf(ts))],
    tests(ts) {
      const own = nodesOf(ts), keys = new Set(own.map(keyOf)), files = new Set(own.filter((n) => !n.symbol).map((n) => n.path));
      return index.edges.filter((e) => e.type === "tested-by" && (keys.has(keyOf(e.from)) || files.has(e.from.path))).map((e) => ({ text: `${e.to.path} ${sure(e.confidence, "exercises", "appears to exercise")} ${nameOf(e.from)}.`, basis: e.basis, confidence: e.confidence, at: at(e) }));
    },
    impact(ts, _question, gaps) {
      const starts = nodesOf(ts).map((n) => (n.symbol ? keyOf(n) : n.path)), { reached, cut = 0 } = impact(index, starts), between = new Map();
      // cut: steps beyond the limit of the index query. A short list must not look complete.
      if (cut > 0) gaps.push("impact_list_was_cut");
      const idOf = (n) => (n.path ? keyOf(n) : digest(n)), pair = (type, a, b) => [type, ...[a, b].sort()].join("|");
      for (const e of index.edges) between.set(pair(e.type, idOf(e.from), idOf(e.to)), e);
      const fromKey = (k) => { if (k.startsWith("{")) return digest(JSON.parse(k)); return k; };
      return reached.flatMap((b) => {
        const e = b.via && between.get(pair(b.via.type, idOf(b.node), fromKey(b.via.from)));
        return e ? [{ text: `A change can reach ${nameOf(b.node)} in ${b.depth} ${b.depth === 1 ? "step" : "steps"}, the last one by "${b.via.type}".`, basis: b.via.basis, confidence: b.confidence, at: at(e) }] : [];
      });
    },
    route(ts) {
      const paths = new Set(ts.filter((t) => t.kind === "route").map((t) => t.name));
      return index.edges.filter((e) => ["implements-route", "references-route"].includes(e.type) && paths.has(e.to.route?.path)).map((e) => {
        const r = `${e.to.route.method ?? "Any method"} ${e.to.route.path}${e.to.route.match === "exact" ? "" : ` (${e.to.route.match} match)`}`;
        return { text: e.type === "implements-route" ? `${r} is ${sure(e.confidence, "handled", "apparently handled")} by ${nameOf(e.from)}.` : `${r} is requested by ${nameOf(e.from)}.`, basis: e.basis, confidence: e.confidence, at: at(e) };
      });
    },
    table(ts, question) {
      const names = new Set(ts.filter((t) => t.kind === "table").map((t) => t.name));
      const say = { migrates: "creates or changes", "reads-table": "reads", "writes-table": "writes" };
      const reads = /\bread/i.test(question), writes = /\bwrit/i.test(question);
      if (reads !== writes) for (const k of ["migrates", reads ? "writes-table" : "reads-table"]) delete say[k];
      return index.edges.filter((e) => say[e.type] && names.has(e.to.table)).map((e) => ({ text: `${nameOf(e.from)} ${e.confidence >= 0.85 ? "" : "appears to use a query that "}${say[e.type]} table \`${e.to.table}\`.`, basis: e.basis, confidence: e.confidence, at: at(e) }));
    },
  };
  function storage(own) {
    const keys = new Set(own.map(keyOf)), files = new Set(own.filter((n) => !n.symbol).map((n) => n.path));
    return index.edges.filter((e) => ["reads-table", "writes-table", "references-route"].includes(e.type) && (keys.has(keyOf(e.from)) || files.has(e.from.path)))
      .map((e) => ({ text: `${nameOf(e.from)} ${e.type === "reads-table" ? "reads" : e.type === "writes-table" ? "writes" : "requests"} ${nameOf(e.to)}.`, basis: e.basis, confidence: e.confidence, at: at(e) }));
  }

  /** Every version of a definition, or of a whole file, up to the indexed commit and the question time. The commit subject is a note by its author, not a fact. */
  function history(ts, as_of) {
    const gaps = new Set(), rows = [];
    if (gitRead(clone, ["rev-parse", "--is-shallow-repository"]).stdout.toString().trim() === "true") gaps.add("history_is_shallow");
    for (const n of nodesOf(ts)) {
      const out = gitRead(clone, ["log", "-z", `--max-count=${max_history + 1}`, "--no-merges", "--format=%H%x09%cI%x09%s", ...(as_of ? [`--until=${as_of}`] : []), index.commit, "--", n.path]).stdout.toString("utf8");
      const log = out.split("\0").filter(Boolean).map((l) => { const [sha, date, ...s] = l.split("\t"); return { sha, date: new Date(date).toISOString(), subject: sanitize(s.join(" "), 160).text }; });
      if (log.length > max_history) { log.length = max_history; gaps.add("history_truncated"); }
      const trees = log.map((c) => { const f = gitRead(clone, ["ls-tree", "-z", "--full-tree", c.sha, "--", n.path]).stdout.toString("utf8").split("\0")[0].split(/[ \t]/); return f[1] === "blob" ? f[2] : null; });
      load(trees.filter(Boolean));
      let before = null;
      for (let i = log.length - 1; i >= 0; i--) {
        const c = log[i], blob = trees[i];
        const span = blob && (n.symbol ? extractFacts(n.path, index.files[n.path].language, blobs.get(blob)).symbols?.find((s) => s.name === n.symbol)?.span : { start: 0, end: blobs.get(blob).length, line: 1, end_line: Math.max(1, blobs.get(blob).toString("latin1").replace(/\n$/, "").split("\n").length) });
        const h = span && span.end > span.start ? sha256(blobs.get(blob).subarray(span.start, span.end)) : null;
        if (h === before) continue;
        const what = nameOf(n), day = c.date.slice(0, 10), id = c.sha.slice(0, 12);
        // A removal has no lines to cite, so it is a gap in the list and not a sentence.
        if (h === null) gaps.add("a_removal_has_no_lines_to_cite");
        else rows.push({ text: `Commit ${id} of ${day} ${before === null ? "is the oldest one read here that has" : "changed"} ${what}.`, basis: "git_history", confidence: 1, order: Date.parse(c.date) * 1000 + (log.length - i), historical: true, note: `commit subject: ${c.subject}`, at: { commit: c.sha, path: n.path, blob, line: span.line, end_line: span.end_line } });
        before = h;
      }
    }
    // The latest versions matter most, and the list still reads from old to new.
    const last = rows.sort((a, b) => a.order - b.order).slice(-limit);
    if (last.length < rows.length) gaps.add("list_truncated");
    return { rows: last, gaps: [...gaps] };
  }

  function values(ts, unknown) {
    const names = [...new Set([...ts.filter((t) => t.kind === "symbol").map((t) => t.name), ...unknown.filter((u) => /^[\w$.]+$/.test(u))])];
    const paths = Object.keys(index.files).filter((p) => !LOW.has(role(p)) && index.files[p].bytes <= 400_000 && /\.(?:m?js|cjs|ts|tsx|json|jsonc|md|sql|toml|ya?ml)$/.test(p)).sort(compare);
    load(paths.map((p) => index.files[p].blob));
    const found = names.flatMap((name) => paths.flatMap((path) => statedValues(blobs.get(index.files[path].blob), name).map((v) => ({ ...v, name, path }))));
    const distinct = new Map(names.map((n) => [n, new Set(found.filter((f) => f.name === n).map((f) => f.value))]));
    const differs = names.filter((n) => distinct.get(n).size > 1);
    const rows = found.map((f) => ({ text: `${f.path}, line ${f.line}, gives \`${f.name}\` the value ${f.value}.`, basis: "stated_value", confidence: 1, at: { path: f.path, line: f.line, end_line: f.line } }));
    return { rows, differs, distinct: Object.fromEntries([...distinct].map(([n, s]) => [n, [...s].sort(compare)])) };
  }

  function answer(question, { as_of = null } = {}) {
    const q = interpret(question, index);
    if (!q) return null;
    const gaps = q.unknown.length ? ["name_not_in_index"] : [], ts = q.targets.map((t) => (t.kind === "symbol" ? { ...t, matches: mainly(t.matches) } : t));
    if (q.workflow === "values") {
      const v = values(ts, q.unknown);
      if (!v.rows.length) return collect("values", ts, [], { gaps, reason: "no_stated_value" });
      return collect("values", ts, v.rows, { gaps: v.differs.length ? ["whether_the_values_must_agree_needs_a_reader"] : [], conflict: { differs: v.differs, values: v.distinct } });
    }
    if (!ts.length) return collect(q.workflow, [], [], { gaps, reason: "name_not_in_index" });
    const vague = ts.find((t) => t.kind === "symbol" && t.matches.length > MAX_DEFINITIONS);
    if (vague && q.workflow !== "definition") return collect(q.workflow, ts, definitions(vague), { gaps: [...gaps, "ambiguous_name"], answers: false, reason: "ambiguous_name" });
    if (q.workflow === "history") { const h = history(ts, as_of); return collect("history", ts, h.rows, { gaps: [...gaps, ...h.gaps] }); }
    const own = new Set(nodesOf(ts).map((n) => n.path)), blind = ["callers", "impact", "tests"].includes(q.workflow) || index.unresolved.some((u) => own.has(u.from.path));
    const rows = RUN[q.workflow](ts, question, gaps);
    return collect(q.workflow, ts, rows, { gaps: [...gaps, ...(blind ? ["index_cannot_see_every_link"] : [])] });
  }

  return Object.freeze({
    commit: index.commit, answer,
    /** An older version is accepted only when its commit is part of the history of the pinned one. */
    historical: (c) => c.commit !== index.commit && isAncestor(clone, c.commit, index.commit),
    verify: (citation, text) => (citation.kind === "git" ? citationProblem(clone, citation, text) : "document_not_verifiable"),
  });
}
