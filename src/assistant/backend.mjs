// Connects `dsi ask` to one local model through the gateway (#13).
import crypto from "node:crypto";
import path from "node:path";
import { createGateway, estimateContext } from "../inference/gateway.mjs";
import { OPERATION } from "../inference/grants.mjs";
import { PORTS } from "../inference/ports.mjs";
import { createLoopbackProvider } from "../inference/providers/loopback.mjs";
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { openLedger } from "../telemetry/ledger.mjs";
import { createMeter } from "../telemetry/meter.mjs";

const POLICY = Object.freeze({ schema: "dsi.ask-policy.v1", operation: OPERATION.operation, host: OPERATION.host, paths: 0, classification: "public", max_tokens: 32768 });
/** Allows exactly one thing: local inference over public text with no other host, file or write scope. */
export const readOnlyBroker = Object.freeze({
  authorize(p) {
    const ok = p.operation === POLICY.operation && p.host === POLICY.host && p.paths.length === 0 && p.inputs.every((i) => i.classification === "public")
      && p.budget.max_files === 0 && p.budget.max_changed_lines === 0 && p.budget.max_tokens <= POLICY.max_tokens;
    return {
      schema: "dsi.decision.v1", id: `decision.${crypto.randomUUID()}`, kind: "permission", subject: { kind: "permission", digest: digest(p) }, outcome: ok ? "allow" : "deny", reason: ok ? "read_only_local_inference" : "outside_ask_policy",
      decided_by: { id: "tool.ask-policy", role: "security-reviewer", kind: "tool" }, policy_digest: digest(POLICY), evidence_ids: [], decided_at: p.requested_at, expires_at: p.expires_at,
    };
  },
});

/**
 * config: { allow_unqualified, dialect, endpoint, model_id, wire_id?, model_digest, context_tokens, max_output_tokens, shared_bytes, own_bytes_per_token, memory_bytes }
 * provider is for tests. Without allow_unqualified there is no backend, because no model is qualified.
 */
export function createBackend(config, { switch_file, state_dir, provider, timeout_ms = 120_000, max_steps = 2 }) {
  if (config.allow_unqualified !== true) return null;
  if (!/^[0-9a-f]{64}$/.test(config.model_digest ?? "")) fail("usage", "model_digest_required");
  const model_id = config.model_id;
  const p = provider ?? createLoopbackProvider({ id: "local", dialect: config.dialect, endpoint: config.endpoint, model: { id: model_id, wire_id: config.wire_id, context_tokens: config.context_tokens, max_output_tokens: config.max_output_tokens } });
  const run_id = crypto.randomUUID();
  const ledger = openLedger({ file: state_dir ? path.join(state_dir, `ask-${run_id}.jsonl`) : undefined });
  const budget = { max_tokens: POLICY.max_tokens, max_wall_ms: timeout_ms * max_steps, max_steps };
  const meter = createMeter({ ledger, pools: { inference: { memory_bytes: config.memory_bytes, machine: "machine.local" } }, task_budget: budget, run_budget: budget });
  const gateway = createGateway({
    upstream: PORTS, providers: [p], models: [{ model_id, provider: p.id, digest: config.model_digest, synthetic: p.synthetic === true, shared_bytes: config.shared_bytes, own_bytes_per_token: config.own_bytes_per_token }],
    registry: [{ model_id, digest: config.model_digest, licence_qualified: true, revoked: false, risk_ceiling: "low", max_context_tokens: config.context_tokens, memory_mb: Math.ceil(config.shared_bytes / 1e6), capabilities: { unqualified_ask: { qualified: true, evidence_ref: "operator_opt_in" } } }],
    hardware: { memory_mb_available: Math.floor(config.memory_bytes / 1e6) }, limits: { max_concurrent: 1, max_queued: 0 }, broker: readOnlyBroker, meter, authorizeModel: (_, m) => m === model_id, switch_file,
  });
  let attempt = 0;
  return {
    model_id, model_digest: config.model_digest, synthetic: p.synthetic === true,
    /** max_tokens and max_ms: what is left of a shared budget. The prompt counts too, by an estimate that is meant to be too high. */
    async infer({ messages, schema, classification = "restricted", role = "repository-analyst", max_tokens = Infinity, max_ms = Infinity, signal }) {
      const max_output_tokens = Math.min(config.max_output_tokens, Math.min(config.context_tokens, max_tokens) - estimateContext(messages));
      if (max_output_tokens < 64) return { ok: false, error: { code: "context_exceeded" } };
      return gateway.submit({ task_id: `task.ask.${run_id}`, attempt: attempt++, kind: "unqualified_ask", purpose: "answer", risk: "low", actor: { id: "model.local", role, kind: "model" }, classification }, { messages, schema, max_output_tokens, timeout_ms: Math.max(1, Math.min(timeout_ms, Math.floor(max_ms))), temperature: 0 }, { signal });
    },
    close: () => { gateway.close(); ledger.close(); },
  };
}
