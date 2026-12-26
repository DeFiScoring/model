#!/usr/bin/env node
// The performance figures that #4, #25, #26, #28 and #33 ask for, at a fixed
// size and at twice that size, on generated input.
//   node evaluation/runner/performance.mjs [REPEATS]
// `reference_ms` is the time of a fixed amount of hashing in the same process.
// Compare two machines or two versions by the ratio to it, not by milliseconds.
import { createHash } from "node:crypto";
import os from "node:os";
import { fileURLToPath } from "node:url";
import { digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { compareDetection } from "../../src/validation/monitoring/detection.mjs";
import { incidents } from "../../src/validation/monitoring/timeline.mjs";
import { walkForward } from "../../src/validation/walk-forward.mjs";
import { OPTIONS, choose, optionResult } from "../learning/experiment.mjs";
import { trace } from "../learning/rights.mjs";
import { assignSplits } from "../protocol/split.mjs";
import { suite } from "../protocol/suite.mjs";
import { emptyAnswer } from "./arms.mjs";
import { BUDGET } from "./cli.mjs";
import { runArm } from "./run.mjs";
import { scoreRun } from "./score.mjs";

const day = (d) => new Date(Date.UTC(2025, 0, 1 + d)).toISOString().replace(".000Z", "Z"), minute = (m) => new Date(Date.UTC(2026, 0, 1, 0, m)).toISOString().replace(".000Z", "Z");
const words = (id) => Array.from({ length: 14 }, (_, i) => createHash("sha256").update(`${id}:${i}`).digest("hex").slice(0, 7)).join(" ");
const range = (n, f) => Array.from({ length: n }, (_, i) => f(i));

/** #4: assign n case records to splits, with the contamination scan of the result. Per thousand records. */
function split(n) {
  const cases = range(n, (i) => ({ id: `c${i}`, split: "development", family: `f${i}`, root_cause: `r${i}`, lineage: `l${i}`, as_of: i % 2 ? "2026-05-01T00:00:00Z" : "2026-01-01T00:00:00Z", text: words(`c${i}`), code: [] }));
  return [() => assignSplits(cases, { cutoff: "2026-03-01T00:00:00Z" }), (r) => ({ clean: r.scan.clean }), n / 1000];
}
/** #25: a walk-forward study of n entities over 20 dates. Per fold. */
function fold(n) {
  const names = range(n, (i) => `e${i}`), dates = range(20, (i) => day(i * 10));
  const cohort = { members: names.map((entity) => ({ entity, eligible_from: day(0), listing_known_at: day(0), delisted_at: null, delisting_known_at: null })) };
  const rows = dates.flatMap((as_of, i) => names.map((entity, j) => ({ entity, as_of, features_known_at: as_of, label_known_at: day(i * 10 + 5), label: (i + j) % 3 ? 0 : 1, features: { x: j } })));
  const plan = { dates, features: ["x"], evaluated_at: day(400), label_horizon_s: 432_000, test_starts: [day(100), day(150)], test_length_s: 50 * 86_400, embargo_s: 0 };
  return [() => walkForward({ rows, cohort, plan, predictors: { incumbent: () => "0.3" }, min_events: 2 }), (r) => ({ status: r.status }), 2];
}
const RULE = { id: "r", tenant: "t", subject: "s", direction: "above", trigger: "80", clear: "75", grace_s: 600, dwell: { breach: { ticks: 1, secs: 0 }, clear: { ticks: 1, secs: 0 } } };
/** #26: delay and duplicates of a check every 30 minutes against one every minute, over n minutes. */
function detection(n) {
  const path = range(n, (i) => ({ at: minute(i), value: i % 97 < 20 ? "85" : "70", status: "observed" }));
  return [() => compareDetection(RULE, path, { every_minute: path.map((p) => p.at), every_30: path.filter((_, i) => i % 30 === 0).map((p) => p.at) }), (r) => { const a = r.arms.every_30; return { median_delay_s: a.median_delay_s, duplicates: a.duplicates, missed: a.missed, incidents: a.incidents }; }, 1];
}
/** #26: the incident history of n readings, each of which arrives on its own. */
function history(n) {
  const readings = range(n, (i) => ({ at: minute(i), known_at: minute(i), revision: 0, value: i % 7 < 3 ? "85" : "70", status: "observed" }));
  return [() => incidents(RULE, readings), (r) => ({ incidents: r.length }), 1];
}
/** #28: run and score the 100 public cases k times with the empty answer, so that only the harness is measured. Per case. */
function run(k) {
  const s = suite(), slots = [], tasks = [], answers = [];
  for (let i = 0; i < k; i++) s.tasks.tasks.forEach((t, j) => { const task = { ...t, id: `${t.id}-${i}` }, answer = { ...s.answers.answers[j], id: task.id }; tasks.push(task); answers.push(answer); slots.push({ ...s.manifest.slots[j], id: task.id, task_digest: digest(task), answer_digest: digest(answer) }); });
  const set = { slots, tasks, answers };
  return [async () => scoreRun(await runArm(emptyAnswer(), tasks, { budget: BUDGET, environment: { node: process.version }, monotonic: () => performance.now() }), set), (r) => ({ cases: r.rows.length }), tasks.length];
}
/** #33: trace n records of one ancestry and choose among all options. */
function decision(n) {
  const records = range(n, (i) => ({ id: `r${i}`, origin: "synthetic", split: "development", author: "writer", admitted_by: "reviewer", admission: "admitted", classification: "synthetic", content_digest: digest(i), licence: "own-work", consent: "not_required", revoked_at: null, parents: i ? [`r${i - 1}`] : [], rights: [{ purpose: "retrieve", granted: true, reference: "x", expires_at: "2027-01-01T00:00:00Z" }] })), few = records.slice(0, 50).map((r) => r.id);
  return [() => { const t = trace(records, few, { purpose: "retrieve", now: "2026-06-01T00:00:00Z" }); return { usable: t.usable.length, choice: choose(OPTIONS.map((o) => result(o, 0.01, 80))).winner }; }, (r) => r, 1];
}
const kept = { "domain-calculation": { lost: 0 }, "chain-reconstruction": { lost: 0 }, security: { lost: 0 } };
const result = (option, difference, families, half = 0.02) => optionResult({ option, gap: "example", evidence: "synthetic", comparison: { baseline: "control", accuracy: { difference, ci95: [difference - half, difference + half], families } }, by_kind: kept, mandatory_lost: 0, min_effect: 0.05 });
/** #33: how the verdict on one option moves with the number of families that the budget pays for. Invented numbers. */
export const budgetSensitivity = () => [[0.1, "a gain of 10 points"], [0.0, "no gain"]].map(([difference, what]) => ({ what, verdicts: Object.fromEntries([20, 40, 80, 160].map((n) => [n, result("retrieval", difference, n, 0.45 / Math.sqrt(n)).verdict])) }));

const SIZES = Object.freeze([
  [4, "split_ms_per_1000_records", split, 250], [25, "walk_forward_ms_per_fold", fold, 40], [26, "detection_ms", detection, 1000], [26, "incident_history_ms", history, 200], [28, "run_and_score_ms_per_case", run, 1], [33, "decision_ms", decision, 1000],
]);
const median = (xs) => { const s = [...xs].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; }, r3 = (x) => Math.round(x * 1000) / 1000;

export async function performanceReport({ repeats = 3, scale = 1 } = {}) {
  if (!Number.isSafeInteger(repeats) || repeats < 1) throw new TypeError("repeats");
  const t0 = performance.now(), block = Buffer.alloc(1 << 20, 7); for (let i = 0; i < 32; i++) createHash("sha256").update(block).digest(); const reference_ms = r3(performance.now() - t0), rows = [];
  for (const [issue, measure, make, size] of SIZES) {
    const at = [];
    for (const n of [size, 2 * size].map((x) => Math.max(1, Math.round(x * scale)))) {
      const [go, says, per] = make(n), times = []; let out;
      for (let i = 0; i < repeats; i++) { const t = performance.now(); out = await go(); times.push((performance.now() - t) / per); }
      at.push({ size: n, median: r3(median(times)), min: r3(Math.min(...times)), max: r3(Math.max(...times)), result: says(out) });
    }
    rows.push({ issue, measure, fixed: at[0], doubled: at[1], growth: r3(at[1].median / Math.max(at[0].median, 0.001)) });
  }
  return seal({ schema: "dsi.performance-report/1", repeats, environment: { node: process.version, platform: os.platform(), arch: os.arch() }, reference_ms, rows, budget_sensitivity: budgetSensitivity() });
}
if (process.argv[1] === fileURLToPath(import.meta.url)) console.log(JSON.stringify(await performanceReport({ repeats: Number(process.argv[2] ?? 3) }), null, 1));
