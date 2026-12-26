// The learning decision: is there a recurring gap, which option closes it, and
// may a weight change even be discussed? The strongest result here is
// `ready_for_owner_review` of a design. Nothing in this package can start a
// training job, write a checkpoint or load a model, and no result grants
// permission to do so.
import { canonicalJson, compare, digest, isDigest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { flawlessN, wilson } from "../../src/validation/kernel/stats.mjs";
import { PARAMETERS, SCAN_SCHEMA, answersCovered } from "../protocol/contamination.mjs";
import { isIdentity } from "../protocol/holdout.mjs";
import { OPTION_DETAILS } from "./options.mjs";
import { trace } from "./rights.mjs";

/** One lost case of these kinds rejects an option, whatever the average says. */
export const GUARDED_KINDS = Object.freeze(["domain-calculation", "chain-reconstruction", "security"]);
/** From the simplest to the most complex, with what each one needs, in options.mjs. The last three change weights. */
export const OPTIONS = Object.freeze(OPTION_DETAILS.map((o) => o.option));
export const WEIGHT_CHANGING = Object.freeze(OPTION_DETAILS.filter((o) => o.changes_weights).map((o) => o.option));
const PURPOSE = Object.fromEntries(OPTION_DETAILS.map((o) => [o.option, o.right]));
/** A gap has to stay for this many periods before a weight change may be discussed. Proposed here, for the owner to decide. */
export const PERSISTENT_PERIODS = 3;

/**
 * errors: aggregate rows { category, families, cases, periods } from scored
 * development runs. A gap recurs when enough separate families show it in more
 * than one period. One hypothesis is chosen: the widest gap.
 */
export function recurringGap(errors, { min_families = 5, min_periods = 2 } = {}) {
  const ok = errors.filter((e) => Number.isSafeInteger(e.families) && Number.isSafeInteger(e.cases) && e.families >= min_families && e.periods >= min_periods && e.cases >= e.families);
  ok.sort((a, b) => b.families - a.families || b.cases - a.cases || compare(a.category, b.category));
  return ok[0] ? { category: ok[0].category, families: ok[0].families, cases: ok[0].cases, periods: ok[0].periods } : null;
}

const FIELDS = ["schema", "gap", "hypothesis", "metric", "min_effect", "option", "control", "options_tried", "rights_trace", "split", "contamination", "budget", "reproducibility", "guards", "rollback_owner", "author", "digest"];
/**
 * Problems with a proposal. `results` holds sealed option results from
 * optionResult() by digest: a claim that a simpler option was tried counts only
 * with its result. `records` are the rights records, traced again at `now`,
 * because a right can expire or be withdrawn after the proposal was written.
 */
export function proposalProblems(p, { results = new Map(), records = null, now = null } = {}) {
  if (!p || typeof p !== "object") return ["proposal_missing"];
  const out = FIELDS.filter((k) => !(k in p)).map((k) => `field_missing:${k}`);
  for (const k of Object.keys(p)) if (!FIELDS.includes(k) && k !== "teacher") out.push(`field_unknown:${k}`);
  if (out.length) return out;
  if (p.schema !== "dsi.learning-proposal/1" || !sealed(p)) out.push("proposal_not_sealed");
  if (!OPTIONS.includes(p.option)) out.push("option_unknown");
  if (!p.gap?.category || !recurringGap([p.gap])) out.push("no_recurring_gap");
  if (WEIGHT_CHANGING.includes(p.option) && !(p.gap?.periods >= PERSISTENT_PERIODS)) out.push("gap_not_persistent");
  // Distillation copies another model. Its terms decide whether that is allowed, and its outputs are data with an owner.
  const T = p.teacher;
  if (p.option === "distillation" ? !(T && isDigest(T.model_digest) && T.hosted === false && T.output_use_permitted === true && typeof T.terms_reference === "string" && T.terms_reference) : T !== undefined) out.push(p.option === "distillation" ? "teacher_rights_missing" : "teacher_not_applicable");
  if (typeof p.hypothesis !== "string" || !p.hypothesis || !p.metric) out.push("hypothesis_missing");
  if (!(typeof p.min_effect === "number" && p.min_effect > 0 && p.min_effect < 1)) out.push("effect_size_undeclared");
  if (!p.control || p.control.changes_weights !== false || !isDigest(p.control.config_digest)) out.push("no_training_control_missing");
  const tried = Array.isArray(p.options_tried) ? p.options_tried : [];
  for (const o of OPTIONS.slice(0, Math.max(0, OPTIONS.indexOf(p.option)))) {
    const r = results.get(tried.find((x) => x?.option === o)?.result);
    if (!r || !sealed(r) || r.schema !== "dsi.option-result/1" || !["effective", "ineffective", "rejected", "uncertain"].includes(r.verdict) || r.option !== o || r.gap !== p.gap?.category || r.min_effect !== p.min_effect) out.push(`simpler_option_not_evaluated:${o}`);
    else if (r.evidence !== "measured") out.push(`simpler_option_not_measured:${o}`);
    else if (r.verdict === "effective") out.push(`simpler_option_is_effective:${o}`);
    else if (r.verdict === "uncertain") out.push(`simpler_option_undecided:${o}`);
  }
  const t = p.rights_trace, purpose = PURPOSE[p.option];
  if (!t || !sealed(t) || t.schema !== "dsi.rights-trace/1") out.push("rights_trace_missing");
  else { if (t.purpose !== purpose) out.push("rights_for_other_purpose"); if (Object.keys(t.refused ?? { unknown: 1 }).length) out.push("records_without_rights"); if (!t.usable?.length) out.push("no_usable_records");
    else { let again = null; try { again = trace(records, t.usable, { purpose, now }); } catch { /* reported below */ } if (!again || again.records_digest !== t.records_digest) out.push("rights_not_rechecked"); else if (Object.keys(again.refused).length) out.push("rights_no_longer_valid"); } }
  const s = p.split;
  if (!s || !Number.isSafeInteger(s.fresh_families) || s.fresh_families < flawlessN(0.8) || s.assigned_before_index !== true || !isIdentity(s.held_by) || s.held_by === p.author) out.push("independent_fresh_split_missing");
  // The scan must compare the records of this experiment with this fresh split, its answers and a corpus.
  const c = p.contamination, k = c?.checked;
  if (!sealed(c) || c.schema !== SCAN_SCHEMA || c.clean !== true || c.findings?.length !== 0 || canonicalJson(c.parameters ?? null) !== canonicalJson(PARAMETERS)) out.push("overlap_or_unscanned");
  else if (!(k.corpus_count >= 1) || !answersCovered(c, k.protected_ids) || !(k.protected_families >= s?.fresh_families) || k.protected_digest !== s?.fresh_digest || k.development_digest !== p.reproducibility?.data_digest) out.push("scan_for_other_data");
  if (!Array.isArray(k?.without_canary) || k.without_canary.length) out.push("protected_case_without_canary");
  // The records with rights must be exactly the scanned ones, text for text.
  const texts = Array.isArray(k?.development_texts) ? k.development_texts : [], held = new Map((records ?? []).map((r) => [r.id, r.content_digest]));
  if (!texts.length || canonicalJson(texts.map((x) => x[0])) !== canonicalJson(t?.usable ?? null) || texts.some(([id, d]) => held.get(id) !== d)) out.push("rights_for_other_data");
  const b = p.budget;
  if (!b || ![b.compute_hours, b.cost_usd].every((x) => typeof x === "number" && x >= 0) || b.approved !== false) out.push("budget_undeclared"); // a proposal cannot approve its own budget
  if (!p.reproducibility || !["code_digest", "data_digest", "environment_digest"].every((k) => isDigest(p.reproducibility[k])) || !Number.isSafeInteger(p.reproducibility.seed)) out.push("reproducibility_record_missing");
  if (!p.guards || p.guards.mandatory_failures_allowed !== 0 || !Array.isArray(p.guards.no_regression_kinds) || !GUARDED_KINDS.every((x) => p.guards.no_regression_kinds.includes(x))) out.push("non_regression_guard_missing");
  if (!isIdentity(p.author) || !isIdentity(p.rollback_owner)) out.push("rollback_owner_missing");
  return [...new Set(out)];
}
export const buildProposal = (body) => seal({ schema: "dsi.learning-proposal/1", ...body });

/** The kind of arm (evaluation/runner/arms.mjs) that can stand for an option. An arm carries the name of its option. */
const ARM_KIND = Object.freeze({ "deterministic-tool": "deterministic", retrieval: "retrieval", "specialist-routing": "specialists" });
/** What the option lost against the control, counted from the two scored runs of the report. Null when they do not belong to it. */
function losses(report, option, runs) {
  const [a, b] = [runs?.option, runs?.control]; if (![[a, option], [b, "control"]].every(([s, id]) => sealed(s) && s.arm === id && s.status === "completed" && report.arms.find((x) => x.arm === id)?.scored_digest === s.digest)) return null;
  // A chosen part of the set could leave out exactly the cases that were lost.
  if (!Array.isArray(report.qualification?.blockers) || report.qualification.blockers.includes("not_the_full_registered_set") || !GUARDED_KINDS.every((k) => b.rows.some((r) => r.kind === k))) return null;
  const now = new Map(a.rows.map((r) => [r.task, r.outcome])), lost = b.rows.filter((r) => r.outcome === "pass" && now.get(r.task) !== "pass");
  return { mandatory_lost: lost.filter((r) => r.mandatory).length, by_kind: Object.fromEntries(GUARDED_KINDS.map((k) => [k, { lost: lost.filter((r) => r.kind === k).length }])) };
}
/** A result may call itself measured only with the sealed report that holds this comparison between two measured arms. */
const measuredIn = (r, c) => Boolean(c) && r?.schema === "dsi.comparison-report/1" && sealed(r) && Array.isArray(r.comparisons) && Array.isArray(r.arms) && r.comparisons.some((x) => canonicalJson(x) === canonicalJson(c)) && [c.arm, c.baseline].every((id) => r.arms?.find((a) => a.arm === id)?.evidence === "measured");
const standsFor = (option, r, c) => c.arm === option && r.arms.find((a) => a.arm === option)?.kind === (ARM_KIND[option] ?? "local-model");
/**
 * Verdict on one option from a paired comparison with the control
 * (evaluation/runner/report.mjs) and its per-kind losses. A mandatory loss or a
 * lost calculation rejects the option, whatever the average says. Missing or
 * unusable measurements give `invalid`, which counts as not evaluated.
 * A measured result needs report and runs: { option, control }, the two scored
 * runs. Its losses are counted from them; by_kind and mandatory_lost are for
 * synthetic results only.
 * `ineffective` also needs enough families: if none of n differ, a gain in up to
 * wilson(0, n) of them is still possible.
 */
export function optionResult({ option, gap, evidence, comparison, by_kind, mandatory_lost, min_effect, report = null, runs = null }) {
  if (!OPTIONS.includes(option) || !["measured", "synthetic"].includes(evidence) || !(min_effect > 0 && min_effect < 1)) throw new TypeError("option result");
  if (evidence === "measured" && measuredIn(report, comparison) && standsFor(option, report, comparison)) { const l = losses(report, option, runs); by_kind = l?.by_kind; mandatory_lost = l?.mandatory_lost; }
  const a = comparison?.accuracy, reasons = [], count = (n) => Number.isSafeInteger(n) && n >= 0, lost = (k) => by_kind?.[k]?.lost;
  let verdict;
  if (evidence === "measured" && !measuredIn(report, comparison)) { verdict = "invalid"; reasons.push("no_measured_report"); }
  else if (evidence === "measured" && !standsFor(option, report, comparison)) { verdict = "invalid"; reasons.push("arm_is_not_this_option"); }
  else if (!a || comparison.baseline !== "control" || !Number.isFinite(a.difference) || !count(a.families) || !(a.ci95 === null || (Array.isArray(a.ci95) && a.ci95.length === 2 && a.ci95.every(Number.isFinite) && a.ci95[0] <= a.ci95[1]))) { verdict = "invalid"; reasons.push("control_missing"); }
  else if (!count(mandatory_lost) || !GUARDED_KINDS.every((k) => count(lost(k)))) { verdict = "invalid"; reasons.push("regressions_not_checked"); }
  else {
    if (mandatory_lost > 0) reasons.push("mandatory_case_lost");
    if (lost("domain-calculation") > 0 || lost("chain-reconstruction") > 0) reasons.push("numerical_regression");
    if (lost("security") > 0) reasons.push("security_regression");
    if (reasons.length) verdict = "rejected";
    else if (!a.ci95) { verdict = "uncertain"; reasons.push("too_few_families"); }
    else if (a.ci95[0] > 0 && a.difference >= min_effect) verdict = "effective";
    else if (a.ci95[1] < min_effect && a.families > 0 && wilson(0, a.families)[1] < min_effect) { verdict = "ineffective"; reasons.push("effect_below_minimum"); }
    else { verdict = "uncertain"; reasons.push(a.ci95[1] < min_effect ? "too_few_families" : "effect_uncertain"); }
  }
  return seal({ schema: "dsi.option-result/1", option, gap, evidence, verdict, reasons, difference: a?.difference ?? null, ci95: a?.ci95 ?? null, min_effect, comparison_digest: comparison ? digest(comparison) : null });
}

/** The simplest effective option wins, even when a more complex one scores higher. */
export function choose(results) {
  const seen = new Map();
  for (const r of results) { if (!sealed(r) || seen.has(r.option)) throw new TypeError("option results"); seen.set(r.option, r); }
  if (new Set(results.map((r) => digest([r.gap, r.min_effect]))).size > 1) throw new TypeError("option results for different questions");
  const considered = OPTIONS.map((o) => ({ option: o, verdict: seen.get(o)?.verdict ?? "not_evaluated", reasons: seen.get(o)?.reasons ?? [] })), win = considered.find((c) => c.verdict === "effective");
  const open = win ? considered.slice(0, OPTIONS.indexOf(win.option)).filter((c) => ["not_evaluated", "invalid", "uncertain"].includes(c.verdict)) : [];
  return seal({ schema: "dsi.learning-choice/1", winner: win && !open.length ? win.option : null, reason: !win ? "no_effective_option" : open.length ? `simpler_option_open:${open[0].option}` : "simplest_effective_option", synthetic: results.some((r) => r.evidence !== "measured"), considered });
}

const OWNER_DECISIONS = Object.freeze(["purpose-specific training rights", "compute and cost budget", "holder of the fresh split", "minimum effect and guards", "rollback owner", "authorization of any experiment that changes weights"]);
/** The reviewed outcome of a proposal. `training_authorized` is always false. */
export function review(proposal, { results, records, now }) {
  let problems; try { problems = proposalProblems(proposal, { results, records, now }); } catch { problems = ["proposal_malformed"]; }
  if (utcMs(now) === null) problems.push("time_invalid");
  return seal({ schema: "dsi.learning-review/1", proposal_digest: proposal?.digest ?? null, option: proposal?.option ?? null, status: problems.length ? "blocked" : "ready_for_owner_review", problems, owner_decisions_required: OWNER_DECISIONS, training_authorized: false, reviewed_at: now });
}
