#!/usr/bin/env node
// Walks the whole decision once with invented numbers and prints the record.
//   node evaluation/learning/dry-run.mjs
// It trains nothing, calls no model and writes no file.
import { digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { buildProposal, choose, optionResult, recurringGap, review } from "./experiment.mjs";
import { REQUIRED_CHECKS, newLog, simulatePromotion, simulateRollback } from "./lifecycle.mjs";
import { trace } from "./rights.mjs";

const NOW = "2026-06-01T00:00:00Z", LATER = "2027-06-01T00:00:00Z";
const comparison = (difference, ci95) => ({ baseline: "control", accuracy: { difference, ci95, families: 80 } }), kept = (lost = 0) => ({ "domain-calculation": { lost }, "chain-reconstruction": { lost: 0 }, security: { lost: 0 } });
export function dryRun() {
  const gap = recurringGap([{ category: "stale-source-cited", families: 9, cases: 14, periods: 3 }, { category: "rounding-direction", families: 3, cases: 11, periods: 3 }]);
  const base = { gap: gap.category, evidence: "synthetic", mandatory_lost: 0, by_kind: kept(), min_effect: 0.05 };
  const results = [
    optionResult({ ...base, option: "prompt-constraint", comparison: comparison(0.01, [-0.01, 0.03]) }),
    optionResult({ ...base, option: "deterministic-tool", comparison: comparison(0.12, [0.06, 0.18]) }),
    optionResult({ ...base, option: "retrieval", comparison: comparison(0.14, [0.07, 0.2]) }),
    optionResult({ ...base, option: "context-assembly", comparison: comparison(0.02, [-0.02, 0.06]) }),
    optionResult({ ...base, option: "specialist-routing", comparison: comparison(0.03, [-0.01, 0.07]) }),
    optionResult({ ...base, option: "adapter", comparison: comparison(0.2, [0.12, 0.28]), by_kind: kept(1) }),
  ];
  const record = { id: "rec-1", origin: "synthetic", split: "development", author: "writer", admitted_by: "reviewer", admission: "admitted", classification: "synthetic", content_digest: digest("text"), licence: "own-work", consent: "not_required", revoked_at: null, parents: [], rights: [{ purpose: "retrieve", granted: true, reference: "example", expires_at: LATER }] };
  const adapter = buildProposal({
    gap, hypothesis: "An adapter reduces citations of stale sources.", metric: "accuracy", min_effect: 0.05, option: "adapter", control: { changes_weights: false, config_digest: digest("control") },
    options_tried: results.slice(0, 5).map((r) => ({ option: r.option, result: r.digest })), rights_trace: trace([record], ["rec-1"], { purpose: "train-experiment", now: NOW }),
    split: { fresh_families: 0, assigned_before_index: false, held_by: null, fresh_digest: null }, contamination: null, budget: { compute_hours: 0, cost_usd: 0, approved: false }, reproducibility: null,
    guards: { mandatory_failures_allowed: 0, no_regression_kinds: ["domain-calculation", "chain-reconstruction", "security"] }, rollback_owner: null, author: "session-03-validation",
  });
  const checks = Object.fromEntries(REQUIRED_CHECKS.map((c) => [c, true])), move = { subject_kind: "dsi-assistant-configuration", candidate: digest("tool configuration"), author: "builder", approver: "owner-role", rollback_owner: "operator-role", at: NOW };
  let log = newLog(digest("incumbent configuration"));
  log = simulatePromotion(log, { ...move, checks: { ...checks, no_numerical_regression: false } });
  log = simulatePromotion(log, { ...move, checks });
  log = simulateRollback(log, { metrics: { mandatory_failures: 1, security_failures: 0, unauthorized_actions: 0, rights_revocations: 0, drift: "mandatory_regression" }, by: "operator-role", at: "2026-06-02T00:00:00Z" });
  return seal({ schema: "dsi.learning-dry-run/1", notice: "All numbers are invented to exercise the decision. They measure nothing.", gap, results, choice: choose(results), adapter_review: review(adapter, { results: new Map(results.map((r) => [r.digest, r])), records: [record], now: NOW }), lifecycle: log.map(({ event, reasons, triggers }) => ({ event, ...(reasons && { reasons }), ...(triggers && { triggers }) })), training_performed: false });
}
if (process.argv[1]?.endsWith("evaluation/learning/dry-run.mjs")) console.log(JSON.stringify(dryRun(), null, 2));
