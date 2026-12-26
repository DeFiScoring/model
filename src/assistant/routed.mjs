// Takes one question through the routes of #29 under one budget: index, local model, independent challenger, person.
//
// Development only. Production routing uses only qualified models, and there is none, so without the development mode every
// question that the index cannot answer ends as an abstention. In the development mode a person has named the local
// servers in a file. Its results always say "unqualified", and no claim of a model leaves it without needing a person.
import { readFileSync } from "node:fs";
import { utcMillis } from "../contracts/index.mjs";
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { climb } from "../routing/ladder.mjs";
import { createRouter } from "../routing/router.mjs";
import { answerReceipt, ask } from "./ask.mjs";
import { unsupportedReason } from "./question.mjs";
import { SPECIALISTS, answerAs, challenge, metered } from "./specialists.mjs";

export const BUDGET = Object.freeze({ tokens: 24_000, wall_ms: 240_000 });
const CLASSES = ["public", "internal", "confidential", "restricted"];

/** backends: [{ id, use: "author" | "challenger", family, config }] in the order in which authors are tried. */
export function checkBackends(list) {
  if (!Array.isArray(list) || !list.length || list.length > 4) fail("usage", "bad_backend_file");
  for (const b of list) if (typeof b?.id !== "string" || !/^[a-z0-9][a-z0-9.-]{0,40}$/.test(b.id) || !["author", "challenger"].includes(b.use) || typeof b.family !== "string" || !b.family || !b.config || typeof b.config !== "object") fail("usage", "bad_backend_file");
  if (new Set(list.map((b) => b.id)).size !== list.length || new Set(list.map((b) => b.config.model_id)).size !== list.length) fail("usage", "duplicate_backend");
  if (list.some((b) => b.config.allow_unqualified !== true)) fail("refused", "no_model_is_qualified");
  return list;
}
/** The policy of #29 with its registry of qualified models. The registry is empty until #6 qualifies one. */
export const productionRouter = (registry = []) => createRouter({ policy: JSON.parse(readFileSync(new URL("../routing/policy.v1.json", import.meta.url), "utf8")), registry, tools: ["repository-index"] });
/** A policy for the named servers. The IDs say that nobody has qualified them. */
export function developmentRouter(list, kind, at) {
  const route = (b) => ({ id: `development.${b.id}`, kinds: b.use === "challenger" ? ["independent_review"] : [kind], executor: "model", max_classification: "restricted", risk_ceiling: "low", candidate: b.id, family: b.family });
  const policy = { schema: "dsi.routing-policy.v1", version: 1, status: "development", routes: [{ id: "tool.repository", kinds: ["lookup"], executor: "tool", max_classification: "restricted", risk_ceiling: "high", tool: "repository-index" }, ...list.map(route)] };
  const expires_at = new Date(utcMillis(at) + 3_600_000).toISOString();
  // The order of the file decides, so the cost is the place in it and no measured price.
  const registry = list.map((b, i) => ({ candidate: b.id, model_id: b.config.model_id, digest: b.config.model_digest, qualification_version: 1, revoked: false, qualified: { [b.use === "challenger" ? "independent_review" : kind]: { evidence_ref: "operator_opt_in", expires_at } }, max_context_tokens: b.config.context_tokens, required_bytes: b.config.memory_bytes, cost_per_accepted_micros: i }));
  return createRouter({ policy, registry, tools: ["repository-index"] });
}

/**
 * query: as for ask(). source, facts: the ports of openSources().
 * router: productionRouter(), which has no model today, or developmentRouter().
 * backend_of(model_id): { infer, model_digest, close }. It is asked only for a model that the router chose.
 * needs_review: a second family has to read the claims first. Without one the author is not run.
 */
