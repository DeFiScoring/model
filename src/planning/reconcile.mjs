// Compares the backlog with itself, with pull requests and with one repository revision. Every result is a finding for a person.
// verified: each stated fact was checked exactly. probable: a comparison or a statement by an author. unknown: evidence is missing.
import { utcMillis } from "../contracts/index.mjs";
import { compare, digest } from "../lib/canonical.mjs";
import { ownerOf } from "../repo/check.mjs";
import { cycles } from "./graph.mjs";
import { contentDigest, locate } from "./records.mjs";
import { comparable, excluded } from "./repository.mjs";
import { overlappingPairs, scopeIndex } from "./scopes.mjs";
import { similarPairs } from "./similar.mjs";
import { covers } from "./text.mjs";

export const REPORT = "dsi.backlog-report.v1";
/** Chosen on the development half of the synthetic backlog. See README.md. */
export const LIMITS = Object.freeze({ duplicate: 0.48, stale_pull_days: 30 });
const overlaps = (a, b) => covers(a, b) || covers(b, a);
const DAY = 86_400_000;

/** Requirements are the acceptance criteria of an issue. A state here is about names in the text, not about behavior. */
export function requirements(snapshot, facts) {
  return snapshot.issues.flatMap((x) => x.parsed.criteria.map((c, i) => {
    const inside = (s) => s.start >= c.start && s.end <= c.end;
    const anchors = [...x.parsed.mentions.filter(inside).map((m) => ({ type: "path", value: m.path })), ...x.parsed.symbols.filter(inside).map((s) => ({ type: "symbol", value: s.name }))];
    const base = { id: `req.${x.number}.${i + 1}`, issue: x.number, checked: c.checked, source: locate(snapshot, "issue", x, c), anchors };
    if (!anchors.length) return { ...base, state: "unknown", reason: "names_no_file_or_symbol" };
    if (!facts) return { ...base, state: "unknown", reason: "repository_not_supplied" };
    const found = anchors.map((a) => (a.type === "path" ? facts.under(a.value).length > 0 : facts.data.symbols ? facts.symbol(a.value).length > 0 : null));
    if (found.includes(null)) return { ...base, state: "unknown", reason: "code_index_not_supplied" };
    const n = found.filter(Boolean).length;
    return { ...base, state: n === found.length ? "named_parts_exist" : n ? "some_named_parts_exist" : "no_named_part_exists", reason: null };
  }));
}

/**
 * @param facts result of readRepository, or null
 * @param options { at, ownership, limits, references }. references: facts of other repositories that issues cite
 */
