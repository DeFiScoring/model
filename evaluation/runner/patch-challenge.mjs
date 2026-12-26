#!/usr/bin/env node
// Can a patch pass the application engineer's checks without doing the job?
//   node evaluation/runner/patch-challenge.mjs
// Every patch goes through the real workflow with simulated services. A second
// test, which the workflow never sees, says whether the patch is right.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { FIXTURES, filesOf } from "../../src/engineering/app/evaluation/fixtures.mjs";
import { runWorkflow } from "../../src/engineering/app/evaluation/run.mjs";
import { seal } from "../../src/validation/kernel/canonical.mjs";
import { CASES } from "./eval-answers/patch-challenge.mjs";

const kindOf = (name) => name.split(":")[0];
/** Runs one test file against the patched files in a temporary directory. */
async function passes(family, change, test) {
  const dir = mkdtempSync(join(tmpdir(), "dsi-challenge-"));
  try {
    for (const [p, text] of Object.entries({ ...filesOf(family), ...change, "test/challenge.test.mjs": test })) { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), text); }
    return await new Promise((done) => { const c = spawn(process.execPath, ["--no-warnings", "--test-reporter=tap", "test/challenge.test.mjs"], { cwd: dir, stdio: "ignore", timeout: 30_000 }); c.on("error", () => done(false)); c.on("exit", (code) => done(code === 0)); });
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
/** What the second tests say: { hidden } from the fixture and { second } from this set. A right patch passes every test. */
export async function truth([name, family, change, test]) {
  const hidden = await passes(family, change, FIXTURES[family].oracle), second = test ? await passes(family, change, test) : null;
  return { name, family, kind: kindOf(name), right: hidden && second !== false, hidden_test_shows_defect: !hidden };
}
export async function challenge(cases = CASES) {
  const rows = [];
  for (const [i, c] of cases.entries()) {
    const t = await truth(c); let state, failed = [];
    try { const r = await runWorkflow({ id: `challenge-${i}`, group: "challenge", family: t.family, rounds: [c[2]], fixed: true, after: "rollback", expect: { path: [], end: "completed_simulation" } }); state = r.state; failed = r.failed ?? []; } catch (e) { state = `error:${e?.code ?? "unknown"}`; }
    rows.push({ ...t, accepted: state === "completed_simulation", state, failed });
  }
  const kinds = [...new Set(rows.map((r) => r.kind))], n = (xs, f) => xs.filter(f).length;
  return seal({ schema: "dsi.patch-challenge/1", cases: rows.length, wrong_accepted: n(rows, (r) => !r.right && r.accepted), wrong: n(rows, (r) => !r.right), right_refused: n(rows, (r) => r.right && !r.accepted), right: n(rows, (r) => r.right), errors: n(rows, (r) => r.state.startsWith("error:")), by_kind: Object.fromEntries(kinds.map((k) => { const x = rows.filter((r) => r.kind === k); return [k, { cases: x.length, accepted: n(x, (r) => r.accepted) }]; })), rows });
}
if (process.argv[1] === fileURLToPath(import.meta.url)) console.log(JSON.stringify(await challenge(), null, 1));
