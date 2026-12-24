// The learning decision: is there a recurring gap, which option closes it, and
// may a weight change even be discussed? The strongest result here is
// `ready_for_owner_review` of a design. Nothing in this package can start a
// training job, write a checkpoint or load a model, and no result grants
// permission to do so.
import { compare, digest, isDigest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { flawlessN } from "../../src/validation/kernel/stats.mjs";
import { isIdentity } from "../protocol/holdout.mjs";

/** From the simplest to the most complex. Only the last one changes weights. */
export const OPTIONS = Object.freeze(["prompt-constraint", "deterministic-tool", "retrieval", "adapter"]);
export const WEIGHT_CHANGING = Object.freeze(["adapter"]);

/**
 * errors: aggregate rows { category, families, cases, periods } from scored
 * development runs. A gap recurs when enough separate families show it in more
 * than one period. One hypothesis is chosen: the widest gap.
 */
export function recurringGap(errors, { min_families = 5, min_periods = 2 } = {}) {
  const ok = errors.filter((e) => Number.isSafeInteger(e.families) && Number.isSafeInteger(e.cases) && e.families >= min_families && e.periods >= min_periods && e.cases >= e.families);
  ok.sort((a, b) => b.families - a.families || b.cases - a.cases || compare(a.category, b.category));
  return ok[0] ? { category: ok[0].category, families: ok[0].families, cases: ok[0].cases } : null;
}

const FIELDS = ["schema", "gap", "hypothesis", "metric", "min_effect", "option", "control", "options_tried", "rights_trace", "split", "contamination", "budget", "reproducibility", "guards", "rollback_owner", "author", "digest"];
/**
 * Problems with a proposal. `results` holds sealed option results from
 * optionResult() by digest: a claim that a simpler option was tried counts only
 * with its result.
 */
export function proposalProblems(p, { results = new Map() } = {}) {
  if (!p || typeof p !== "object") return ["proposal_missing"];
  const out = FIELDS.filter((k) => !(k in p)).map((k) => `field_missing:${k}`);
  for (const k of Object.keys(p)) if (!FIELDS.includes(k)) out.push(`field_unknown:${k}`);
  if (out.length) return out;
  if (p.schema !== "dsi.learning-proposal/1" || !sealed(p)) out.push("proposal_not_sealed");
  if (!OPTIONS.includes(p.option)) out.push("option_unknown");
  if (!p.gap?.category || !(p.gap.families >= 5)) out.push("no_recurring_gap");
  if (typeof p.hypothesis !== "string" || !p.hypothesis || !p.metric) out.push("hypothesis_missing");
  if (!(typeof p.min_effect === "number" && p.min_effect > 0 && p.min_effect < 1)) out.push("effect_size_undeclared");
  if (!p.control || p.control.changes_weights !== false || !isDigest(p.control.config_digest)) out.push("no_training_control_missing");
  const tried = Array.isArray(p.options_tried) ? p.options_tried : [];
  for (const o of OPTIONS.slice(0, Math.max(0, OPTIONS.indexOf(p.option)))) {
    const r = results.get(tried.find((x) => x?.option === o)?.result);
    if (!r || !sealed(r) || r.option !== o || r.gap !== p.gap?.category) out.push(`simpler_option_not_evaluated:${o}`);
    else if (r.evidence !== "measured") out.push(`simpler_option_not_measured:${o}`);
    else if (r.verdict === "effective") out.push(`simpler_option_is_effective:${o}`);
    else if (r.verdict === "uncertain") out.push(`simpler_option_undecided:${o}`);
  }
  const t = p.rights_trace, purpose = { "prompt-constraint": "prompt-example", "deterministic-tool": "tool-fixture", retrieval: "retrieve", adapter: "train-experiment" }[p.option];
  if (!t || !sealed(t) || t.schema !== "dsi.rights-trace/1") out.push("rights_trace_missing");
  else { if (t.purpose !== purpose) out.push("rights_for_other_purpose"); if (Object.keys(t.refused).length) out.push("records_without_rights"); if (!t.usable.length) out.push("no_usable_records"); }
  const s = p.split;
  if (!s || !Number.isSafeInteger(s.fresh_families) || s.fresh_families < flawlessN(0.8) || s.assigned_before_index !== true || !isIdentity(s.held_by) || s.held_by === p.author) out.push("independent_fresh_split_missing");
  if (!p.contamination || !sealed(p.contamination) || p.contamination.clean !== true || p.contamination.findings?.length !== 0) out.push("overlap_or_unscanned");
  const b = p.budget;
  if (!b || ![b.compute_hours, b.cost_usd].every((x) => typeof x === "number" && x >= 0) || b.approved !== false) out.push("budget_undeclared"); // a proposal cannot approve its own budget
  if (!p.reproducibility || !["code_digest", "data_digest", "environment_digest"].every((k) => isDigest(p.reproducibility[k])) || !Number.isSafeInteger(p.reproducibility.seed)) out.push("reproducibility_record_missing");
  if (!p.guards || p.guards.mandatory_failures_allowed !== 0 || !Array.isArray(p.guards.no_regression_kinds) || !p.guards.no_regression_kinds.includes("domain-calculation")) out.push("non_regression_guard_missing");
  if (!isIdentity(p.author) || !isIdentity(p.rollback_owner)) out.push("rollback_owner_missing");
  return [...new Set(out)];
}
export const buildProposal = (body) => seal({ schema: "dsi.learning-proposal/1", ...body });

/**
 * Verdict on one option from a paired comparison with the control
 * (evaluation/runner/report.mjs) and its per-kind losses. A mandatory loss or a
 * lost calculation rejects the option, whatever the average says.
 */
export function optionResult({ option, gap, evidence, comparison, by_kind, mandatory_lost, min_effect }) {
  if (!OPTIONS.includes(option) || !["measured", "synthetic"].includes(evidence) || !(min_effect > 0 && min_effect < 1)) throw new TypeError("option result");
  const a = comparison?.accuracy, reasons = [];
  let verdict;
  if (!a || comparison.baseline !== "control" || !Number.isFinite(a.difference)) { verdict = "rejected"; reasons.push("control_missing"); }
  else if (!Number.isSafeInteger(mandatory_lost) || !by_kind) { verdict = "rejected"; reasons.push("regressions_not_checked"); }
  else {
    if (mandatory_lost > 0) reasons.push("mandatory_case_lost");
    if (["domain-calculation", "chain-reconstruction"].some((k) => by_kind[k]?.lost > 0)) reasons.push("numerical_regression");
    if (["security"].some((k) => by_kind[k]?.lost > 0)) reasons.push("security_regression");
    if (reasons.length) verdict = "rejected";
    else if (!a.ci95) { verdict = "uncertain"; reasons.push("too_few_families"); }
    else if (a.ci95[1] < min_effect) { verdict = "ineffective"; reasons.push("effect_below_minimum"); }
    else if (a.ci95[0] > 0 && a.difference >= min_effect) verdict = "effective";
    else { verdict = "uncertain"; reasons.push("effect_uncertain"); }
  }
  return seal({ schema: "dsi.option-result/1", option, gap, evidence, verdict, reasons, difference: a?.difference ?? null, ci95: a?.ci95 ?? null, min_effect, comparison_digest: comparison ? digest(comparison) : null });
}

/** The simplest effective option wins, even when a more complex one scores higher. */
export function choose(results) {
  const seen = new Map();
  for (const r of results) { if (!sealed(r) || seen.has(r.option)) throw new TypeError("option results"); seen.set(r.option, r); }
  const considered = OPTIONS.map((o) => ({ option: o, verdict: seen.get(o)?.verdict ?? "not_evaluated", reasons: seen.get(o)?.reasons ?? [] })), win = considered.find((c) => c.verdict === "effective");
  const open = win ? considered.slice(0, OPTIONS.indexOf(win.option)).filter((c) => ["not_evaluated", "uncertain"].includes(c.verdict)) : [];
  return seal({ schema: "dsi.learning-choice/1", winner: win && !open.length ? win.option : null, reason: !win ? "no_effective_option" : open.length ? `simpler_option_open:${open[0].option}` : "simplest_effective_option", synthetic: results.some((r) => r.evidence !== "measured"), considered });
}

const OWNER_DECISIONS = Object.freeze(["purpose-specific training rights", "compute and cost budget", "holder of the fresh split", "minimum effect and guards", "rollback owner", "authorization of any experiment that changes weights"]);
/** The reviewed outcome of a proposal. `training_authorized` is always false. */
export function review(proposal, { results, now }) {
  const problems = proposalProblems(proposal, { results });
  if (utcMs(now) === null) problems.push("time_invalid");
  return seal({ schema: "dsi.learning-review/1", proposal_digest: proposal?.digest ?? null, option: proposal?.option ?? null, status: problems.length ? "blocked" : "ready_for_owner_review", problems, owner_decisions_required: OWNER_DECISIONS, training_authorized: false, reviewed_at: now });
}
