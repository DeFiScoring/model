#!/usr/bin/env node
// floor   run the two floor baselines on the public suite and print aggregates.
//         The model, retrieval and specialist arms are recorded as unrun.
// roles   print the evidence gap of every specialist role
import os from "node:os";
import { digest } from "../../src/validation/kernel/canonical.mjs";
import { suite } from "../protocol/suite.mjs";
import { alwaysAbstain, emptyAnswer, unavailable } from "./arms.mjs";
import { runArm } from "./run.mjs";
import { scoreRun } from "./score.mjs";
import { comparisonReport } from "./report.mjs";
import { rolePlan } from "./roles.mjs";

export const BUDGET = Object.freeze({ max_ms: 60_000, max_output_bytes: 65_536, max_calls: 8, max_tokens: 32_000, max_cost_usd: 0 });
export async function floorReport() {
  const { manifest, tasks, answers } = suite(), environment = { node: process.version, platform: os.platform(), arch: os.arch() }, scored = [];
  const none = "no local model runtime is qualified or installed (issues 6 and 10)";
  for (const arm of [emptyAnswer(), alwaysAbstain("evidence_stale"), unavailable("local-model", "local-model", none), unavailable("retrieval", "retrieval", none), unavailable("specialists", "specialists", none)]) scored.push(await scoreRun(await runArm(arm, tasks.tasks, { budget: BUDGET, environment, monotonic: () => performance.now() }), { slots: manifest.slots, tasks: tasks.tasks, answers: answers.answers }));
  return comparisonReport(scored, { baseline: "empty-answer", registered: digest(manifest.slots) });
}
if (import.meta.main ?? process.argv[1]?.endsWith("evaluation/runner/cli.mjs")) {
  const cmd = process.argv[2];
  if (cmd === "floor") console.log(JSON.stringify(await floorReport(), null, 2));
  else if (cmd === "roles") console.table(rolePlan(suite().manifest.slots).map(({ role, cases, families, families_needed, evidence_gap }) => ({ role, cases, families, families_needed, evidence_gap })));
  else { console.error("usage: cli.mjs floor | roles"); process.exitCode = 2; }
}
