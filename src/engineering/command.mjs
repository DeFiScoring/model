import { readFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { pretty } from "../lib/canonical.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { anchorFile } from "../orchestration/anchor.mjs";

export const name = "repair";
export const summary = "Failing test to candidate patch, synthetic repositories only: repair --repo DIR --name example/NAME --base REV --test FILE --write SCOPE [--good REV] [--regression FILE] [--test-name NAME]";

const actor = (id, role) => ({ id: `tool.repair-${id}`, role, kind: "tool" });
export async function run(argv, io) {
  const text = { type: "string" };
  const { values: v } = parseArgs({ args: argv, options: { repo: text, name: text, base: text, good: text, test: text, "test-name": text, regression: text, write: { type: "string", multiple: true } } });
  for (const k of ["repo", "name", "base", "test", "write"]) if (!v[k]) fail("usage", "option_required", `--${k}`);
  const [{ TaskStore }, { repair }] = await Promise.all([import("../orchestration/store.mjs"), import("./repair.mjs")]);
  const store = new TaskStore(path.join(storeDir("tasks"), "tasks.sqlite"), { anchor: anchorFile("tasks") });
  try {
    const report = await repair({
      repo: v.repo, name: v.name, base: v.base, good: v.good ?? null, testFile: v.test, testName: v["test-name"] ?? null, regression: v.regression ? readFileSync(v.regression, "utf8") : null,
      scope: { read: v.write, write: v.write, exclude: [] }, budget: { max_steps: 10, max_wall_ms: 900000, max_tokens: 0, max_files: 5, max_changed_lines: 80 }, store, historyDir: storeDir("attempts"), clock: () => new Date().toISOString(),
      actors: { lead: actor("lead", "lead-orchestrator"), writer: actor("writer", "typescript-cloudflare-engineer"), verifier: actor("verifier", "test-simulation-engineer"), security: actor("security", "security-reviewer") },
    });
    io.out(pretty(report));
    return { verified: EXIT.ok, rejected: EXIT.failed, awaiting_human: EXIT.refused }[report.status] ?? EXIT.abstained;
  } finally { store.close(); }
}
