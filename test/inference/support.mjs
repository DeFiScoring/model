// Synthetic gateway parts shared by the inference, routing and assistant tests.
import http from "node:http";
import path from "node:path";
import { createGateway } from "../../src/inference/gateway.mjs";
import { PORTS } from "../../src/inference/ports.mjs";
import { createScriptedProvider } from "../../src/inference/providers/scripted.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { openLedger } from "../../src/telemetry/ledger.mjs";
import { createMeter } from "../../src/telemetry/meter.mjs";
import { tempDir } from "../support/repo.mjs";

export const actor = { id: "actor.analyst", role: "repository-analyst", kind: "model" };
export const task = (o = {}) => ({ task_id: "task.one", attempt: 0, kind: "triage", risk: "low", actor, classification: "public", ...o });
export const ask = (content = "hello", o = {}) => ({ messages: [{ role: "user", content }], max_output_tokens: 50, timeout_ms: 5000, ...o });

/** A policy tool that allows exactly the request it is given. */
export const allowBroker = {
  authorize: (p) => ({
    schema: "dsi.decision.v1", id: `decision.${p.id}`, kind: "permission", subject: { kind: "permission", digest: digest(p) }, outcome: "allow", reason: "synthetic_policy",
    decided_by: { id: "actor.policy", role: "security-reviewer", kind: "tool" }, policy_digest: "0".repeat(64), evidence_ids: [], decided_at: p.requested_at, expires_at: p.expires_at,
  }),
};
export const entry = (model_id, o = {}) => ({
  model_id, digest: "1".repeat(64), licence_qualified: true, revoked: false, risk_ceiling: "medium", max_context_tokens: 4096, memory_mb: 1,
  capabilities: { triage: { qualified: true, evidence_ref: "synthetic" }, code: { qualified: true, evidence_ref: "synthetic" } }, ...o,
});
export const budgets = { task_budget: { max_tokens: 100_000, max_wall_ms: 10_000_000, max_steps: 100 }, run_budget: { max_tokens: 1_000_000, max_wall_ms: 100_000_000, max_steps: 1000 } };
export const meterWith = (o = {}) => createMeter({ ledger: openLedger(), pools: { inference: { memory_bytes: 1e9, machine: "machine.a" }, simulation: { memory_bytes: 1e9, machine: "machine.a" } }, ...budgets, ...o });

export function rig(o = {}) {
  const ledger = o.ledger ?? openLedger();
  const meter = o.meter ?? meterWith({ ledger });
  const provider = o.provider ?? createScriptedProvider({ model: { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 }, respond: o.respond, latency_ms: o.latency_ms });
  const gateway = createGateway({
    upstream: PORTS, providers: [provider], models: [{ model_id: "tiny", provider: provider.id, digest: "1".repeat(64), synthetic: true, shared_bytes: 1000, own_bytes_per_token: 10 }],
    registry: [entry("tiny")], hardware: { memory_mb_available: 100 }, limits: { max_concurrent: 1, max_queued: 4 }, broker: allowBroker, meter, authorizeModel: () => true, ...o.gateway,
  });
  return { gateway, provider, meter, ledger };
}

/** A stand-in for a local model server. It listens on a Unix socket, so no TCP port is opened. */
export async function fakeServer(t, handler, { health = (r, res) => res.end() } = {}) {
  const file = path.join(tempDir(t, "dsi-s-"), "m.sock");
  const seen = [];
  const server = http.createServer(async (req, res) => {
    let body = ""; for await (const c of req) body += c;
    const r = { method: req.method, url: req.url, body: body ? JSON.parse(body) : null, closed: false };
    res.on("close", () => { r.closed = true; });
    seen.push(r);
    if (req.url === "/health") return health(r, res);
    return handler(r, res);
  });
  await new Promise((r) => server.listen(file, r));
  t.after(() => { server.closeAllConnections(); server.close(); });
  return { endpoint: `unix:${file}`, seen };
}
export const sse = (res, chunks) => { res.setHeader("content-type", "text/event-stream"); for (const c of chunks) res.write(`data: ${typeof c === "string" ? c : JSON.stringify(c)}\n\n`); res.end(); };
export const say = (text, { finish = "stop", model = "tiny", usage = { prompt_tokens: 5, completion_tokens: 3 } } = {}) => [
  { model, choices: [{ delta: { role: "assistant" } }] }, { model, choices: [{ delta: { content: text } }] },
  { model, choices: [{ delta: {}, finish_reason: finish }] }, ...(usage ? [{ model, choices: [], usage }] : []), "[DONE]",
];