export function reconcile(snapshot, facts = null, { at = snapshot.observed_at, ownership = null, limits = LIMITS, references = [] } = {}) {
  if (facts && facts.repo !== snapshot.repo) facts = null;
  const issues = new Map(snapshot.issues.map((x) => [x.number, x])), pulls = new Map(snapshot.pulls.map((p) => [p.number, p]));
  const open = snapshot.issues.filter((x) => x.state === "open"), openPulls = snapshot.pulls.filter((p) => p.state === "open"), all = snapshot.complete;
  const findings = [];
  const I = (n) => ({ type: "issue", number: n }), P = (n) => ({ type: "pull", number: n }), F = (path) => ({ type: "file", path });
  const at_ = (x, span, field) => locate(snapshot, "issue", x, span, field), pat = (p, want = "title") => { const field = p[want] ? want : "title"; return locate(snapshot, "pull", p, { start: 0, end: p[field].length }, field); }, whole = (x) => at_(x, { start: 0, end: x.title.length }, "title");
  const add = (kind, status, reason, subjects, evidence, detail = {}) => findings.push({ kind, status, reason, subjects, evidence: evidence.filter(Boolean), detail, route: "human_review" });

  // Duplicates
  const paired = new Set(), key = (a, b) => `${Math.min(a, b)}-${Math.max(a, b)}`;
  const pair = (a, b, status, reason, detail) => { if (a === b || paired.has(key(a, b))) return; paired.add(key(a, b)); const [x, y] = [issues.get(Math.min(a, b)), issues.get(Math.max(a, b))]; if (x.state !== "open" && y.state !== "open") return; add("duplicate_issue", status, reason, [I(x.number), I(y.number)], [whole(x), whole(y)], detail); };
  const readable = snapshot.issues.filter((x) => x.title);
  for (const p of similarPairs(readable.filter((x) => !x.truncated && x.body.length >= 40), { method: "exact" })) pair(p.a, p.b, "verified", "same_text_after_normalization", { score: 1 });
  for (const x of snapshot.issues) for (const r of x.parsed.relations.filter((y) => y.kind === "duplicate_of")) if (issues.has(r.number)) pair(x.number, r.number, "probable", "stated_by_an_author", {}); else if (x.state === "open") add("duplicate_issue", "unknown", "referenced_item_not_in_snapshot", [I(x.number)], [at_(x, r)], { number: r.number });
  for (const p of similarPairs(readable, { min: limits.duplicate })) pair(p.a, p.b, "probable", "similar_text_and_names", { score: p.score });

  // Dependencies
  const deps = new Map(snapshot.issues.map((x) => [x.number, x.parsed.depends_on]));
  for (const group of cycles(open.map((x) => ({ id: x.number, deps: x.parsed.depends_on.map((d) => d.number) })))) add("circular_dependency", "verified", "each_issue_waits_for_another", group.map(I), group.flatMap((n) => deps.get(n).filter((d) => group.includes(d.number)).map((d) => at_(issues.get(n), d))));
  for (const x of open) {
    const waiting = [];
    for (const d of x.parsed.depends_on) {
      const t = issues.get(d.number), p = pulls.get(d.number);
      if (t ? t.state === "open" : p ? p.state === "open" : false) waiting.push(d);
      else if (!t && p?.state === "closed") add("missing_dependency", "verified", "depends_on_unmerged_closed_pull_request", [I(x.number), P(d.number)], [at_(x, d)]);
      else if (!t && !p) add("missing_dependency", all.issues && all.pulls ? "verified" : "unknown", all.issues && all.pulls ? "referenced_item_does_not_exist" : "referenced_item_not_in_snapshot", [I(x.number)], [at_(x, d)], { number: d.number });
      else if (t && t.state_reason === "not_planned") add("missing_dependency", "verified", "dependency_was_closed_as_not_planned", [I(x.number), I(d.number)], [at_(x, d)]);
      const from = /^M(\d+)/.exec(x.milestone ?? x.parsed.milestone_tag ?? "")?.[1], to = t && /^M(\d+)/.exec(t.milestone ?? t.parsed.milestone_tag ?? "")?.[1];
      if (t?.state === "open" && from && to && Number(to) > Number(from)) add("milestone_order", "verified", "depends_on_a_later_milestone", [I(x.number), I(d.number)], [at_(x, d), whole(x), whole(t)], { milestone: `M${from}`, dependency_milestone: `M${to}` });
    }
    if (waiting.length) add("blocked_issue", "verified", "open_dependency", [I(x.number), ...waiting.map((d) => (issues.has(d.number) ? I(d.number) : P(d.number)))], waiting.map((d) => at_(x, d)));
    // A cut or unreadable text can hide what is looked for here, so nothing is called missing then.
    const absent = (kind, reason, unclear) => add(kind, x.truncated || unclear ? "unknown" : "verified", x.truncated ? "issue_text_truncated" : unclear ? "statement_could_not_be_read" : reason, [I(x.number)], [whole(x)]);
    if (!x.parsed.dependencies_stated || x.parsed.dependencies_unclear) absent("missing_dependency_information", "no_dependency_statement", x.parsed.dependencies_unclear);
    if (!x.parsed.criteria.length) absent("missing_acceptance_criteria", "no_criteria_list", x.parsed.criteria_unclear);
    if (!x.parsed.owned_paths.length || x.parsed.ownership_unclear) absent("missing_ownership", "no_owned_path_named", x.parsed.ownership_unclear);
    if (ownership) for (const o of x.parsed.owned_paths) {
      const owner = ownerOf(ownership, o.path);
      if (owner === null) add("missing_ownership", "verified", "path_not_in_ownership_file", [I(x.number), F(o.path)], [at_(x, o)]);
      else if (owner !== x.number) add("conflicting_ownership", "verified", "path_registered_to_another_issue", [I(x.number), I(owner), F(o.path)], [at_(x, o)]);
    }
  }

  /* The longest registered prefix owns a file, so a registered area inside another one is not a collision. */
  const separate = (x, a, y, b) => ownership !== null && a !== b && ownerOf(ownership, a) === x && ownerOf(ownership, b) === y;

  // Writers. A shared path between a pull request and the issue it serves is not a conflict.
  for (const [i, j] of overlappingPairs(open.map((x) => x.parsed.owned_paths.map((o) => o.path)))) { const x = open[i], y = open[j]; for (const a of x.parsed.owned_paths) for (const b of y.parsed.owned_paths) if (overlaps(a.path, b.path) && !separate(x.number, a.path, y.number, b.path)) add("multiple_writers", "verified", "issues_claim_overlapping_paths", [I(x.number), I(y.number), F(a.path.length >= b.path.length ? a.path : b.path)], [at_(x, a), at_(y, b)]); }
  const byPath = new Map();
  for (const p of openPulls) for (const f of p.paths) for (const q of new Set([f.path, f.previous])) if (q) (byPath.get(q) ?? byPath.set(q, new Set()).get(q)).add(p.number);
  const shared = new Map();
  for (const [path, set] of byPath) { const list = [...set].sort((a, b) => a - b); for (let i = 0; i < list.length; i++) for (const b of list.slice(i + 1)) { const k = `${list[i]}-${b}`; (shared.get(k) ?? shared.set(k, { a: list[i], b, paths: [] }).get(k)).paths.push(path); } }
  const stacked = (a, b) => a.base_ref !== null && a.base_ref === b.head_ref && b.head === "same_repository";
  for (const { a, b, paths } of shared.values()) { const [p, q] = [pulls.get(a), pulls.get(b)]; if (stacked(p, q) || stacked(q, p)) continue; add("multiple_writers", "verified", "open_pull_requests_change_the_same_files", [P(a), P(b)], [pat(p), pat(q)], { paths: paths.sort(compare).slice(0, 50), count: paths.length }); }
  for (const p of openPulls) if (!p.paths_complete) add("multiple_writers", "unknown", "changed_files_incomplete", [P(p.number)], [pat(p)]);

  // Pull requests that serve an issue
  const changed = scopeIndex(openPulls.flatMap((p, i) => p.paths.map((f) => [i, f.path])));
  const serving = new Map();
  for (const p of snapshot.pulls) for (const [how, list] of Object.entries(p.links)) for (const n of list) if (issues.has(n)) (serving.get(n) ?? serving.set(n, []).get(n)).push({ p, how });
  for (const x of open) {
    const live = (serving.get(x.number) ?? []).filter((s) => s.p.state === "open");
    for (const { p, how } of live) add("existing_pull_request", "verified", how === "closes" ? "open_pull_request_says_it_closes_the_issue" : "open_pull_request_refers_to_the_issue", [I(x.number), P(p.number)], [pat(p, "body")], { head: p.head });
    const heads = live.filter((s) => s.how === "closes");
    if (heads.length > 1) add("overlapping_implementation", "verified", "several_open_pull_requests_close_one_issue", [I(x.number), ...heads.map((s) => P(s.p.number))], heads.map((s) => pat(s.p, "body")));
    const touching = new Set(x.parsed.owned_paths.flatMap((o) => [...changed.inside(o.path)]));
    for (const i of [...touching].sort((a, b) => a - b)) if (!live.some((s) => s.p === openPulls[i])) {
      const p = openPulls[i];
      const hit = p.paths.filter((f) => x.parsed.owned_paths.some((o) => covers(o.path, f.path))).map((f) => f.path);
      if (hit.length) add("existing_pull_request", "probable", "unlinked_pull_request_changes_owned_paths", [I(x.number), P(p.number)], [pat(p), ...x.parsed.owned_paths.slice(0, 1).map((o) => at_(x, o))], { paths: hit.slice(0, 50) });
    }
    if (!live.length && !all.pulls) add("existing_pull_request", "unknown", "pull_request_list_incomplete", [I(x.number)], [whole(x)]);
  }

  // Implementation state
  const needs = requirements(snapshot, facts), needsOf = Map.groupBy(needs, (r) => r.issue);
  for (const x of open) {
    const merged = (serving.get(x.number) ?? []).filter((s) => s.p.state === "merged"), closed = merged.filter((s) => s.how === "closes"), evidence = merged.map((s) => pat(s.p, "body"));
    const last = closed.map((s) => s.p.merged_at).sort(compare).at(-1);
    // A merge after the last change of the issue came after the reopening, so it can be the repair.
    if (x.state_reason === "reopened" && !(last && x.updated_at && compare(x.updated_at, last) < 0)) { add("reopened_regression", closed.length ? "verified" : "probable", closed.length ? "reopened_after_a_merged_fix" : "reopened_without_a_linked_merge", [I(x.number), ...closed.map((s) => P(s.p.number))], [whole(x), ...evidence], { last_merge: last ?? null }); continue; }
    const reqs = needsOf.get(x.number) ?? [], subjects = [I(x.number), ...merged.map((s) => P(s.p.number))];
    if (closed.length) {
      const inside = facts ? closed.map((s) => (s.p.merge_commit_sha ? facts.contains(s.p.merge_commit_sha) : null)) : [null], cut = facts !== null && closed.some((s) => s.p.merge_commit_sha && !facts.covered(s.p.merge_commit_sha));
      const files = facts ? closed.flatMap((s) => s.p.paths.filter((f) => f.status !== "removed").map((f) => f.path)) : [];
      const gone = facts ? files.filter((f) => !facts.exists(f) && !facts.renamed(f)) : [];
      const undone = facts ? closed.map((s) => s.p.merge_commit_sha && facts.revertOf(s.p.merge_commit_sha, s.p.number)).filter(Boolean) : [];
      const openBoxes = reqs.some((r) => r.checked === false);
      if (inside.includes(null)) add("already_implemented", "unknown", facts ? "merge_commit_not_available" : "repository_not_supplied", subjects, evidence);
      else if (inside.includes(false)) add("partially_implemented", "probable", "merge_is_not_in_this_revision", subjects, evidence);
      else if (undone.length) add("partially_implemented", "verified", "merge_was_reverted", subjects, evidence, { reverted_by: undone });
      else if (gone.length || openBoxes) add("partially_implemented", "probable", gone.length ? "merged_files_are_gone" : "unchecked_criteria_remain", subjects, evidence, { missing: gone.slice(0, 20) });
      else if (x.truncated) add("already_implemented", "unknown", "issue_text_truncated", subjects, evidence);
      else if (cut) add("already_implemented", "unknown", "history_truncated_so_a_revert_can_be_missing", subjects, evidence);
      // Without a checked list there is nothing that says the work is complete.
      else if (!reqs.length || reqs.some((r) => r.checked === null)) add("already_implemented", "probable", "merged_without_checked_criteria", subjects, evidence);
      else add("already_implemented", "verified", "closing_pull_request_is_in_this_revision", subjects, evidence);
      continue;
    }
    // New work names parts that do not exist yet, and old text names parts that were renamed. Only a person can tell.
    const nowhere = reqs.filter((r) => r.state === "no_named_part_exists");
    if (nowhere.length) add("missing_named_part", "unknown", "criterion_names_nothing_at_this_revision", [I(x.number)], nowhere.map((r) => r.source), { names: [...new Set(nowhere.flatMap((r) => r.anchors.map((a) => a.value)))].sort(compare).slice(0, 20), renamed: facts ? Object.fromEntries(nowhere.flatMap((r) => r.anchors.filter((a) => a.type === "path").map((a) => [a.value, facts.renamed(a.value)])).filter(([, to]) => to)) : {} });
    if (merged.length) { add("partially_implemented", "probable", "related_pull_requests_were_merged", subjects, evidence); continue; }
    const named = reqs.filter((r) => r.anchors.length), exist = named.filter((r) => r.state === "named_parts_exist"), some = named.filter((r) => ["named_parts_exist", "some_named_parts_exist"].includes(r.state));
    if (facts && named.length && named.every((r) => r.state !== "unknown")) {
      if (exist.length === reqs.length) add("already_implemented", "probable", "every_criterion_names_existing_code", [I(x.number)], exist.map((r) => r.source));
      else if (some.length) add("partially_implemented", "probable", "some_criteria_name_existing_code", [I(x.number)], some.map((r) => r.source), { existing: some.length, criteria: reqs.length });
    }
  }
  for (const x of open) for (const r of x.parsed.relations) {
    const t = issues.get(r.number);
    if (r.kind === "regression_of") add("reopened_regression", t ? "probable" : "unknown", t ? "stated_by_an_author" : "referenced_item_not_in_snapshot", [I(x.number), I(r.number)], [at_(x, r)]);
    if (r.kind === "superseded_by") add("stale_plan", t ? "probable" : "unknown", t ? "author_says_it_is_superseded" : "referenced_item_not_in_snapshot", [I(x.number), I(r.number)], [at_(x, r)]);
    if (r.kind === "supersedes" && t?.state === "open") add("stale_plan", "probable", "author_says_it_is_superseded", [I(t.number), I(x.number)], [at_(x, r)]);
  }

  // Plans against the current revision
  const known = new Map([...references, ...(facts ? [facts] : [])].map((f) => [f.repo.toLowerCase(), f]));
  for (const x of open) for (const c of x.parsed.cited) {
    const facts = known.get(c.repo.toLowerCase());
    if (!facts || c.commit === facts.commit) continue;
    // Whether such a file exists is not for this report to say.
    if (excluded(c.path)) { add("stale_plan", "unknown", "cited_path_is_not_read_by_planning", [I(x.number)], [at_(x, c)]); continue; }
    if (c.path.endsWith("/") || facts.under(`${c.path}/`).length) { add("stale_plan", "unknown", "cited_path_is_a_directory", [I(x.number), F(c.path)], [at_(x, c)]); continue; }
    const then = facts.blobAt(c.commit, c.path), now = Object.hasOwn(facts.data.files, c.path) ? facts.data.files[c.path].blob : facts.exists(c.path) ? "not_read" : null;
    if (!then.known) add("stale_plan", "unknown", "cited_commit_not_available", [I(x.number), F(c.path)], [at_(x, c)]);
    else if (then.blob === null) add("stale_plan", "verified", "cited_path_never_existed_there", [I(x.number), F(c.path)], [at_(x, c)]);
    else if (now === "not_read") add("stale_plan", "unknown", "cited_path_is_not_read_by_planning", [I(x.number)], [at_(x, c)]);
    else if (then.blob !== now) { const to = now === null ? facts.renamed(c.path, c.commit) : null; add("stale_plan", "verified", now === null ? (to ? "cited_file_was_renamed" : "cited_file_was_removed") : "cited_file_changed", [I(x.number), F(c.path)], [at_(x, c), now || to ? facts.cite(to ?? c.path) : null], { cited_commit: c.commit, ...(to ? { renamed_to: to } : {}) }); }
  }
  for (const p of openPulls) {
    if (p.head === "deleted") add("stale_plan", "verified", "head_branch_was_deleted", [P(p.number)], [pat(p)]);
    if (p.updated_at && utcMillis(at) - utcMillis(p.updated_at) > limits.stale_pull_days * DAY) add("stale_plan", "probable", "pull_request_without_activity", [P(p.number)], [pat(p)], { days: Math.floor((utcMillis(at) - utcMillis(p.updated_at)) / DAY) });
  }
  if (facts) findings.push(...documentFindings(facts));

  for (const f of findings) f.id = `finding.${digest({ kind: f.kind, reason: f.reason, subjects: f.subjects, detail: [f.detail.number, f.detail.name, f.detail.cited_commit].map((v) => v ?? null) }).slice(0, 16)}`;
  const unique = [...new Map(findings.map((f) => [f.id, f])).values()].sort((a, b) => compare(a.kind, b.kind) || (a.subjects[0].number ?? 0) - (b.subjects[0].number ?? 0) || compare(a.id, b.id));
  const counts = {};
  for (const f of unique) { counts[f.kind] ??= { verified: 0, probable: 0, unknown: 0 }; counts[f.kind][f.status]++; }
  const report = { schema: REPORT, repo: snapshot.repo, revision: facts?.commit ?? null, inputs: { read_at: at, backlog: contentDigest(snapshot), repository: facts?.digest ?? null, references: references.map((f) => f.digest).sort(compare), ownership: ownership ? digest(ownership) : null, limits }, findings: unique, counts, requirements: needs, gaps: [...new Set([...snapshot.gaps, ...(facts ? facts.data.gaps : ["repository_not_supplied"])])].sort(compare) };
  return { report, digest: digest(report) };
}

