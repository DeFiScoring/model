// From an issue snapshot to a dossier: which revision, which code, who owns it, who else works on it, what to do, and whether
// the failure really happens. The dossier is "ready" or "stopped" with every reason. It starts nothing.
import { sanitize } from "../../connectors/github/sanitize.mjs";
import { secretKind } from "../../intake/kit.mjs";
import { compare, digest } from "../../lib/canonical.mjs";
import { DsiError, fail } from "../../lib/errors.mjs";
import { resolveCommit } from "../../git/objects.mjs";
import { buildIndex } from "../../index/index.mjs";
import { analyze, gate } from "../../operations/ci.mjs";
import { REVISABLE } from "../../operations/states.mjs";
import { priorExperience } from "../../planning/experience.mjs";
import { normalize } from "../../planning/records.mjs";
import { reconcile } from "../../planning/reconcile.mjs";
import { relatedIssues } from "../../planning/related.mjs";
import { readRepository } from "../../planning/repository.mjs";
import { buildSpec, reach, specProblems } from "../../planning/spec.mjs";
import { checkOwnership, ownerOf } from "../../repo/check.mjs";
import { hunks } from "../patch.mjs";
import { edgesWith, localize } from "../localize.mjs";
import { diagnose } from "../repair.mjs";
import { readTree } from "../replica.mjs";
import { conflicts } from "./dependencies.mjs";
import { referenceProblems } from "./documents.mjs";
import { family, requestProblems, scopeProblems } from "./families.mjs";
import { evidenceProblem } from "./sources.mjs";

export const DOSSIER = "dsi.engineering-dossier.v1";
const within = (scopes, p) => scopes.some((s) => (s.endsWith("/") ? p.startsWith(s) || `${p}/` === s : p === s));

/** Open work that this request would repeat or collide with. A likeness is a reason to ask a person, never a verdict. */
function conflictsOf({ request, issue, snapshot, report, ownership }) {
  const out = [], add = (reason, detail) => out.push({ reason, ...detail });
  for (const path of request.write) { const owner = ownerOf(ownership, path); if (owner !== request.issue) add("path_owned_by_another_issue", { path, owner }); }
  for (const p of snapshot.pulls.filter((x) => x.state === "open")) {
    if ([...p.links.closes, ...p.links.refs].includes(request.issue)) add("open_pull_request_for_this_issue", { pull: p.number });
    else if (p.paths.some((x) => within(request.write, x.path))) add("open_pull_request_changes_these_files", { pull: p.number });
    else if (!p.paths_complete) add("files_of_an_open_pull_request_unknown", { pull: p.number });
  }
  for (const f of report.findings.filter((x) => x.kind === "duplicate_issue")) {
    const others = f.subjects.filter((s) => s.type === "issue").map((s) => s.number);
    if (others.includes(issue.number)) for (const number of others.filter((n) => n !== issue.number && !(request.read_issues ?? []).includes(n))) add("possible_duplicate", { issue: number, status: f.status });
  }
  return out;
}

const secret = (text) => secretKind(text) !== null || sanitize(text, 4000).redactions.some((r) => !["ansi", "hidden_characters", "control_characters", "html_comment", "email", "home_path"].includes(r));

/** Does it really fail here? Tests run in the replica. Documents are only read. */
function reproduce({ clone, name, request, tree, built, ci }) {
  const f = family(request.family);
  if (!f.cases.length) {
    const broken = request.targets.map((t) => t.split("#")[0]).flatMap((path) => referenceProblems(tree.files, path).map((x) => ({ path, ...x })));
    return { stop: broken.length ? null : "not_reproduced", kind: "document", references: broken };
  }
  const { path: testFile, content } = request.test, d = diagnose({ repo: clone, name, base: tree.commit, good: request.good ?? null, testFile, regression: content, ci });
  const out = { kind: "test", test_file: testFile, classification: d.classification.kind, reason: d.classification.reason, evidence: d.classification.evidence };
  if (d.classification.kind !== "code") return { ...out, stop: { none: "not_reproduced", evidence: d.classification.reason }[d.classification.kind] ?? `failure_is_${d.classification.kind}` };
  const known = d.classification.signatures, ran = d.runs[0].tests, titles = f.cases.map((c) => request.cases[c]);
  const missing = f.cases.filter((c) => !ran.some((t) => t.name === request.cases[c]));
  if (missing.length) return { ...out, stop: "case_not_in_the_test", missing };
  const target = known.find((s) => titles.includes(s.test));
  if (!target) return { ...out, stop: "no_required_case_fails" };
  const good = request.good ? readTree(clone, request.good) : null, changed = new Map();
  if (good) for (const [p, text] of tree.files) if (good.files.has(p) && good.files.get(p) !== text) changed.set(p, hunks(text, good.files.get(p)));
  const suspects = localize({ repo: clone, index: built.index, edges: edgesWith(built, testFile, d.files.get(testFile), target.test), tree, failure: target, error: ran.find((t) => t.name === target.test).error, changed, limit: 10 });
  // The message comes from a program and can hold a secret. The digest still names the exact failure.
  if ([...titles, ...known.map((s) => s.test)].some(secret)) return { ...out, stop: "secret_in_a_test_name" };
  const clean = (s) => (secret(s.message ?? "") ? { ...s, message: sanitize(s.message, 4000).text } : s);
  return { ...out, stop: null, target: clean(target), known: known.map(clean), suspects, failing_cases: f.cases.filter((c) => known.some((s) => s.test === request.cases[c])) };
}

