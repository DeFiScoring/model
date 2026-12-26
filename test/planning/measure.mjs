// Time and peak memory of the planner: node test/planning/measure.mjs [RECORDS] [RUNS] [OTHER_CHECKOUT]
// Each sample is a new process. With OTHER_CHECKOUT, for example a worktree of an older revision, both take turns.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { availableParallelism, tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { digest } from "../../src/lib/canonical.mjs";
import { summary } from "../support/measure.mjs";

const here = fileURLToPath(new URL("../../", import.meta.url));
/** What every revision reports. Later ones add the time of reading and `missing_named_part`, and have another digest for that reason. */
const common = ({ inputs: { read_at: _r, ...inputs }, counts: { missing_named_part: _m, ...counts }, ...report }) => digest({ ...report, inputs, counts, findings: report.findings.filter((f) => f.kind !== "missing_named_part") });
async function sample(root, records) {
  const load = (n) => import(pathToFileURL(path.join(root, "src/planning", `${n}.mjs`)));
  const [{ generate, buildRepository, REPO }, { normalize }, { reconcile }, { readRepository }, { schedule, backlogItems }] = await Promise.all(["synthetic", "records", "reconcile", "repository", "schedule"].map(load));
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-plan-measure-")), ms = {};
  try {
    const pulls = Math.round(records * 0.39), g = generate({ seed: 11, issues: records - pulls, pulls }), built = buildRepository(dir, g), input = g.input(built.shas);
    const time = (k, f) => { const t = performance.now(), r = f(); ms[k] = performance.now() - t; return r; };
    const facts = readRepository({ clone: dir, name: REPO, rev: built.head, history_limit: 20000 }), snapshot = time("normalize", () => normalize(input).snapshot), report = time("reconcile", () => reconcile(snapshot, facts)), b = backlogItems(snapshot), plan = time("schedule", () => schedule(b.items, { external: b.external }));
    return { ms, digests: [common(report.report), plan.digest], mib: process.resourceUsage().maxRSS / 1024 };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
if (process.argv[2] === "--sample") console.log(JSON.stringify(await sample(process.argv[3], Number(process.argv[4]))));
else {
  const [records = 1640, runs = 5, other] = process.argv.slice(2), sizes = [Number(records), Number(records) * 2], roots = { this: here, ...(other ? { other: path.resolve(other) } : {}) }, seen = {}, out = {}, digests = {};
  assert.ok([Number(runs), ...sizes].every((n) => Number.isSafeInteger(n) && n > 0));
  for (let i = 0; i < Number(runs); i++) for (const n of sizes) for (const [name, root] of Object.entries(roots)) {
    const r = JSON.parse(execFileSync(process.execPath, ["--no-warnings", fileURLToPath(import.meta.url), "--sample", root, String(n)], { encoding: "utf8" }));
    // Every run and both checkouts must agree, or the times say nothing.
    assert.deepEqual(r.digests, (digests[n] ??= r.digests));
    for (const [k, v] of Object.entries({ ...r.ms, "peak MiB": r.mib })) ((((seen[name] ??= {})[k] ??= {})[n]) ??= []).push(v);
  }
  for (const [name, m] of Object.entries(seen)) out[name] = Object.fromEntries(Object.entries(m).map(([k, s]) => [k, Object.fromEntries(Object.entries(s).map(([n, v]) => [n, summary(v)]))]));
  console.log(JSON.stringify({ sizes, runs: Number(runs), node: process.versions.node, processors: availableParallelism(), same_results: true, results: out }, null, 2));
}
