// Normalizes issue and pull request history into records with sources. Input is recorded REST data: nothing here uses the network.
import { assertContract, utcMillis } from "../contracts/index.mjs";
import { line } from "../connectors/github/sanitize.mjs";
import { canonical, compare, digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { clean, parseIssue, statedLinks } from "./text.mjs";

export const SNAPSHOT = "dsi.backlog-snapshot.v1";
const MAX_TEXT = 40000;
const SHA = /^[0-9a-f]{40}$/;
const sha = (v) => (SHA.test(v ?? "") ? v : null);
const time = (v) => (typeof v === "string" && !Number.isNaN(utcMillis(v)) ? v : null);
const oddPath = (p) => typeof p !== "string" || !p || p.length > 1024 || /[\u0000-\u001f\u007f\\]|^\/|(?:^|\/)\.{1,2}(?:\/|$)/.test(p);

function rows(part, what) {
  if (!Array.isArray(part?.items) || typeof part.complete !== "boolean") fail("usage", "bad_input", what);
  return part;
}

/** One item twice with the same content is harmless. With different content, the list changed while it was read. */
function byNumber(items, gaps, gap) {
  const map = new Map();
  for (const x of items) {
    if (!Number.isSafeInteger(x?.number) || x.number < 1) fail("usage", "bad_item_number");
    const old = map.get(x.number);
    if (old && canonical(old) !== canonical(x)) gaps.add(gap);
    if (!old || compare(String(x.updated_at ?? ""), String(old.updated_at ?? "")) > 0 || (x.updated_at === old.updated_at && compare(canonical(x), canonical(old)) > 0)) map.set(x.number, x);
  }
  return [...map.values()].sort((a, b) => a.number - b.number);
}

/** `cut` and `cleaned` come from an earlier reader, which has already changed the text. Reading the rest again cannot show that. */
function issueRecord(repo, x) {
  const title = clean(x.title, 300), body = clean(x.body, MAX_TEXT), cut = x.cut === true, cleaned = x.cleaned === true;
  return {
    number: x.number, title: title.text.replace(/\s+/g, " "), body: body.text, body_sha256: sha256(body.text), source_sha256: sha256(String(x.body ?? "")), altered: cleaned || String(x.body ?? "") !== body.text, truncated: cut || body.truncated || title.truncated, redactions: [...new Set([...(x.redactions ?? []).map((r) => line(r, 60)), ...title.redactions, ...body.redactions])].sort(compare),
    state: x.state === "open" ? "open" : x.state === "closed" ? "closed" : fail("usage", "bad_issue_state"), state_reason: ["completed", "not_planned", "reopened", "duplicate"].includes(x.state_reason) ? x.state_reason : null,
    assigned: Array.isArray(x.assignees) ? x.assignees.length > 0 : null, labels: [...new Set((x.labels ?? []).map((l) => line(typeof l === "string" ? l : l?.name, 100)))].filter(Boolean).sort(compare),
    milestone: x.milestone?.title ? line(x.milestone.title, 200) : null, created_at: time(x.created_at), updated_at: time(x.updated_at), closed_at: time(x.closed_at),
    parsed: parseIssue(repo, title.text, body.text),
  };
}

function pullRecord(repo, x) {
  const title = clean(x.title, 300), body = clean(x.body, MAX_TEXT);
  const files = x.files === undefined ? null : rows(x.files, "files");
  const paths = new Map();
  let odd = false;
  for (const f of files?.items ?? []) {
    if (oddPath(f?.filename) || (f.previous_filename !== undefined && oddPath(f.previous_filename))) { odd = true; continue; }
    paths.set(f.filename, { path: f.filename, previous: f.previous_filename ?? null, status: ["added", "modified", "removed", "renamed", "copied", "changed"].includes(f.status) ? f.status : null });
  }
  const stated = Number.isSafeInteger(x.changed_files) ? x.changed_files : null;
  return {
    number: x.number, title: title.text.replace(/\s+/g, " "), body: body.text, body_sha256: sha256(body.text), truncated: x.cut === true || body.truncated,
    state: x.merged_at ? "merged" : x.state === "open" ? "open" : "closed", draft: x.draft === true, created_at: time(x.created_at), updated_at: time(x.updated_at), closed_at: time(x.closed_at), merged_at: time(x.merged_at),
    head_sha: sha(x.head?.sha), base_sha: sha(x.base?.sha), base_ref: x.base?.ref ? line(x.base.ref) : null, head_ref: x.head?.ref ? line(x.head.ref) : null, merge_commit_sha: x.merged_at ? sha(x.merge_commit_sha) : null,
    // The API gives no repository for a head whose fork or branch was deleted.
    head: x.head?.repo === undefined ? "unknown" : x.head.repo === null ? "deleted" : String(x.head.repo.full_name).toLowerCase() === repo.toLowerCase() ? "same_repository" : "fork",
    links: x.links ? { closes: [...x.links.closes], refs: [...x.links.refs] } : statedLinks(repo, title.text, body.text), paths: [...paths.values()].sort((a, b) => compare(a.path, b.path)),
    paths_complete: files !== null && files.complete && !odd && (stated === null || stated === files.items.length),
  };
}

/**
 * @param input { repo, observed_at, issues: { items, complete }, pulls: { items, complete }, checks?: [{ sha, name, conclusion, observed_at }] }
 *   Items have the field names of the GitHub REST API. A pull request may carry `files: { items, complete }`.
 *   `complete: false` means pages are missing: then an absent item is unknown, not absent.
 */
export function normalize(input) {
  const { repo, observed_at } = input ?? {};
  if (!/^[A-Za-z0-9-]{1,39}\/[\w.-]{1,100}$/.test(repo ?? "")) fail("usage", "bad_repo");
  if (Number.isNaN(utcMillis(observed_at ?? ""))) fail("usage", "bad_time");
  const gaps = new Set();
  const issues = byNumber(rows(input.issues, "issues").items.filter((x) => !x?.pull_request), gaps, "issues_changed_between_pages").map((x) => issueRecord(repo, x));
  const pulls = byNumber(rows(input.pulls, "pulls").items, gaps, "pulls_changed_between_pages").map((x) => pullRecord(repo, x));
  if (!input.issues.complete) gaps.add("issues_incomplete");
  if (!input.pulls.complete) gaps.add("pulls_incomplete");
  if (pulls.some((p) => p.state === "open" && !p.paths_complete)) gaps.add("pull_files_incomplete");
  if (issues.some((x) => x.truncated)) gaps.add("issue_text_truncated");
  if (pulls.some((x) => x.truncated)) gaps.add("pull_text_truncated");
  const checks = (input.checks ?? []).map((c) => ({ sha: sha(c.sha) ?? fail("usage", "bad_check"), name: line(c.name), conclusion: c.conclusion === "success" ? "passed" : ["failure", "timed_out", "startup_failure"].includes(c.conclusion) ? "failed" : "not_proven", observed_at: time(c.observed_at) }))
    .sort((a, b) => compare(canonical(a), canonical(b)));
  const snapshot = { schema: SNAPSHOT, repo, observed_at, complete: { issues: input.issues.complete && !gaps.has("issues_changed_between_pages"), pulls: input.pulls.complete && !gaps.has("pulls_changed_between_pages") }, issues, pulls, checks, gaps: [...gaps].sort(compare) };
  return { snapshot, digest: digest(snapshot) };
}

/**
 * Turns snapshots of the GitHub connector (#15) into input for normalize(). Each covers one issue and the open pull requests,
 * so both lists stay incomplete, and closed items are unknown.
 */
export function fromConnector(snapshots) {
  const [first] = snapshots;
  if (!first || snapshots.some((s) => s?.schema !== "dsi.github-snapshot.v1" || s.repo !== first.repo)) fail("usage", "bad_input", "github snapshots");
  const newest = snapshots.map((s) => s.observed_at).sort(compare).at(-1), latest = [...snapshots].sort((a, b) => compare(a.observed_at, b.observed_at)).at(-1);
  return {
    repo: first.repo, observed_at: newest, issues: { complete: false, items: snapshots.map((s) => s.issue).filter(Boolean).map((x) => ({ ...x, cut: x.truncated !== false, cleaned: x.exact !== true })) },
    pulls: { complete: false, items: latest.pulls.map((p) => ({ number: p.number, title: p.title, state: "open", draft: p.draft, links: p.links, cut: p.text_complete !== true, head: { sha: p.head_sha }, base: { sha: p.base_sha, ref: p.base_ref }, files: { complete: p.paths_complete, items: p.paths.map((f) => ({ filename: f })) } })) },
  };
}

/** What a decision depends on. The time of reading is left out, so an unchanged backlog gives an equal digest. */
export const contentDigest = ({ observed_at: _, ...rest }) => digest(rest);

/** Cites a span of an issue or pull request. The Citation contract has no form for GitHub text, so this is only a locator. */
export function locate(snapshot, type, record, span = null, field = "body") {
  const text = field === "title" ? record.title : record.body;
  const { start, end } = span ?? { start: 0, end: 0 };
  return { kind: "github", repo: snapshot.repo, type, number: record.number, updated_at: record.updated_at, field, field_sha256: sha256(text), start, end, span_sha256: sha256(text.slice(start, end)) };
}

/** null when the source still says the same, otherwise a reason. `cite(citation)` checks Git citations. */
export function sourceProblem(ref, { snapshot, cite = null }) {
  if (ref?.schema === "dsi.citation.v1") {
    try { assertContract("citation", ref); } catch { return "bad_citation"; }
    return cite ? cite(ref) : "repository_not_available";
  }
  if (ref?.kind !== "github") return "unknown_source_kind";
  if (ref.repo !== snapshot.repo) return "other_repository";
  const record = (ref.type === "issue" ? snapshot.issues : ref.type === "pull" ? snapshot.pulls : []).find((x) => x.number === ref.number);
  if (!record) return "item_not_in_snapshot";
  const text = ref.field === "title" ? record.title : ref.field === "body" ? record.body : null;
  if (text === null || sha256(text) !== ref.field_sha256) return "text_changed";
  return sha256(text.slice(ref.start, ref.end)) === ref.span_sha256 ? null : "span_mismatch";
}