/**
 * @param backlog raw issue and pull request records, as in planning/records.mjs. head: the current head of the base branch.
 * @param memory the engineering memory of #27 from openMemory(), or null. Its entries are listed for a person. They change no decision here.
 * @param evidence the result of collectEvidence() for this commit and the time of the snapshot, or null. It names passages and decides nothing.
 * @param index an earlier result of buildIndex() or updateIndex() for the same commit, or null
 * @returns { dossier, digest }. The same input gives the same bytes.
 */
export function prepareWork({ request, backlog, clone, name, head, ownership, index = null, memory = null, evidence = null }) {
  const wrong = requestProblems(request);
  if (wrong.length) fail("usage", "request_not_valid", wrong.slice(0, 8).join(", "));
  const f = family(request.family), { snapshot, digest: snapshot_digest } = normalize(backlog), reasons = [], stop = (reason, detail = {}) => reasons.push({ reason, ...detail });
  if (snapshot.repo !== name) fail("refused", "wrong_repository");
  checkOwnership(ownership);
  const commit = resolveCommit(clone, request.base), issue = snapshot.issues.find((x) => x.number === request.issue);
  if (!issue) stop("issue_not_in_snapshot"); else if (issue.state !== "open") stop("issue_not_open");
  if (commit !== head) stop("base_moved", { head });
  for (const p of scopeProblems(request)) { const [reason, path] = p.split(":"); stop(reason, { path }); }

  const tree = readTree(clone, commit), built = index ?? buildIndex({ repo: clone, name, rev: commit });
  if (built.index.commit !== commit || built.index.repo !== name) fail("drift", "index_revision_mismatch");
  const unfit = evidence && evidenceProblem(evidence, { commit, as_of: snapshot.observed_at }); if (unfit) fail("drift", unfit);
  const facts = readRepository({ clone, name, rev: commit, index: built.index }), files = [...new Set(request.targets.map((t) => t.split("#")[0]))].sort(compare);
  const near = reach(facts, files.filter((p) => facts.under(p).length));
  for (const t of request.targets) { const [path, symbol] = t.split("#"); if (symbol && !built.index.symbols.some((s) => s.path === path && s.name === symbol)) stop("target_symbol_not_found", { target: t }); }

  let spec = null, related = null;
  if (issue) {
    const { report } = reconcile(snapshot, facts, { ownership });
    for (const { reason, ...detail } of conflictsOf({ request, issue, snapshot, report, ownership })) stop(reason, detail);
    related = relatedIssues(snapshot, issue.number, { facts, limit: 5 });
    try {
      spec = buildSpec({ issue: issue.number, kind: f.plan, targets: request.targets }, { snapshot, facts });
      const bad = specProblems(spec.spec, { snapshot, facts }); if (bad.length) fail("internal", "specification_not_valid", bad.slice(0, 3).join(", "));
    } catch (e) { if (!(e instanceof DsiError) || e.kind === "internal") throw e; stop(`specification_${e.code}`); }
  }
  if (request.family === "dependency_upgrade") for (const c of conflicts(tree.files, request.inputs)) stop(c.fits === null ? "dependency_range_not_understood" : "dependency_conflict", { by: c.by, range: c.range });
  const experience = priorExperience(memory, { repo: name, paths: files, as_of: snapshot.observed_at });
  let ci = null;
  if (request.family === "ci_failure") {
    const { verdict, required, logs } = request.inputs.ci, g = gate(verdict, { head: commit, required: Array.isArray(required) ? required : [] });
    const a = analyze({ ci: verdict, gate: g, logs: Array.isArray(logs) ? logs : [], tree: [...tree.files.keys()] });
    ci = { kind: a.kind, analysis_digest: digest(a), gate: g.reasons };
    if (g.accepted) stop("ci_did_not_fail"); else if (!REVISABLE.includes(a.kind)) stop(`ci_${a.kind}`);
  }
  // Running code comes last, and only for a request that nothing else speaks against.
  const reproduction = reasons.length ? null : reproduce({ clone, name, request, tree, built, ci: null });
  if (reproduction?.stop) stop(reproduction.stop, reproduction.missing ? { cases: reproduction.missing } : {});

  const dossier = {
    schema: DOSSIER, status: reasons.length ? "stopped" : "ready", reasons, repo: name, base_sha: commit, request, snapshot_digest, observed_at: snapshot.observed_at,
    issue: issue ? { number: issue.number, title: issue.title, depends_on: issue.parsed.depends_on.map((d) => d.number) } : null,
    code: { index_digest: built.digest, files: files.map((p) => ({ path: p, exists: facts.under(p).length > 0 })), depends_on_it: near?.sources.slice(0, 20) ?? [], tests: near?.tests.slice(0, 20) ?? [], uses: [...new Set(built.index.edges.filter((e) => files.includes(e.from.path) && e.to.path && e.to.path !== e.from.path).map((e) => e.to.path))].sort(compare) },
    related: related && { candidates: related.candidates, gaps: related.gaps }, specification: spec && { digest: spec.digest, spec: spec.spec }, ci, reproduction, experience, evidence: evidence ?? { known: false, reason: "sources_not_supplied", passages: [] },
    person: [...f.person, ...(related?.candidates.some((c) => c.reason === "names_the_same_code") ? ["Read the related issues. Nobody has decided whether they are the same problem."] : []), ...(experience.entries.length ? [`Read the reviewed notes about these files from earlier work: ${experience.entries.length}.`] : []),
      ...(evidence?.passages.some((p) => p.disputed) ? ["Read the cited sources. Some of them disagree."] : []), ...(evidence?.passages.some((p) => p.injection_suspect) ? ["A cited source contains text that looks like an instruction. Nobody followed it."] : [])],
  };
  return { dossier, digest: digest(dossier) };
}
