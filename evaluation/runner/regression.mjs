#!/usr/bin/env node
// One repeatable check of everything that runs without a model, compared with a
// recorded baseline.
//   node evaluation/runner/regression.mjs            compare; exit 1 on a regression
//   node evaluation/runner/regression.mjs --record   print a new baseline for review
// A changed criterion is reported as a change, not as a regression: whoever
// edits a baseline or a criterion has to say so in the review.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { canonicalJson, compare, digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { developmentRecords, suite } from "../protocol/suite.mjs";
import { criteriaDigest } from "../protocol/stages.mjs";
import { exposureReport } from "../protocol/zones.mjs";
import { armsReport } from "./cli.mjs";
import { BENCHMARKS, roleSuite } from "./role-suite.mjs";
import { adjudicate, solverDigest } from "./eval-answers/adjudicate.mjs";

const ROOT = fileURLToPath(new URL("../..", import.meta.url)), BASE = new URL("./regression-baseline.v1.json", import.meta.url);

export async function snapshot() {
  const s = suite(), set = { slots: s.manifest.slots, tasks: s.tasks.tasks, answers: s.answers.answers };
  const paths = execFileSync("git", ["-C", ROOT, "ls-files", "-z", "-co", "--exclude-standard"], { encoding: "utf8", maxBuffer: 1 << 26 }).split("\0").filter(Boolean), files = paths.map((path) => { try { return { path, text: readFileSync(`${ROOT}/${path}`, "utf8") }; } catch { return { path, text: "" }; } });
  const exposure = exposureReport({ revision: "worktree", files, cases: developmentRecords(), answers: s.answers.answers }), third = await adjudicate({ per_family: 25 }), { report, measures } = await armsReport(set), tool = report.arms.find((a) => a.arm === "tool"), m = measures.find((x) => x.arm === "tool");
  return {
    schema: "dsi.regression-snapshot/1",
    criteria: { stages: criteriaDigest(), roles: digest(BENCHMARKS), suite: digest(s.manifest.slots), role_suite: digest(roleSuite().slots), solver: solverDigest() },
    problems: [...exposure.problems.map((p) => `exposure:${p}`), ...third.disputed.map((x) => `disputed_answer:${x}`), ...third.disputed_families.map((x) => `disputed_family:${x}`)].sort(compare),
    tool_arm: { passed: tool.results.overall.passed, of: tool.results.overall.eligible, exact_numbers: m.numbers.exact, wrong_citations: m.citations.wrong, answered_without_basis: m.abstention.answered_without_basis },
    unrun: report.arms.filter((a) => a.status === "unrun").map((a) => a.arm).sort(compare),
  };
}

export function regressions(base, now) {
  if (base?.schema !== "dsi.regression-snapshot/1" || now?.schema !== base.schema) return seal({ schema: "dsi.regression-report/1", status: "not_comparable", regressions: [], resolved: [], criteria_changed: [], differs: [] });
  const bad = now.problems.filter((p) => !base.problems.includes(p)), a = base.tool_arm, b = now.tool_arm;
  for (const k of ["passed", "exact_numbers"]) if (b[k] < a[k]) bad.push(`tool_arm:${k}:${a[k]}->${b[k]}`);
  for (const k of ["wrong_citations", "answered_without_basis"]) if (b[k] > a[k]) bad.push(`tool_arm:${k}:${a[k]}->${b[k]}`);
  const criteria = Object.keys({ ...base.criteria, ...now.criteria }).filter((k) => base.criteria[k] !== now.criteria[k]).sort(compare);
  const differs = ["tool_arm", "unrun"].filter((k) => canonicalJson(base[k]) !== canonicalJson(now[k]));
  return seal({ schema: "dsi.regression-report/1", status: bad.length ? "regressed" : criteria.length ? "criteria_changed" : "no_regression", regressions: bad, resolved: base.problems.filter((p) => !now.problems.includes(p)), criteria_changed: criteria, differs });
}
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const now = await snapshot();
  if (process.argv[2] === "--record") console.log(JSON.stringify(now, null, 2));
  else { const r = regressions(JSON.parse(readFileSync(BASE, "utf8")), now); console.log(JSON.stringify(r, null, 2)); process.exitCode = r.status === "no_regression" ? 0 : 1; }
}
