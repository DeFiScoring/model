// Builds a feature specification from evidence and fixed rules. It writes no claim of its own: each statement has a source, a rule or "unknown".
import { readFileSync } from "node:fs";
import { assertContract } from "../contracts/index.mjs";
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { contentDigest, locate, sourceProblem } from "./records.mjs";
import { schedule } from "./schedule.mjs";
import { code, isPath, words } from "./text.mjs";

const doc = JSON.parse(readFileSync(new URL("./workflows.v1.json", import.meta.url), "utf8"));
export const WORKFLOWS = Object.freeze(doc.kinds);
const RULES_DIGEST = digest(doc);
export const SPEC = "dsi.feature-spec.v1";
export const SECTIONS = Object.freeze(["business_objective", "technical_objective", "evidence_and_limits", "affected_users", "alternatives", "reusable_components", "files_and_symbols", "database_impact", "api_impact", "dependencies", "sequence", "effort", "security", "performance", "tests", "regression_tests", "acceptance_criteria", "ownership", "rollout", "rollback", "reversibility", "documentation", "decisions"]);
const BASIS = ["cited", "rule", "unknown"];
/** Repositories that DSI may not write to. Their work items are proposals for the people who own them. */
export const READ_ONLY = Object.freeze(["defiscoring/website"]);

const cited = (text, sources) => { const s = sources.filter(Boolean); return s.length ? { text, basis: "cited", sources: s } : { text: `${text} The source could not be cited.`, basis: "unknown", sources: [] }; };
const rule = (text) => ({ text, basis: "rule", sources: [] });
const unknown = (text) => ({ text, basis: "unknown", sources: [] });

const workflow = (kind) => (Object.hasOwn(WORKFLOWS, kind) ? WORKFLOWS[kind] : fail("abstained", "unsupported_workflow"));

/** The workflows that fit, best first. Paths count more than words, because anyone can write any word. One word alone is no evidence. */
export function classify({ targets = [], text = "" }) {
  const w = new Set(words(text)), scores = [];
  for (const [kind, k] of Object.entries(WORKFLOWS)) {
    const p = targets.filter((t) => k.signals.paths.some((re) => new RegExp(re, "i").test(t.split("#")[0]))).length, t = k.signals.words.filter((x) => words(x).every((y) => w.has(y))).length;
    if (p || t > 1) scores.push({ kind, paths: p, words: t });
  }
  return scores.sort((a, b) => b.paths - a.paths || b.words - a.words || compare(a.kind, b.kind));
}

/** Files that can feel a change, through edges of the code index. Without an index the answer is unknown: null. */
export function reach(facts, targets, { depth = 4, min = 0.3 } = {}) {
  if (!facts?.data.edges) return null;
  const back = new Map(), put = (to, from, c) => (back.get(to) ?? back.set(to, []).get(to)).push([from, c]);
  for (const e of facts.data.edges) if (e.type === "tested-by") put(e.from, e.to, e.confidence); else put(e.to, e.from, e.confidence);
  const best = new Map(targets.map((t) => [t, 1]));
  let front = [...targets];
  for (let d = 0; d < depth && front.length; d++) {
    const next = new Set();
    for (const t of front) for (const [from, c] of back.get(t) ?? []) { const v = best.get(t) * c; if (v >= min && v > (best.get(from) ?? 0)) { best.set(from, v); next.add(from); } }
    front = [...next].sort(compare);
  }
  const out = { sources: [], tests: [], docs: [], other: [] };
  for (const [path, confidence] of [...best].filter(([p]) => !targets.includes(p)).sort((a, b) => b[1] - a[1] || compare(a[0], b[0]))) { const r = facts.data.files[path]?.role; out[r === "source" ? "sources" : r === "test" ? "tests" : ["doc", "decision"].includes(r) ? "docs" : "other"].push({ path, confidence: Math.round(confidence * 1e4) / 1e4 }); }
  return out;
}