/** Contradictions, broken references and superseded decisions inside one revision. */
export function documentFindings(facts) {
  const out = [], { files, documents, constants, symbols } = facts.data;
  const D = (path) => ({ type: "file", path });
  const add = (kind, status, reason, subjects, evidence, detail = {}) => out.push({ kind, status, reason, subjects, evidence: evidence.filter(Boolean), detail, route: "human_review" });
  const old = new Map(documents.filter((d) => files[d.path].role === "decision" && (d.superseded_by || d.status === "superseded")).map((d) => [d.path, d]));
  for (const d of old.values()) {
    if (d.superseded_by && !["superseded", "deprecated", null].includes(d.status)) add("superseded_decision", "verified", "status_does_not_say_superseded", [D(d.path)], [facts.cite(d.path, d.superseded_span)], { status: d.status });
    for (const u of documents) if (u.path !== d.path && u.path !== d.superseded_by) for (const r of u.paths.filter((x) => x.path === d.path).slice(0, 1)) add("superseded_decision", "verified", "document_cites_a_superseded_decision", [D(u.path), D(d.path)], [facts.cite(u.path, r.span), d.superseded_span && facts.cite(d.path, d.superseded_span)]);
  }
  const root = new Set(Object.keys(files).map((p) => p.split("/")[0]));
  for (const d of documents) {
    if (/(?:^|\/)(?:_?changelogs?|archives?|history)\/|changelog/i.test(d.path)) continue;   // these describe the past on purpose
    const seen = new Set();
    for (const r of d.paths) {
      if (seen.has(r.path) || excluded(r.path) || facts.exists(r.path.replace(/\/$/, "")) || facts.under(r.path.replace(/\/$/, "")).length || !(r.link || root.has(r.path.split("/")[0]) && r.path.includes("/"))) continue;
      seen.add(r.path);
      const to = facts.renamed(r.path);
      // A name in code marks that history never had can belong to another repository or to a plan. A relative link cannot.
      const was = to || facts.left(r.path);
      add("stale_document", was ? "verified" : r.link ? "probable" : "unknown", to ? "cited_file_was_renamed" : was ? "cited_file_was_removed" : r.link ? "linked_file_does_not_exist" : "named_path_is_not_in_this_repository", [D(d.path), D(r.path)], [facts.cite(d.path, r.span)], to ? { renamed_to: to } : {});
    }
  }
  const defined = Map.groupBy(constants, (c) => c.name), said = Map.groupBy(documents.flatMap((d) => (files[d.path].role === "decision" ? [] : d.values.map((v) => ({ path: d.path, ...v })))), (v) => v.name);
  for (const [name, list] of [...said].sort((a, b) => compare(a[0], b[0]))) {
    const code = defined.get(name) ?? [];
    if (code.length === 1) { for (const v of list) if (comparable(code[0].value) && v.value !== code[0].value) add("contradictory_documentation", "verified", "document_and_code_state_different_values", [D(v.path), D(code[0].path)], [facts.cite(v.path, v.span), facts.cite(code[0].path, code[0].span)], { name }); continue; }
    // Without one definition nobody can say which side is right, or whether both mean the same thing.
    // Field names recur in unrelated tables, so only constants with a number are compared.
    if (!/^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$/.test(name)) continue;
    const numeric = list.filter((v) => /^-?\d+(?:\.\d+)?$/.test(v.value)), first = numeric[0], other = numeric.find((v) => v.value !== first.value && v.path !== first.path);
    if (other) add("contradictory_documentation", "unknown", code.length ? "name_has_several_definitions" : "documents_state_different_values", [D(first.path), D(other.path)], [facts.cite(first.path, first.span), facts.cite(other.path, other.span)], { name });
  }
  // One finding for each document: a name can belong to another tool, so this is only a place to look.
  if (symbols) for (const d of documents.filter((x) => x.paths.some((p) => files[p.path]?.role === "source"))) {
    const lost = [...new Map(d.names.map((n) => [n.name, n])).values()].filter((n) => /[a-z][A-Z]/.test(n.name) && n.name.length > 8 && !facts.symbol(n.name).length && !defined.has(n.name));
    if (lost.length) add("stale_document", "unknown", "named_symbols_not_found_in_index", [D(d.path)], lost.slice(0, 3).map((n) => facts.cite(d.path, n.span)), { count: lost.length, names: lost.slice(0, 20).map((n) => n.name) });
  }
  return out;
}
