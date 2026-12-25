// Shared synthetic actors, tasks and reviews for orchestration tests.
import { digest } from "../../src/lib/canonical.mjs";
import { samples } from "../support/samples.mjs";

export const T0 = Date.parse("2026-01-01T00:00:00Z");
export const at = (s = 0) => new Date(T0 + s * 1000).toISOString();
export const lead = { id: "actor.lead", role: "lead-orchestrator", kind: "tool" };
export const writer = { id: "actor.writer", role: "typescript-cloudflare-engineer", kind: "model" };
export const writer2 = { ...writer, id: "actor.writer2" };
export const verifier = { id: "actor.verifier", role: "test-simulation-engineer", kind: "tool" };
export const security = { id: "actor.security", role: "security-reviewer", kind: "tool" };
export const analyst = (n) => ({ id: `actor.analyst${n}`, role: "repository-analyst", kind: "model" });

export const task = (id, over = {}) => ({ ...structuredClone(samples.task), id: `task.${id}`, state: "proposed", scope: { read: ["src/"], write: [`src/${id}/`], exclude: [] }, ...over });
export const readTask = (id, over = {}) => task(id, { mode: "read-only", profile: "repository-analyst", scope: { read: ["src/"], write: [], exclude: [] }, ...over });

export const decision = (who, subject, outcome = "allow", over = {}) => ({
  schema: "dsi.decision.v1", id: `decision.${who.id.split(".")[1]}`, kind: "review", subject, outcome, reason: outcome === "allow" ? "checks_passed" : "defect_found",
  decided_by: who, policy_digest: null, evidence_ids: [], decided_at: at(), expires_at: at(86400), ...over,
});
export const receipt = (t, candidate, over = {}) => ({
  ...structuredClone(samples.receipt), task_id: t.id, subject: { kind: "patch", digest: candidate }, repo: t.target.repo, base_sha: t.target.base_sha, author: writer, verifier, ...over,
});
export const verify = (t, candidate, outcome = "allow", over = {}) => ({ decision: decision(verifier, { kind: t.mode === "write" ? "patch" : "evidence", digest: candidate }, outcome), receipt: receipt(t, candidate), ...over });
export const secure = (candidate, outcome = "allow") => ({ decision: decision(security, { kind: "patch", digest: candidate }, outcome) });
export const human = (subject, outcome = "allow", kind = "patch") => ({ ...decision({ id: "actor.owner", role: "human-owner", kind: "human" }, { kind, digest: typeof subject === "string" ? subject : digest(subject) }, outcome), kind: "human-approval" });
