/**
 * Types of the six shared contracts, and a check of their form against `contracts/schemas/`.
 *
 * Form only. The rules between fields (for example "a model cannot approve") and every question of permission belong to the
 * native side: ask the operation `contract.problems`. A value that passes here is well formed. It is not approved.
 */
import citation from "../../../contracts/schemas/citation.v1.schema.json" with { type: "json" };
import common from "../../../contracts/schemas/common.v1.schema.json" with { type: "json" };
import decision from "../../../contracts/schemas/decision.v1.schema.json" with { type: "json" };
import evidence from "../../../contracts/schemas/evidence.v1.schema.json" with { type: "json" };
import permission from "../../../contracts/schemas/permission.v1.schema.json" with { type: "json" };
import receipt from "../../../contracts/schemas/receipt.v1.schema.json" with { type: "json" };
import task from "../../../contracts/schemas/task.v1.schema.json" with { type: "json" };
import { AdapterError } from "./errors.ts";
import type { Json } from "./json.ts";
import { Schemas } from "./schema.ts";

export type Role =
  | "lead-orchestrator"
  | "principal-architect"
  | "repository-analyst"
  | "defi-researcher"
  | "protocol-specialist"
  | "contract-assurance-analyst"
  | "quant-researcher"
  | "financial-mathematician"
  | "python-ml-engineer"
  | "typescript-cloudflare-engineer"
  | "blockchain-data-engineer"
  | "test-simulation-engineer"
  | "data-integrity-analyst"
  | "security-reviewer"
  | "independent-code-reviewer"
  | "documentation-evidence-editor"
  | "capability-broker"
  | "verification-runner"
  | "pr-submitter"
  | "human-owner";
export type Classification = "public" | "internal" | "restricted";
export type Actor = { readonly id: string; readonly role: Role; readonly kind: "human" | "model" | "tool" };
export type Budget = {
  readonly max_steps: number;
  readonly max_wall_ms: number;
  readonly max_tokens: number;
  readonly max_files: number;
  readonly max_changed_lines: number;
};

export type GitCitation = {
  readonly schema: "dsi.citation.v1";
  readonly kind: "git";
  readonly repo: string;
  readonly commit: string;
  readonly path: string;
  readonly blob: string;
  readonly start_line: number;
  readonly end_line: number;
  readonly start_byte: number;
  readonly end_byte: number;
  readonly span_sha256: string;
};
export type DocumentCitation = {
  readonly schema: "dsi.citation.v1";
  readonly kind: "document";
  readonly source_id: string;
  readonly revision: string;
  readonly object_digest: string;
  readonly text_digest: string;
  readonly locator:
    | { readonly page: number }
    | { readonly tab: string; readonly range: string }
    | { readonly start_char: number; readonly end_char: number };
};
export type GithubCitation = {
  readonly schema: "dsi.citation.v1";
  readonly kind: "github";
  readonly repo: string;
  readonly object: "issue" | "pull_request" | "check_run" | "workflow_run" | "workflow_job";
  readonly number: number;
  readonly attempt: number | null;
  readonly head_sha: string | null;
  readonly captured_at: string;
  readonly snapshot_digest: string;
};
export type Citation = GitCitation | DocumentCitation | GithubCitation;

