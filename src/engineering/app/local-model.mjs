// One local model behind the gateway (#13) for modelWriter(). It is off unless the operator opts in, because no model is qualified.
import path from "node:path";
import { randomUUID } from "node:crypto";
import { createGateway } from "../../inference/gateway.mjs";
import { OPERATION } from "../../inference/grants.mjs";
import { PORTS } from "../../inference/ports.mjs";
import { createLoopbackProvider } from "../../inference/providers/loopback.mjs";
import { digest } from "../../lib/canonical.mjs";
import { fail } from "../../lib/errors.mjs";
import { openLedger } from "../../telemetry/ledger.mjs";
import { createMeter } from "../../telemetry/meter.mjs";
import { LIMITS } from "./model-writer.mjs";

const POLICY = Object.freeze({ schema: "dsi.patch-proposal-policy.v1", purpose: "patch_proposal", operation: OPERATION.operation, host: OPERATION.host, paths: 0, classification: "public", max_tokens: 65_536 });
/** Allows local inference over synthetic text for a proposal. The model gets no file, no write and no other host. */
const broker = Object.freeze({
  authorize(p) {
    const ok = p.purpose === POLICY.purpose && p.operation === POLICY.operation && p.host === POLICY.host && p.paths.length === 0 && p.inputs.every((i) => i.classification === "public") && p.budget.max_files === 0 && p.budget.max_changed_lines === 0 && p.budget.max_tokens <= POLICY.max_tokens;
    return { schema: "dsi.decision.v1", id: `decision.${randomUUID()}`, kind: "permission", subject: { kind: "permission", digest: digest(p) }, outcome: ok ? "allow" : "deny", reason: ok ? "local_patch_proposal" : "outside_proposal_policy", decided_by: { id: "tool.proposal-policy", role: "security-reviewer", kind: "tool" }, policy_digest: digest(POLICY), evidence_ids: [], decided_at: p.requested_at, expires_at: p.expires_at };
  },
});

/** config: the backend file of `dsi ask`. actor: the writer of the workbench. rounds: requests in one workflow. provider is for tests. */
export function openLocalModel(config, { actor, switch_file, state_dir, provider, rounds = 4, timeout_ms = LIMITS.timeout_ms }) {
  if (config?.allow_unqualified !== true) fail("refused", "no_qualified_model");
  if (!/^[0-9a-f]{64}$/.test(config.model_digest ?? "")) fail("usage", "model_digest_required");
  if (actor?.kind !== "model") fail("usage", "writer_is_not_a_model");
  const { model_id } = config, p = provider ?? createLoopbackProvider({ id: "local", dialect: config.dialect, endpoint: config.endpoint, model: { id: model_id, wire_id: config.wire_id, context_tokens: config.context_tokens, max_output_tokens: config.max_output_tokens } });
  const ledger = openLedger({ file: state_dir ? path.join(state_dir, `writer-${randomUUID()}.jsonl`) : undefined }), budget = { max_tokens: POLICY.max_tokens * rounds, max_wall_ms: timeout_ms * rounds, max_steps: rounds };
  const meter = createMeter({ ledger, pools: { inference: { memory_bytes: config.memory_bytes, machine: "machine.local" } }, task_budget: budget, run_budget: budget });
  const gateway = createGateway({
    upstream: PORTS, providers: [p], models: [{ model_id, provider: p.id, digest: config.model_digest, synthetic: p.synthetic === true, shared_bytes: config.shared_bytes, own_bytes_per_token: config.own_bytes_per_token }],
    registry: [{ model_id, digest: config.model_digest, licence_qualified: true, revoked: false, risk_ceiling: "low", max_context_tokens: config.context_tokens, memory_mb: Math.ceil(config.shared_bytes / 1e6), capabilities: { unqualified_patch: { qualified: true, evidence_ref: "operator_opt_in" } } }],
    hardware: { memory_mb_available: Math.floor(config.memory_bytes / 1e6) }, limits: { max_concurrent: 1, max_queued: 0 }, broker, meter, authorizeModel: (_, m) => m === model_id, switch_file,
  });
  return {
    infer: (request, { task_id, round, signal }) => gateway.submit({ task_id, attempt: round, kind: "unqualified_patch", purpose: POLICY.purpose, risk: "low", actor, classification: "public" }, request, { signal }),
    close: () => { gateway.close(); ledger.close(); },
  };
}
