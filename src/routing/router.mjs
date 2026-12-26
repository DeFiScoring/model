// Chooses one local route for a task and explains the choice (#29).
//
// Order: deterministic tools first, then the qualified local model with the lowest measured cost.
// When nothing qualifies the answer is to abstain. This file never considers a hosted route.
import { utcMillis } from "../contracts/index.mjs";
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

const RISKS = ["low", "medium", "high"];
const CLASSES = ["public", "internal", "confidential", "restricted"];
const HEX64 = /^[0-9a-f]{64}$/;
const upTo = (order, value, ceiling) => order.includes(value) && order.includes(ceiling) && order.indexOf(value) <= order.indexOf(ceiling);

export function checkPolicy(p) {
  if (p?.schema !== "dsi.routing-policy.v1" || !Number.isSafeInteger(p.version) || p.version < 1 || !Array.isArray(p.routes)) fail("usage", "bad_policy");
  if (new Set(p.routes.map((r) => r.id)).size !== p.routes.length) fail("usage", "duplicate_route");
  for (const r of p.routes) if (!["tool", "model"].includes(r.executor) || !r.kinds.length || !RISKS.includes(r.risk_ceiling) || !CLASSES.includes(r.max_classification)) fail("usage", "bad_route");
  return p;
}

/**
 * registry: [{ candidate, model_id, digest, qualification_version, revoked, qualified: { kind: { evidence_ref, expires_at } },
 *              max_context_tokens, required_bytes, cost_per_accepted_micros | null, features?: [name], latency_ms_p95?: { kind: ms } }]
 * tools: names of deterministic tools that are installed.
 * min_policy_version, min_qualification: { model_id: version } are the newest ones already used; older ones are refused.
 */
export function createRouter({ policy, registry, tools = [], min_policy_version = 1, min_qualification = {} }) {
  checkPolicy(policy);
  if (policy.version < min_policy_version) fail("drift", "policy_downgrade");
  const policy_digest = digest(policy);

  /**
   * task: { kind, risk, classification, context_tokens, model_id?, author_family?, needs?: [feature], max_latency_ms?, exclude?: [route id] }
   * needs and max_latency_ms are checked against measured values. An unmeasured one refuses the route.
   * at: contract time. budget_bytes: memory that one machine has free for a model.
   */
  function choose(task, { at, budget_bytes = null }) {
    const now = utcMillis(at), considered = [], usable = [];
    if (Number.isNaN(now)) fail("usage", "bad_time");
    for (const r of policy.routes.filter((x) => x.kinds.includes(task.kind))) {
      if (task.exclude?.includes(r.id)) continue;
      const no = (gate) => considered.push({ route: r.id, eligible: false, gate });
      if (!upTo(CLASSES, task.classification, r.max_classification)) { no("rights"); continue; }
      if (!upTo(RISKS, task.risk, r.risk_ceiling)) { no("risk"); continue; }
      if (r.executor === "tool") {
        if (!tools.includes(r.tool)) no("tool_not_installed"); else { considered.push({ route: r.id, eligible: true, gate: null }); usable.push({ route: r, model: null }); }
        continue;
      }
      if (task.kind === "independent_review" && (!task.author_family || r.family === task.author_family)) { no("same_family_as_author"); continue; }
      const m = registry.find((x) => r.candidate !== null && x.candidate === r.candidate);
      const q = m?.qualified?.[task.kind];
      const gate = !m ? "not_registered" : m.revoked !== false ? "revoked" : !HEX64.test(m.digest ?? "") ? "digest_unknown"
        : !(m.qualification_version >= (min_qualification[m.model_id] ?? 0)) ? "qualification_downgrade"
        : !q?.evidence_ref ? "not_qualified_for_task" : !(now < utcMillis(q.expires_at)) ? "qualification_expired"
        : !(task.context_tokens <= m.max_context_tokens) ? "context" : budget_bytes === null || !Number.isSafeInteger(m.required_bytes) ? "memory_unknown"
        : m.required_bytes > budget_bytes ? "memory" : (task.needs ?? []).some((f) => !m.features?.includes(f)) ? "capability"
        : task.max_latency_ms === undefined ? null : !Number.isFinite(m.latency_ms_p95?.[task.kind]) ? "latency_unknown" : m.latency_ms_p95[task.kind] > task.max_latency_ms ? "latency" : null;
      considered.push({ route: r.id, eligible: gate === null, gate });
      if (gate === null) usable.push({ route: r, model: m });
    }
    const base = { schema: "dsi.route-decision.v1", policy_version: policy.version, policy_digest, task_kind: task.kind, considered };
    const abstain = (reason) => ({ ...base, decision: "abstain", reason, route: null, model_id: null, model_digest: null });
    if (task.model_id !== undefined) {
      /* A caller may ask for a model by its exact ID only. "latest" and other names are not resolved. */
      if (!registry.some((m) => m.model_id === task.model_id)) return abstain("unapproved_alias");
      const named = usable.find((u) => u.model?.model_id === task.model_id);
      return named ? { ...base, decision: "route", reason: "requested_model_is_qualified", ...pick(named) } : abstain("requested_model_not_qualified");
    }
    if (!usable.length) return abstain(considered.length ? "no_qualified_route" : "unknown_task_kind");
    /* A model without a measured cost sorts after one that has it. */
    const cost = (u) => (u.model === null ? -1 : u.model.cost_per_accepted_micros ?? Infinity);
    usable.sort((a, b) => (cost(a) === cost(b) ? 0 : cost(a) - cost(b)) || (a.model?.required_bytes ?? 0) - (b.model?.required_bytes ?? 0) || compare(a.route.id, b.route.id));
    return { ...base, decision: "route", reason: usable[0].model === null ? "deterministic_tool" : "lowest_cost_qualified", ...pick(usable[0]) };
  }
  const pick = (u) => ({ route: u.route.id, executor: u.route.executor, family: u.route.family ?? null, model_id: u.model?.model_id ?? null, model_digest: u.model?.digest ?? null });
  return Object.freeze({ choose, policy_digest });
}

/** Runs a model route on the gateway with that exact model. An abstention or a tool route starts nothing here. */
export async function dispatch({ router, gateway, task, request, at, budget_bytes, signal }) {
  const decision = router.choose(task, { at, budget_bytes });
  if (decision.decision !== "route" || decision.executor !== "model") return { decision, result: null };
  return { decision, result: await gateway.submit({ ...task, model_id: decision.model_id, model_digest: decision.model_digest }, request, { signal }) };
}

/** Results are reused only for the same policy, route, model bytes, revision and payload. */
export function createRouteCache() {
  const rows = new Map();
  const key = ({ decision, revision, payload_digest }) => digest({ policy: decision.policy_digest, route: decision.route, model: decision.model_digest, revision, payload_digest });
  return Object.freeze({ get: (k) => rows.get(key(k)) ?? null, put: (k, v) => { rows.set(key(k), v); }, size: () => rows.size });
}