export type Evidence = {
  readonly schema: "dsi.evidence.v1";
  readonly id: string;
  readonly kind:
    | "source-code"
    | "test-result"
    | "ci-result"
    | "issue"
    | "research"
    | "dossier"
    | "computation"
    | "tool-output"
    | "model-output";
  readonly trust: "deterministic" | "reviewed" | "unreviewed" | "untrusted";
  readonly admission: "candidate" | "admitted" | "revoked";
  readonly classification: Classification;
  readonly summary: string;
  readonly content_digest: string;
  readonly citations: readonly Citation[];
  readonly produced_by: Actor;
  readonly produced_at: string;
  readonly parents: readonly string[];
};
export type Task = {
  readonly schema: "dsi.task.v1";
  readonly id: string;
  readonly parent: string | null;
  readonly title: string;
  readonly goal: string;
  readonly profile: Role;
  readonly mode: "read-only" | "write";
  readonly state: "proposed" | "scoped" | "leased" | "running" | "verified" | "rejected" | "awaiting_human" | "expired";
  readonly target: { readonly repo: string; readonly base_sha: string };
  readonly scope: { readonly read: readonly string[]; readonly write: readonly string[]; readonly exclude: readonly string[] };
  readonly depends_on: readonly string[];
  readonly evidence_ids: readonly string[];
  readonly missing_evidence: readonly string[];
  readonly budget: Budget;
  readonly lease: {
    readonly worktree: string;
    readonly holder: string;
    readonly fencing_token: number;
    readonly expires_at: string;
  } | null;
  readonly checkpoint: { readonly step: number; readonly state_digest: string; readonly at: string } | null;
  readonly terminal_reason: string | null;
  readonly created_at: string;
  readonly updated_at: string;
};
export type Permission = {
  readonly schema: "dsi.permission.v1";
  readonly id: string;
  readonly actor: Actor;
  readonly task_id: string;
  readonly purpose: string;
  readonly operation: string;
  readonly tool: { readonly name: string; readonly version: string; readonly digest: string };
  readonly inputs: readonly { readonly digest: string; readonly classification: Classification; readonly bytes: number }[];
  readonly paths: readonly string[];
  readonly host: string | null;
  readonly max_bytes: number;
  readonly budget: Budget;
  readonly approval_digest: string | null;
  readonly requested_at: string;
  readonly expires_at: string;
};
export type Decision = {
  readonly schema: "dsi.decision.v1";
  readonly id: string;
  readonly kind: "permission" | "review" | "gate" | "human-approval";
  readonly subject: {
    readonly kind: "permission" | "task" | "patch" | "evidence" | "contract" | "release" | "receipt";
    readonly digest: string;
  };
  readonly outcome: "allow" | "deny" | "abstain";
  readonly reason: string;
  readonly decided_by: Actor;
  readonly policy_digest: string | null;
  readonly evidence_ids: readonly string[];
  readonly decided_at: string;
  readonly expires_at: string;
};
export type Check = {
  readonly id: string;
  readonly argv: readonly string[] | null;
  readonly required: boolean;
  readonly outcome: "passed" | "failed" | "skipped" | "not_run";
  readonly exit_code: number | null;
  readonly output_digest: string | null;
};
export type Receipt = {
  readonly schema: "dsi.receipt.v1";
  readonly id: string;
  readonly task_id: string;
  readonly subject: { readonly kind: "patch" | "task" | "index" | "packet" | "contract" | "replay" | "build"; readonly digest: string };
  readonly repo: string;
  readonly base_sha: string;
  readonly author: Actor;
  readonly verifier: Actor;
  readonly independent: boolean;
  readonly checks: readonly Check[];
  readonly counts: { readonly passed: number; readonly failed: number; readonly skipped: number; readonly not_run: number };
  readonly result: "passed" | "failed" | "incomplete";
  readonly input_digests: readonly string[];
  readonly output_digests: readonly string[];
  readonly environment: {
    readonly platform: string;
    readonly runtime: string;
    readonly isolation: "none" | "process" | "container" | "vm";
    readonly network: "denied" | "allowed" | "unverified";
  };
  readonly limitations: readonly string[];
  readonly started_at: string;
  readonly finished_at: string;
};

export interface Contracts {
  readonly task: Task;
  readonly evidence: Evidence;
  readonly citation: Citation;
  readonly permission: Permission;
  readonly decision: Decision;
  readonly receipt: Receipt;
}
export type ContractName = keyof Contracts;
export const CONTRACTS = ["task", "evidence", "citation", "permission", "decision", "receipt"] as const satisfies readonly ContractName[];

const schemas = new Schemas()
  .add("common", common)
  .add("citation", citation)
  .add("evidence", evidence)
  .add("task", task)
  .add("permission", permission)
  .add("decision", decision)
  .add("receipt", receipt);

export const isContractName = (value: unknown): value is ContractName => (CONTRACTS as readonly unknown[]).includes(value);
/** Places and keywords of what is wrong with the form. Empty means well formed, and nothing more. */
export const formProblems = (name: ContractName, value: Json): string[] => schemas.problems(name, value);
export const isWellFormed = <N extends ContractName>(name: N, value: Json): value is Contracts[N] & Json =>
  schemas.problems(name, value).length === 0;

export function assertWellFormed<N extends ContractName>(name: N, value: Json): Contracts[N] {
  if (!isWellFormed(name, value)) throw new AdapterError("usage", `invalid_${name}`);
  return value;
}
