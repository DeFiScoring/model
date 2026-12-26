#!/usr/bin/env node
// floor   run the two floor baselines on the public suite and print aggregates.
//         The model, retrieval and specialist arms are recorded as unrun.
// roles   print the evidence gap of every specialist role
// arms    run arm A, a local tool process, on both public suites. The arms that
//         need a model stay unrun. The tool was written for these public cases,
//         so its rate says nothing about other tasks.
// third   compare the third solutions with every expected answer
// status  print one line per stage, level, role and arm. --open 8,9 names the
//         issues without verified acceptance; without it every one counts as open.
import os from "node:os";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { digest, sha256Hex } from "../../src/validation/kernel/canonical.mjs";
import { suite } from "../protocol/suite.mjs";
import { alwaysAbstain, deterministic, emptyAnswer, unavailable } from "./arms.mjs";
import { runArm } from "./run.mjs";
import { scoreRun } from "./score.mjs";
import { comparisonReport } from "./report.mjs";
import { rolePlan } from "./roles.mjs";
import { measures } from "./measures.mjs";
import { evidenceOf, toolProcess } from "./members.mjs";
import { BENCHMARKS, assessRole, casesOf, roleSuite } from "./role-suite.mjs";
import { stageOverview } from "./workflows.mjs";
import { STAGES } from "../protocol/stages.mjs";

export const BUDGET = Object.freeze({ max_ms: 60_000, max_output_bytes: 65_536, max_calls: 8, max_tokens: 32_000, max_cost_usd: 0 });
export async function floorReport() {
  const { manifest, tasks, answers } = suite(), environment = { node: process.version, platform: os.platform(), arch: os.arch() }, scored = [];
  const none = "no local model runtime is qualified or installed (issues 6 and 10)";
  for (const arm of [emptyAnswer(), alwaysAbstain("evidence_stale"), unavailable("local-model", "local-model", none), unavailable("retrieval", "retrieval", none), unavailable("specialists", "specialists", none)]) scored.push(await scoreRun(await runArm(arm, tasks.tasks, { budget: BUDGET, environment, monotonic: () => performance.now() }), { slots: manifest.slots, tasks: tasks.tasks, answers: answers.answers }));
  return comparisonReport(scored, { baseline: "empty-answer", registered: digest(manifest.slots) });
}

const NO_MODEL = "no local model runtime is qualified or installed (issues 6 and 10)", TOOL = fileURLToPath(new URL("./eval-answers/solver.py", import.meta.url));
const environment = () => ({ node: process.version, platform: os.platform(), arch: os.arch() });
export const toolMember = () => toolProcess({ id: "third-solver", command: ["python3", "-I", TOOL], source_digest: sha256Hex(readFileSync(TOOL)) });
/** Arm A for real, and the other three as unrun, on one set of cases. */
export async function armsReport({ slots, tasks, answers }, { member = toolMember() } = {}) {
  const scored = [], extra = [];
  for (const arm of [emptyAnswer(), deterministic("tool", member, evidenceOf(member)), unavailable("local-model", "local-model", NO_MODEL), unavailable("retrieval", "retrieval", NO_MODEL), unavailable("specialists", "specialists", NO_MODEL)]) { const run = await runArm(arm, tasks, { budget: BUDGET, environment: environment(), monotonic: () => performance.now() }); scored.push(await scoreRun(run, { slots, tasks, answers })); extra.push(measures(run, scored.at(-1), answers)); }
  return { report: comparisonReport(scored, { baseline: "empty-answer", registered: digest(slots) }), measures: extra };
}
const mainSet = () => { const { manifest, tasks, answers } = suite(); return { slots: manifest.slots, tasks: tasks.tasks, answers: answers.answers }; };

/** The tracker's and the website's levels are separate scales with the same labels. */
export function statusTable({ open_prerequisites, now }) {
  const rows = stageOverview({ open_prerequisites, now }), none = (track, target, name, status, reasons) => rows.push({ track, target, name, status, reasons });
  for (const track of ["tracker-level", "website-level"]) for (let i = 0; i <= 5; i++) none(track, `L${i}`, track === "tracker-level" ? "DSI tracker scale" : "website contract scale", "blocked", ["no_private_cases", "criteria_not_accepted"]);
  for (const role of Object.keys(BENCHMARKS.roles)) { const a = assessRole(role), c = casesOf(role); none("role", role, `${c.slots.length} public cases in ${new Set(c.slots.map((s) => s.family)).size} families`, a.status, a.reasons); }
  for (const arm of ["local-model", "retrieval", "specialists"]) none("capability", `arm-${arm}`, "comparison arm", "blocked", ["no_qualified_local_model"]);
  return rows;
}
const ALL = STAGES.stages.flatMap((s) => s.prerequisites);
async function main([cmd, ...args]) {
  if (cmd === "floor") console.log(JSON.stringify(await floorReport(), null, 2));
  else if (cmd === "roles") console.table(rolePlan(suite().manifest.slots).map(({ role, cases, families, families_needed, evidence_gap }) => ({ role, cases, families, families_needed, evidence_gap })));
  else if (cmd === "arms") console.log(JSON.stringify({ suite: await armsReport(mainSet()), roles: await armsReport(roleSuite()) }, null, 2));
  else if (cmd === "third") { const r = await (await import("./eval-answers/adjudicate.mjs")).adjudicate(); console.log(JSON.stringify(r, null, 2)); if (r.disputed.length || r.disputed_families.length) process.exitCode = 1; }
  else if (cmd === "status" && (!args.length || (args[0] === "--open" && args.length === 2 && /^\d+(?:,\d+)*$|^none$/.test(args[1])))) console.table(statusTable({ open_prerequisites: !args.length ? ALL : args[1] === "none" ? [] : args[1].split(",").map(Number), now: `${new Date().toISOString().slice(0, 19)}Z` }).map((r) => ({ ...r, reasons: r.reasons.join(" ").replaceAll("prerequisite_open:", "#") })));
  else { console.error("usage: cli.mjs floor | roles | arms | third | status [--open N,N|none]"); process.exitCode = 2; }
}
if (process.argv[1]?.endsWith("evaluation/runner/cli.mjs")) await main(process.argv.slice(2));
