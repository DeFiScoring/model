// Works through the routes for one task under one budget (#29):
//
//   deterministic tool -> cheapest qualified model -> next qualified model -> independent review -> or abstain
//
// Each step needs a route from the router and enough budget left. The whole ladder shares the budget of one task, so
// more steps never mean more spending. No step here can reach a hosted model.
import { fail } from "../lib/errors.mjs";

const posInt = (n) => Number.isSafeInteger(n) && n > 0;

/**
 * run.tool(decision, task) and run.model(decision, task, { tokens, wall_ms }) -> { status, output?, tokens, wall_ms, reason? }
 *   status: "answered", "abstained" or "failed". A tool may omit tokens.
 * run.review(decision, task, output, budget) -> { status: "agreed" | "objected" | "unsure", tokens, wall_ms }
 * budget: { tokens, wall_ms }. step_tokens is what a model step may need at most. review_tokens is kept back when a review is required.
 */
export async function climb({ router, run, task, at, budget_bytes = null, budget, step_tokens, review_tokens = 0, needs_review = false, max_models = 2, now = () => performance.now() }) {
  if (!posInt(budget?.tokens) || !posInt(budget?.wall_ms) || !posInt(step_tokens) || (needs_review && !posInt(review_tokens))) fail("usage", "ladder_budget");
  const steps = [], used = { tokens: 0, wall_ms: 0 }, tried = [];
  const left = () => ({ tokens: budget.tokens - used.tokens, wall_ms: Math.max(0, budget.wall_ms - used.wall_ms) });
  const over = () => used.tokens > budget.tokens || used.wall_ms > budget.wall_ms;
  const end = (outcome, reason, output = null, review = null) => ({ schema: "dsi.ladder-result.v1", outcome, reason, output, review, used: { ...used }, budget, steps });
  /** A missing count is charged at what the step was allowed, never as nothing. */
  async function step(kind, decision, allowed, work) {
    const t0 = now();
    let r;
    try { r = await work(); } catch { r = { status: "failed", reason: "step_threw" }; }
    const tokens = Number.isSafeInteger(r.tokens) && r.tokens >= 0 ? r.tokens : kind === "tool" ? 0 : allowed;
    const wall_ms = Number.isFinite(r.wall_ms) && r.wall_ms >= 0 ? r.wall_ms : now() - t0;
    used.tokens += tokens; used.wall_ms += wall_ms;
    steps.push({ kind, route: decision.route, model_id: decision.model_id, status: r.status, reason: r.reason ?? null, tokens, wall_ms });
    return r;
  }

  let decision = router.choose(task, { at, budget_bytes });
  while (decision.decision === "route" && decision.executor === "tool") {
    const r = await step("tool", decision, 0, () => run.tool(decision, task));
    if (over()) return end("abstained", "budget_exceeded");
    if (r.status === "answered") return end("answered", "deterministic_tool", r.output);
    tried.push(decision.route);
    // "Not found" is the tool's answer. Only a tool that does not cover the question hands it on.
    if (r.status === "abstained" && r.final === true) return end("abstained", r.reason ?? "tool_abstained");
    decision = router.choose({ ...task, exclude: tried }, { at, budget_bytes });
  }
  for (let n = 0; n < max_models && decision.decision === "route"; n++) {
    const free = left().tokens - (needs_review ? review_tokens : 0);
    if (free < step_tokens || left().wall_ms < 1) return end("abstained", "budget_exhausted");
    // Without an independent reviewer the answer could not be used, so the model is not run at all.
    const reviewer = needs_review ? router.choose({ ...task, kind: "independent_review", model_id: undefined, author_family: decision.family }, { at, budget_bytes }) : null;
    if (reviewer && reviewer.decision !== "route") return end("abstained", "no_independent_reviewer");
    const author = decision, r = await step("model", author, step_tokens, () => run.model(author, task, { tokens: step_tokens, wall_ms: left().wall_ms }));
    if (over()) return end("abstained", "budget_exceeded");
    if (r.status === "answered") {
      if (!needs_review) return end("answered", "model", r.output);
      const v = await step("review", reviewer, review_tokens, () => run.review(reviewer, task, r.output, { tokens: review_tokens, wall_ms: left().wall_ms }));
      if (over()) return end("abstained", "budget_exceeded");
      // A second model that agrees is no proof. The answer stays open for a person either way.
      return v.status === "agreed" ? end("answered", "model_needs_person", r.output, "no_objection") : end("abstained", v.status === "objected" ? "reviewer_objected" : "review_failed");
    }
    tried.push(author.route);
    decision = router.choose({ ...task, exclude: tried }, { at, budget_bytes });
  }
  const last = steps.filter((s) => s.kind === "model").at(-1);
  return end("abstained", last ? `model_${last.status}` : decision.reason);
}
