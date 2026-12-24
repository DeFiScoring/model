// One valid synthetic instance of each shared contract. Clone before changing.
const sha = (c) => c.repeat(64);
const commit = "a".repeat(40);
const writer = { id: "actor.writer", role: "typescript-cloudflare-engineer", kind: "model" };
const tool = { id: "actor.runner", role: "test-simulation-engineer", kind: "tool" };
const citation = { schema: "dsi.citation.v1", kind: "git", repo: "example/synthetic", commit, path: "src/a.mjs", blob: "b".repeat(40), start_line: 1, end_line: 2, start_byte: 0, end_byte: 20, span_sha256: sha("c") };
const budget = { max_steps: 10, max_wall_ms: 60000, max_tokens: 0, max_files: 2, max_changed_lines: 40 };

export const samples = Object.freeze({
  citation,
  evidence: { schema: "dsi.evidence.v1", id: "evidence.one", kind: "source-code", trust: "deterministic", admission: "admitted", classification: "public", summary: "Synthetic.", content_digest: sha("d"), citations: [citation], produced_by: tool, produced_at: "2026-01-01T00:00:00Z", parents: [] },
  task: { schema: "dsi.task.v1", id: "task.one", parent: null, title: "Synthetic", goal: "Repair a synthetic defect.", profile: "typescript-cloudflare-engineer", mode: "write", state: "scoped", target: { repo: "example/synthetic", base_sha: commit }, scope: { read: ["src/"], write: ["src/a.mjs"], exclude: [] }, depends_on: [], evidence_ids: [], missing_evidence: [], budget, lease: null, checkpoint: null, terminal_reason: null, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" },
  permission: { schema: "dsi.permission.v1", id: "permission.one", actor: writer, task_id: "task.one", purpose: "repair_defect", operation: "read_git_object", tool: { name: "tool.git", version: "2.50", digest: sha("e") }, inputs: [], paths: ["src/"], host: null, max_bytes: 1024, budget, approval_digest: null, requested_at: "2026-01-01T00:00:00Z", expires_at: "2026-01-01T01:00:00Z" },
  decision: { schema: "dsi.decision.v1", id: "decision.one", kind: "human-approval", subject: { kind: "patch", digest: sha("f") }, outcome: "allow", reason: "reviewed", decided_by: { id: "actor.owner", role: "human-owner", kind: "human" }, policy_digest: null, evidence_ids: [], decided_at: "2026-01-01T00:00:00Z", expires_at: "2026-01-08T00:00:00Z" },
  receipt: { schema: "dsi.receipt.v1", id: "receipt.one", task_id: "task.one", subject: { kind: "patch", digest: sha("1") }, repo: "example/synthetic", base_sha: commit, author: writer, verifier: tool, independent: true, checks: [{ id: "check.unit", argv: ["node", "--test"], required: true, outcome: "passed", exit_code: 0, output_digest: sha("2") }], counts: { passed: 1, failed: 0, skipped: 0, not_run: 0 }, result: "passed", input_digests: [sha("3")], output_digests: [], environment: { platform: "linux", runtime: "node 22", isolation: "process", network: "denied" }, limitations: [], started_at: "2026-01-01T00:00:00Z", finished_at: "2026-01-01T00:01:00Z" },
});
