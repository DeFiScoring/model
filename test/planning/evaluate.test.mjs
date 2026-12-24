import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { chooseLimit, evaluate, score } from "../../src/planning/evaluate.mjs";
import { LIMITS } from "../../src/planning/reconcile.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { generate, REPO } from "../../src/planning/synthetic.mjs";
import { issue, repository } from "./support.mjs";

const root = fileURLToPath(new URL("../../", import.meta.url));

test("a replay of 1,640 synthetic records gives sourced, repeatable results", (t) => {
  const g = generate({ seed: 1 }), r = repository(t, g.files, g.commits), facts = readRepository({ clone: r.dir, name: REPO, rev: r.head, history_limit: 5000 });
  const e = evaluate({ generated: g, input: g.input(r.shas), facts });
  assert.equal(e.records.issues + e.records.pulls, 1640);
  assert.deepEqual(e.reproducible, { backlog: true, report: true, plan: true });
  assert.deepEqual([e.citations.unresolved, e.citations.findings_without_source, e.citations.altered_accepted], [0, 0, 0]);
  assert.deepEqual([e.closure.recommended_by_engine, e.closure.wrong_if_closed], [0, 0]);
  assert.deepEqual([e.dependencies.edges.precision, e.dependencies.edges.recall, e.dependencies.broken.recall], [1, 1, 1]);
  assert.equal(e.dependencies.cycles_found_containing_planted, e.dependencies.cycles_planted);
  // Low limits on purpose: reworded duplicates are mostly missed, and the README says so.
  assert.ok(e.duplicates.reported.precision >= 0.9 && e.duplicates.reported.recall_by_level.copy === 1);
});
test("the duplicate limit is the one that development data chooses", () => assert.equal(chooseLimit().min, LIMITS.duplicate));
test("a score without a denominator is null", () => assert.deepEqual([score([], [1]).precision, score([1], []).recall], [null, null]));
test("the generator is repeatable, and seeds differ", () => {
  const a = JSON.stringify(generate({ issues: 50, pulls: 20 })), b = JSON.stringify(generate({ issues: 50, pulls: 20 })), c = JSON.stringify(generate({ seed: 2, issues: 50, pulls: 20 }));
  assert.equal(a, b);
  assert.notEqual(a, c);
});
test("command: report, spec, schedule and changes work offline, and refusals have codes", (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-plan-cli-")), file = path.join(dir, "backlog.json");
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  writeFileSync(file, JSON.stringify({ repo: REPO, observed_at: "2026-06-01T00:00:00.000Z", issues: { items: [issue(1), issue(2)], complete: true }, pulls: { items: [], complete: true } }));
  const run = (...a) => spawnSync(process.execPath, [path.join(root, "src/cli/dsi.mjs"), "plan", ...a], { encoding: "utf8" });
  for (const a of [["report"], ["records"], ["schedule"], ["changes"], ["spec", "--issue", "1", "--kind", "refactor"]]) { const x = run(...a, "--backlog", file); assert.equal(x.status, 0, x.stderr); assert.doesNotThrow(() => JSON.parse(x.stdout)); }
  assert.match(run("report", "--backlog", file, "--markdown").stdout, /^# Backlog report/);
  assert.notEqual(run("publish", "--backlog", file).status, 0);
  assert.notEqual(run("spec", "--issue", "7", "--kind", "refactor", "--backlog", file).status, 0);
  assert.notEqual(run("spec", "--issue", "1", "--backlog", file).status, 0);
});
test("planning code has no network client and no way to write to GitHub", () => {
  const files = execFileSync("ls", [path.join(root, "src/planning")], { encoding: "utf8" }).trim().split("\n").filter((f) => f.endsWith(".mjs"));
  assert.ok(files.length > 10);
  for (const f of files) assert.doesNotMatch(readFileSync(path.join(root, "src/planning", f), "utf8"), /\bfetch\(|node:(?:https?|net|tls)|httpTransport|createClient|["'](?:POST|PATCH|PUT|DELETE)["']/, f);
});