export async function askRouted(query, { source, facts, router, specialist = "repository-analyst", backend_of, budget = BUDGET, budget_bytes, needs_review = true, classification = "restricted", at, ctx, now }) {
  const s = SPECIALISTS[specialist] ?? fail("usage", "unknown_specialist");
  if (!["repository-analyst", "protocol-researcher", "financial-explainer"].includes(specialist)) fail("usage", "not_an_answering_specialist");
  if (!CLASSES.includes(classification)) fail("usage", "bad_classification");
  // The search runs once. Every step checks the citations of what it uses again.
  let found = null;
  const passages = new Map(), once = { search: async (q) => { found ??= await source.search(q); for (const x of found.items) passages.set(x.evidence.id, x.text); return found; }, verify: source.verify };
  // The review reads the same passages as the author, so it has their class.
  let answer = null, shown_class = "restricted";
  const infer = (d) => { const b = backend_of(d.model_id); if (!b || b.model_digest !== d.model_digest) fail("drift", "other_model_served"); return (req) => { shown_class = req.classification; return CLASSES.indexOf(req.classification) > CLASSES.indexOf(classification) ? { ok: false, error: { code: "rights_exceeded" }, tool_proposals: [] } : b.infer(req); }; };
  const run = {
    async tool() {
      // No model here: the index answers, or the passages are found and checked and the question moves on.
      answer = await ask(query, { source: once, facts, infer: null, ctx });
      if (answer.status === "answered") return { status: "answered", output: answer };
      return { status: "abstained", reason: answer.abstention_reason, final: answer.abstention_reason !== "no_model_available" };
    },
    async model(d, _, allowed) {
      const m = metered(infer(d), allowed);
      answer = await answerAs(specialist, query, { source: once, facts: null, infer: m.infer, ctx });
      return { status: answer.status === "answered" ? "answered" : answer.abstention_reason?.startsWith("inference_") ? "failed" : "abstained", output: answer, reason: answer.abstention_reason, tokens: m.calls() ? m.tokens() : 0 };
    },
    async review(d, _, output, allowed) {
      const m = metered(infer(d), allowed), r = await challenge(output, passages, { infer: m.infer, reviewer_id: `model.${d.route}`, at, expires_at: new Date(utcMillis(at) + 3_600_000).toISOString(), query, ctx, classification: shown_class });
      answer = r.answer;
      // One objection removes one claim. The others can stay, still open for a person.
      const left = answer.claims.length > 0;
      return { status: r.status === "objected" && left ? "agreed" : r.status, reason: r.reason ?? (r.status === "objected" ? "claims_removed_after_objection" : null), tokens: m.calls() ? m.tokens() : 0 };
    },
  };
  const share = Math.floor(budget.tokens / (needs_review ? 3 : 2)), context_tokens = Math.min(share, 8192);
  const go = (kind, rest) => climb({ router, run, task: { kind, risk: "low", classification, context_tokens }, at, budget_bytes, budget: rest, step_tokens: share, review_tokens: needs_review ? share : 0, needs_review, max_models: needs_review ? 1 : 2, ...(now ? { now } : {}) });
  // The index first. Then a model with what is left of the same budget.
  let ladder = unsupportedReason(query.question) ? null : await go("lookup", budget);
  if (ladder && ladder.outcome === "abstained" && answer?.abstention_reason === "no_model_available") {
    const rest = { tokens: budget.tokens - ladder.used.tokens, wall_ms: Math.floor(budget.wall_ms - ladder.used.wall_ms) };
    if (rest.tokens > 0 && rest.wall_ms > 0) {
      const next = await go(s.kind, rest);
      ladder = { ...next, budget, steps: [...ladder.steps, ...next.steps], used: { tokens: ladder.used.tokens + next.used.tokens, wall_ms: ladder.used.wall_ms + next.used.wall_ms } };
    } else ladder = { ...ladder, reason: "budget_exhausted" };
  }
  if (!answer) answer = await ask(query, { source: once, facts, infer: null, ctx });
  const { output: _, ...route } = ladder ?? { outcome: "abstained", reason: answer.abstention_reason, steps: [], used: { tokens: 0, wall_ms: 0 }, budget };
  if (route.outcome === "abstained" && answer.status === "answered") answer = withhold(answer, route.reason, { query, ctx });
  const synthetic = answer.model_run ? answer.model_run.synthetic === true : null;
  return { schema: "dsi.routed-answer.v1", specialist, qualification: answer.answered_by === "model" ? "unqualified_development_run" : "no_model_used", synthetic_backend: synthetic, needs_person: answer.claims_to_review > 0, route: { ...route, policy_digest: router.policy_digest }, answer };
}

/** The route ended without an answer, for example over budget. The claims are not shown. Their digests stay. */
function withhold(a, reason, { query, ctx }) {
  const { receipt, ...old } = a;
  const body = { ...old, status: "abstained", abstention_reason: reason, answered_by: null, claims: [], claims_to_review: 0, rejected_claims: [...a.rejected_claims, ...a.claims.map((c) => ({ claim_digest: digest(c.text), reason: "route_abstained" }))] };
  return { ...body, receipt: answerReceipt(body, { query, input_digests: receipt.input_digests, ctx, role: receipt.author.role }) };
}
