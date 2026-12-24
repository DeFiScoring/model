// Synthetic input for planning tests.
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { normalize } from "../../src/planning/records.mjs";
import { buildRepository } from "../../src/planning/synthetic.mjs";

export const REPO = "example/ledger", AT = "2026-06-01T00:00:00.000Z";
const T = "2026-05-30T00:00:00.000Z";
export const issue = (number, extra = {}) => ({ number, title: `Issue ${number}`, body: `## Problem\n\nText ${number}.\n\nDepends on none.\nOwned paths · \`src/area${number}/\`\n\n## Acceptance criteria\n\n- [ ] Result ${number} is tested.`, state: "open", state_reason: null, assignees: [], labels: [], milestone: null, created_at: T, updated_at: T, closed_at: null, ...extra });
export const pull = (number, extra = {}) => ({ number, title: `Change ${number}`, body: "", state: "open", draft: false, merged_at: null, merge_commit_sha: null, created_at: T, updated_at: T, closed_at: null, head: { ref: `topic/${number}`, sha: "a".repeat(40), repo: { full_name: REPO } }, base: { ref: "main", sha: "b".repeat(40) }, files: { items: [], complete: true }, ...extra });
export const backlog = (issues, pulls = [], extra = {}) => normalize({ repo: REPO, observed_at: AT, issues: { items: issues, complete: true }, pulls: { items: pulls, complete: true }, ...extra }).snapshot;
export const kinds = (report, kind) => report.findings.filter((f) => f.kind === kind);

/** A bare repository in a temporary directory, removed after the test. */
export function repository(t, files, commits = []) {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-plan-test-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return { dir, ...buildRepository(dir, { files, commits }) };
}
/** Adds one commit from fast-import commands such as "R old new" or "D path". */
export function commit(dir, message, lines) {
  const env = { PATH: process.env.PATH, HOME: dir, GIT_CONFIG_GLOBAL: "/dev/null", GIT_CONFIG_NOSYSTEM: "1" };
  const git = (args, input) => execFileSync("git", ["-C", dir, ...args], { env, input }).toString().trim();
  const parent = git(["rev-parse", "refs/heads/main"]);
  git(["fast-import", "--quiet"], `commit refs/heads/main\ncommitter S <s@example.invalid> 1770000000 +0000\ndata ${Buffer.byteLength(message)}\n${message}\nfrom ${parent}\n${lines.join("\n")}\n`);
  return git(["rev-parse", "refs/heads/main"]);
}
export const put = (file, text) => `M 100644 inline ${file}\ndata ${Buffer.byteLength(text)}\n${text}`;

/** A small code index with the published shape of dsi.code-index.v1. */
export function indexFor(facts, { symbols = [], edges = [] } = {}) {
  return { schema: "dsi.code-index.v1", repo: facts.repo, commit: facts.commit, files: Object.fromEntries(Object.entries(facts.data.files).map(([p, f]) => [p, { blob: f.blob, bytes: f.bytes, role: f.role }])), symbols, edges: edges.map((e) => ({ confidence: 1, basis: "import", span: { start: 0, end: 1 }, source: e.from.path, ...e })), unresolved: [] };
}