/** Work items for one workflow. A scope that evidence does not give stays null, so no writer can take it. */
export function decompose(kind, { targets = [], tests = [], docs = [], prefix = kind }) {
  const k = workflow(kind), id = (s) => `${prefix}.${s}`, files = [...new Set(targets.map((t) => t.split("#")[0]))].sort(compare);
  const migrations = files.filter((f) => /(?:^|\/)migrations\//.test(f)), some = (l) => (l.length ? l : null);
  return k.steps.map((s) => ({
    id: id(s.id), title: s.title, work: s.work, deps: s.after.map(id), risk: k.risk, hours: s.hours,
    write: s.writes === "none" ? [] : s.writes === "tests" ? some(tests) : s.writes === "docs" ? some(docs) : kind === "d1_migration" ? some(s.id === "expand" ? migrations : files.filter((f) => !migrations.includes(f))) : some(files),
  }));
}

/** A shared Task for one item, proposed only. profileFor comes from the orchestrator (#16). */
export function toTask(item, { repo, base_sha, read, budget, profileFor, at, prefix = "task.plan" }) {
  const locked = READ_ONLY.includes(repo.toLowerCase()), write = !locked && item.write?.length > 0;
  const missing = [...(item.write === null ? ["write_scope_unknown"] : []), ...(locked && item.write?.length !== 0 ? ["repository_is_read_only"] : [])].sort(compare);
  return assertContract("task", {
    schema: "dsi.task.v1", id: `${prefix}.${item.id}`.replace(/_/g, "-"), parent: null, title: item.title, goal: `${item.title}. This is a proposal: a person must accept it first.`, profile: profileFor(item.work, write ? "write" : "read-only"), mode: write ? "write" : "read-only", state: "proposed",
    target: { repo, base_sha }, scope: { read, write: write ? item.write : [], exclude: [] }, depends_on: item.deps.map((d) => `${prefix}.${d}`.replace(/_/g, "-")), evidence_ids: [], missing_evidence: missing, budget, lease: null, checkpoint: null, terminal_reason: null, created_at: at, updated_at: at,
  });
}

/**
 * @param request { title, kind?, issue?, targets: [path or path#symbol] }
 * @param ctx { snapshot, facts, report? } Both snapshot and facts are pinned, so the same request gives the same bytes.
 */
export function buildSpec(request, { snapshot = null, facts = null, report = null }) {
  if (report && (!snapshot || report.inputs.backlog !== contentDigest(snapshot))) fail("drift", "report_of_another_backlog");
  const issue = request.issue === undefined ? null : snapshot?.issues.find((x) => x.number === request.issue) ?? fail("unavailable", "issue_not_in_snapshot");
  const targets = [...new Set(request.targets ?? [])].sort(compare);
  if (targets.some((t) => !isPath(t.split("#")[0]))) fail("usage", "bad_target");
  const text = `${request.title ?? issue?.title ?? ""}\n${issue?.body.slice(0, 2000) ?? ""}`, fits = classify({ targets, text });
  const kind = request.kind ?? (fits.length && (fits.length === 1 || fits[0].paths > fits[1].paths || fits[0].words > fits[1].words) ? fits[0].kind : fail("abstained", fits.length ? "several_workflows_fit" : "no_workflow_fits", fits.slice(0, 4).map((f) => f.kind).join(", ")));
  const k = workflow(kind);
  const files = [...new Set(targets.map((t) => t.split("#")[0]))], present = facts ? files.filter((f) => facts.under(f).length) : [], near = facts ? reach(facts, present.flatMap((f) => facts.under(f))) : null;
  const S = Object.fromEntries(SECTIONS.map((s) => [s, []])), put = (s, ...x) => S[s].push(...x);
  const from = (span, field) => (issue ? locate(snapshot, "issue", issue, span, field) : null), quote = (span) => issue.body.slice(span.start, span.end).replace(/\s+/g, " ").trim().slice(0, 600);
  const cite = (path, span) => facts.cite(path, span), citeRoute = (r) => facts.citeBytes(r.source, r.span), first = (list, n) => list.slice(0, n);
  const more = (s, list, n, what) => { if (list.length > n) put(s, unknown(`${list.length - n} more ${what} are in reach and are not listed here..`)); };

  put("business_objective", unknown("Nobody has recorded which user or business result this change must reach, or how to measure it."));
  if (issue?.parsed.objective && quote(issue.parsed.objective)) put("technical_objective", { ...cited(quote(issue.parsed.objective), [from(issue.parsed.objective)]), quoted: true });
  else if (issue) put("technical_objective", { ...cited(issue.title, [from({ start: 0, end: issue.title.length }, "title")]), quoted: true });
  else put("technical_objective", unknown(`The request states only a title: "${(request.title ?? "none").replaceAll("`", "'")}".`));

  if (!facts) put("evidence_and_limits", unknown("No repository revision was supplied, so nothing here was compared with code."));
  for (const f of files) { if (!facts) continue; const c = facts.under(f); put("evidence_and_limits", c.length ? cited(`${code(f)} exists at the pinned revision.`, [cite(c[0])]) : unknown(`${code(f)} does not exist at the pinned revision${facts.renamed(f) ? `. It is now ${code(facts.renamed(f))}` : ". It may be new, or the name may be wrong"}.`)); }
  if (facts) for (const d of facts.data.debt.filter((x) => present.some((f) => facts.under(f).includes(x.path))).slice(0, 10)) put("evidence_and_limits", cited(`${code(d.path)} has a ${d.kind.replace("_", " ")} mark.`, [cite(d.path, d.span)]));
  if (facts?.data.edges === null) put("evidence_and_limits", unknown("No code index was supplied, so callers, routes, tables and tests are not known."));
  for (const g of snapshot?.gaps ?? []) put("evidence_and_limits", unknown(`The backlog snapshot has a gap: ${g.replaceAll("_", " ")}.`));

  const hit = new Set([...present.flatMap((f) => facts?.under(f) ?? []), ...(near?.sources ?? []).map((x) => x.path)]);
  const routes = [...new Map((facts?.data.routes ?? []).filter((r) => hit.has(r.handler.path) || hit.has(r.source)).map((r) => [`${r.route.method} ${r.route.path} ${r.handler.path}`, r])).values()], changed = new Set(present.flatMap((f) => facts?.under(f) ?? []));
  const tables = (facts?.data.tables ?? []).filter((t) => t.migrations.some((m) => changed.has(m)));
  const queries = facts?.data.edges ? near : null;
  const name = (r) => `${r.route.method ?? ""} ${r.route.path}`.trim();
  if (routes.length) put("affected_users", ...first(routes, 10).map((r) => cited(`Clients of ${code(name(r))} can see a change.`, [citeRoute(r)])));
  put("affected_users", unknown("The number of affected users is not known. No usage data was read."));
  put("alternatives", ...k.alternatives.map((a) => rule(`${a.option}. Choose this when: ${a.when.charAt(0).toLowerCase()}${a.when.slice(1)}.`)), rule("Do nothing. Choose this when the evidence does not show a problem."));

  if (facts?.data.symbols) {
    const want = new Set(words(text)), own = changed;
    const found = facts.data.symbols.filter((s) => !own.has(s.path) && facts.data.files[s.path].role === "source").map((s) => ({ s, n: new Set(words(s.name)).intersection(want).size })).filter((x) => x.n >= 2).sort((a, b) => b.n - a.n || compare(a.s.path + a.s.name, b.s.path + b.s.name));
    for (const { s } of first(found, 5)) put("reusable_components", cited(`${code(s.name)} in ${code(s.path)} has a similar name. Whether it fits was not checked.`, [facts.citeBytes(s.path, s.span)]));
  }
  if (!S.reusable_components.length) put("reusable_components", unknown(facts?.data.symbols ? "No symbol with a similar name was found. That does not prove there is none." : "Existing components were not searched, because no code index was supplied."));

  for (const t of targets) { const [path, symbol] = t.split("#"); if (!facts || !facts.under(path).length) { put("files_and_symbols", unknown(`${code(t)} was requested and not found.`)); continue; } const s = symbol ? facts.symbol(symbol).find((x) => x.path === path) : null; put("files_and_symbols", symbol && !s ? unknown(`${code(symbol)} was not found in ${code(path)}.`) : cited(`Change ${code(t)}.`, [s ? facts.citeBytes(path, s.span) : cite(facts.under(path)[0])])); }
  if (near) for (const x of first(near.sources, 15)) put("files_and_symbols", cited(`Check ${code(x.path)}. It depends on the change, with index confidence ${x.confidence}.`, [cite(x.path)]));
  if (near) more("files_and_symbols", near.sources, 15, "source files");
  if (!targets.length) put("files_and_symbols", unknown("The request names no file."));

  put("database_impact", ...(tables.length ? tables.map((t) => cited(`The change touches a migration of table ${code(t.name)}.`, t.migrations.filter((m) => changed.has(m)).slice(0, 3).map((m) => cite(m)))) : [queries && !k.impact.includes("database") ? unknown("The changed files define no table. Queries inside them were not compared.") : unknown("The affected tables, rows and readers are not known.")]));
  put("api_impact", ...(routes.length ? first(routes, 15).map((r) => cited(`${code(name(r))} is served by ${code(r.handler.path)}.`, [citeRoute(r)])) : [unknown(queries ? "No route was found in reach of the change. The index can miss a computed route." : "The affected routes are not known.")]));

  more("api_impact", routes, 15, "routes");

  if (issue) { for (const d of issue.parsed.depends_on) { const t = snapshot.issues.find((x) => x.number === d.number) ?? snapshot.pulls.find((x) => x.number === d.number); put("dependencies", t ? cited(`Depends on item ${d.number}, which is ${t.state}.`, [from(d)]) : cited(`Depends on item ${d.number}, which is not in the snapshot.`, [from(d)])); } if (!issue.parsed.dependencies_stated) put("dependencies", unknown("The issue does not state its dependencies.")); }
  if (kind === "dependency_upgrade" && facts) for (const d of facts.data.dependencies.filter((x) => words(x.name).every((w) => words(text).includes(w)))) put("dependencies", cited(`${code(d.name)} is at ${code(d.range)} in ${code(d.path)}.`, [d.span && cite(d.path, d.span)]));
  if (!S.dependencies.length) put("dependencies", unknown("No dependency was stated or found."));

  const tests = near ? near.tests.map((x) => x.path) : [], docs = facts ? facts.data.documents.filter((d) => d.paths.some((p) => files.includes(p.path))).map((d) => d.path) : [];
  const items = decompose(kind, { targets, tests: issue ? [...tests, ...issue.parsed.owned_paths.map((p) => p.path).filter((p) => /(?:^|\/)tests?\//.test(p))] : tests, docs, prefix: kind.replaceAll("_", "-") });
  const { plan } = schedule(items, { max_writers: 1 }), h = plan.hours;
  put("sequence", ...items.map((x) => rule(`${x.id}: ${x.title}.${x.deps.length ? ` After ${x.deps.join(", ")}.` : ""}${x.write === null ? " Its files are not known yet." : ""}`)));
  put("effort", rule(`${h.work_low} to ${h.work_high} hours, most likely ${h.work_likely}. These are starting values from a rule table, not measurements.`), unknown(`No finished task of this kind was compared. ${near ? `The change reaches ${near.sources.length} source files and ${near.tests.length} tests.` : "The reach of the change is not known, so the high value can be too low."}`));
  put("security", ...k.security.map(rule)); put("performance", ...k.performance.map(rule), unknown("No current measurement was supplied."));
  put("tests", ...k.tests.map(rule), ...first(near?.tests ?? [], 15).map((x) => cited(`Run ${code(x.path)}.`, [cite(x.path)])));
  if (near) more("tests", near.tests, 15, "tests");
  if (!near?.tests.length) put("tests", unknown(near ? "The index links no test to the changed files." : "The tests that cover the change are not known."));
  put("regression_tests", ...k.regression.map(rule));
  if (facts) for (const c of first(facts.data.defects.filter((d) => facts.data.commits.find((x) => x.sha === d.sha).files.some((f) => changed.has(f.path))), 5)) put("regression_tests", { ...unknown(`An earlier commit ${c.sha.slice(0, 12)} repaired these files (${c.classes.join(", ").replaceAll("_", " ")}). Check that a test covers it.`), commit: c.sha });
  put("acceptance_criteria", ...(issue?.parsed.criteria ?? []).map((c) => ({ ...cited(c.text, [from(c)]), quoted: true })));
  if (!issue?.parsed.criteria.length) put("acceptance_criteria", unknown("No acceptance criteria are recorded. A person must write them before work starts."));
  put("acceptance_criteria", rule("The new test fails on the base revision and passes on the change."), rule("A person who is not the author reviews the change."));
  put("ownership", ...(issue?.parsed.owned_paths ?? []).map((o) => cited(`The issue claims ${code(o.path)}.`, [from(o)])), unknown("Nobody has recorded which person answers for this change after it is released."));
  put("rollout", rule("A person merges and deploys. Nothing here can do that."), ...(items.length > 1 ? [rule(`Release in this order: ${items.map((x) => x.id).join(", ")}. Check each step before the next one.`)] : []), unknown("Nobody has recorded when this is released, for whom first, or which sign would stop it."));
  put("rollback", ...k.rollback.map(rule));
  put("reversibility", rule(kind === "d1_migration" || tables.length ? "This changes stored data. Reverting the code does not undo a migration that ran, and rows written since then stay." : "Reverting the commit undoes the code. Data, cache entries and messages that it already wrote stay."), unknown("Nobody has tried the way back."));
  put("documentation", ...k.documentation.map(rule), ...first(docs, 10).map((p) => cited(`Check ${code(p)}, which names a changed file.`, [cite(p)])));
  put("decisions", ...k.decisions.map((d) => unknown(d)));
  if (facts) for (const d of facts.data.documents.filter((x) => facts.data.decisions.includes(x.path) && x.paths.some((p) => files.includes(p.path)))) put("decisions", cited(`${code(d.path)} is a decision about these files${d.superseded_by ? " and it is superseded" : ""}. Confirm that it still applies.`, [cite(d.path)]));

  const mine = (report?.findings ?? []).filter((f) => issue && f.subjects.some((s) => s.type === "issue" && s.number === issue.number));
  // These concern every subject. In the other findings the first subject has the problem, and the rest explain it.
  const MUTUAL = new Set(["duplicate_issue", "circular_dependency", "multiple_writers", "conflicting_ownership"]), about = (f) => MUTUAL.has(f.kind) || (f.subjects[0].type === "issue" && f.subjects[0].number === issue.number);
  const STOP = new Set(["circular_dependency", "blocked_issue", "existing_pull_request", "multiple_writers", "conflicting_ownership", "duplicate_issue", "already_implemented", "missing_acceptance_criteria", "missing_ownership", "stale_plan", "missing_dependency", "missing_dependency_information", "reopened_regression", "partially_implemented", "overlapping_implementation", "milestone_order"]);
  const blockers = mine.filter((f) => STOP.has(f.kind) && about(f)).map((f) => ({ finding: f.id, kind: f.kind, status: f.status, reason: f.reason }));
  if (issue?.state === "closed") blockers.push({ finding: null, kind: "closed_issue", status: "verified", reason: "issue_is_closed" });
  const target = facts?.repo ?? snapshot?.repo ?? null;
  const spec = {
    schema: SPEC, title: request.title ?? issue?.title ?? fail("usage", "title_required"), kind, workflow: k.label, risk: k.risk, request: { ...request, targets }, issue: issue?.number ?? null,
    repository: facts ? { repo: facts.repo, commit: facts.commit } : null, inputs: { backlog: snapshot ? contentDigest(snapshot) : null, repository: facts?.digest ?? null, report: report ? digest(report) : null, rules: RULES_DIGEST },
    status: report === null || !issue ? "not_reconciled" : blockers.length ? "needs_review_first" : "ready_for_review", blockers, writable: target !== null && !READ_ONLY.includes(target.toLowerCase()),
    sections: S, plan, unknowns: SECTIONS.reduce((n, s) => n + S[s].filter((x) => x.basis === "unknown").length, 0),
  };
  return { spec, digest: digest(spec) };
}

/** Whether a quoted statement is the text at its source. */
function quotes(text, ref, snapshot) {
  const x = (ref.type === "issue" ? snapshot.issues : snapshot.pulls).find((y) => y.number === ref.number), flat = (s) => s.replace(/\s+/g, " ").trim().slice(0, 600);
  return flat((ref.field === "title" ? x.title : x.body).slice(ref.start, ref.end)) === flat(text);
}

/** Every section is filled, and every cited statement resolves. An empty list means the specification can be read, not that it is right. */
export function specProblems(spec, { snapshot = null, facts = null, references = [] }) {
  const out = [], repos = new Map([facts, ...references].filter(Boolean).map((f) => [f.repo, f]));
  if (spec?.schema !== SPEC) return ["bad_schema"];
  for (const s of SECTIONS) {
    if (!spec.sections[s]?.length) { out.push(`${s}:empty`); continue; }
    for (const [i, x] of spec.sections[s].entries()) {
      if (!BASIS.includes(x.basis) || typeof x.text !== "string" || !x.text) out.push(`${s}.${i}:bad_statement`);
      else if ((x.basis === "cited") !== x.sources.length > 0) out.push(`${s}.${i}:${x.basis === "cited" ? "no_source" : "unexpected_source"}`);
      else for (const r of x.sources) { const p = sourceProblem(r, { snapshot: snapshot ?? { issues: [], pulls: [] }, cite: (c) => (repos.has(c.repo) ? repos.get(c.repo).check(c) : "repository_not_available") }); if (p) out.push(`${s}.${i}:${p}`); else if (x.quoted && !quotes(x.text, r, snapshot)) out.push(`${s}.${i}:quote_differs_from_source`); }
    }
  }
  return out.sort(compare);
}
