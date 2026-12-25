// One view of everything that planning knows, by kind. A kind without evidence is "unknown". It is never an empty list.
import { locate } from "./records.mjs";
import { requirements } from "./reconcile.mjs";

export const KINDS = Object.freeze(["requirement", "issue", "pull", "commit", "symbol", "file", "document", "decision", "api_contract", "db_schema", "dependency", "test", "ci", "debt", "defect"]);

/**
 * @returns { [kind]: { known, reason, records: [{ id, revision, at, source, ... }] } }
 * `source` is a locator or a path at the revision. A span counts characters or, from the code index, bytes.
 * A list with missing pages is not known, but it still shows what was read.
 */
export function catalog(snapshot, facts = null) {
  const out = {}, d = facts?.data, rev = facts?.commit ?? null;
  const set = (kind, records, reason = "repository_not_supplied") => { out[kind] = records ? { known: true, reason: null, records } : { known: false, reason, records: [] }; };
  const partial = (kind, complete, gap) => { if (!complete) { out[kind].known = false; out[kind].reason = gap; } };
  const text = (type, x) => locate(snapshot, type, x, { start: 0, end: x.title.length }, "title"), at = (path) => ({ kind: "git", repo: facts.repo, commit: rev, path, blob: d.files[path].blob });
  const files = (role) => d && Object.keys(d.files).filter((p) => !role || role.includes(d.files[p].role)).map((p) => ({ id: p, revision: rev, at: null, source: at(p), role: d.files[p].role }));
  const indexed = (l) => (d ? l : null), index = d ? "code_index_not_supplied" : "repository_not_supplied";
  set("requirement", requirements(snapshot, facts).map((r) => ({ id: r.id, revision: r.source.field_sha256, at: r.source.updated_at, source: r.source, state: r.state })));
  set("issue", snapshot.issues.map((x) => ({ id: `issue.${x.number}`, revision: x.body_sha256, at: x.updated_at, source: text("issue", x), state: x.state })));
  set("pull", snapshot.pulls.map((x) => ({ id: `pull.${x.number}`, revision: x.head_sha, at: x.updated_at, source: text("pull", x), state: x.state, merge_commit: x.merge_commit_sha })));
  partial("requirement", snapshot.complete.issues, "issues_incomplete"); partial("issue", snapshot.complete.issues, "issues_incomplete"); partial("pull", snapshot.complete.pulls, "pulls_incomplete");
  set("ci", snapshot.checks.length ? snapshot.checks.map((c) => ({ id: `${c.sha}:${c.name}`, revision: c.sha, at: c.observed_at, source: null, state: c.conclusion })) : null, "no_checks_supplied");
  set("commit", d && d.commits.map((c) => ({ id: c.sha, revision: c.sha, at: c.at, source: { kind: "commit", repo: facts.repo, commit: c.sha }, title: c.subject })));
  set("file", files()); set("test", files(["test"])); set("document", files(["doc"])); set("decision", files(["decision"]));
  set("dependency", d && d.dependencies.map((x) => ({ id: `${x.path}#${x.name}`, revision: rev, at: null, source: x.span ? { ...at(x.path), span: { ...x.span, unit: "character" } } : at(x.path), range: x.range, dev: x.dev })));
  set("debt", d && d.debt.map((x) => ({ id: `${x.path}:${x.span.start}`, revision: rev, at: null, source: { ...at(x.path), span: { ...x.span, unit: "character" } }, state: x.kind })));
  set("defect", d && d.defects.map((x) => ({ id: x.sha, revision: x.sha, at: x.at, source: { kind: "commit", repo: facts.repo, commit: x.sha }, classes: x.classes })));
  set("symbol", indexed(d?.symbols)?.map((s) => ({ id: `${s.path}#${s.name}`, revision: rev, at: null, source: { ...at(s.path), span: { start: s.span.start, end: s.span.end, unit: "byte" } } })) ?? null, index);
  set("api_contract", indexed(d?.routes)?.map((r) => ({ id: `${r.route.method ?? "ANY"} ${r.route.path}`, revision: rev, at: null, source: { ...at(r.source), span: { start: r.span.start, end: r.span.end, unit: "byte" } }, handler: r.handler.path })) ?? null, index);
  set("db_schema", indexed(d?.tables)?.map((t) => ({ id: `${t.schema}.${t.name}`, revision: rev, at: null, source: at(t.migrations.at(-1)), migrations: t.migrations })) ?? null, index);
  return Object.fromEntries(KINDS.map((k) => [k, out[k]]));
}
