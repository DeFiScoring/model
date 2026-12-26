#!/usr/bin/env node
// Runs the threshold checks on the product's own code at one website commit.
//   node src/validation/thresholds/product.mjs WEBSITE_CLONE [COMMIT]
//   node src/validation/thresholds/product.mjs WEBSITE_CLONE --changed-since COMMIT
// The code comes from Git objects, goes to a temporary directory and runs in a
// child process without write access, with fetch answered locally. That is no sandbox:
// name only commits of the website that you trust. Nothing is copied into this repository.
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { digest, seal, sha256Hex } from "../kernel/canonical.mjs";
import { rng } from "../kernel/prng.mjs";
import { baseScores, coverages, pillarTies, scoresNear80, thresholdCounts } from "./check.mjs";
import { changedUnderOneVersion, minimalTies, runScenarios, versionMigrations } from "./scenarios.mjs";

export const PIN = Object.freeze({ commit: "fe8ebacdc4711d25e405d65d59e47bca9daf757d", files: { "worker/lib/score.js": "f16c475f47e4ed96b15d76727d57f292e46e05ce8b2c55457c646400ef817940", "worker/lib/concentration.js": "479d4270bc74cef670d9880bf41a9890ef6d825e5757ffe900c4b30f83442d1e" } });
const SELF = fileURLToPath(import.meta.url), ROOT = fileURLToPath(new URL("../../..", import.meta.url)), FILES = Object.keys(PIN.files);

async function child(dir) {
  globalThis.fetch = async () => new Response("unavailable", { status: 503 });
  const at = (f) => import(pathToFileURL(join(dir, f)).href), score = await at("worker/lib/score.js"), conc = await at("worker/lib/concentration.js");
  // The product computes the base score inline, so its expression is repeated here. The end-to-end cases below run the original.
  const inline = (lr, ph, lp, gv, ag) => Math.round(300 + ((0.35 * lr + 0.25 * ph + 0.15 * lp + 0.1 * gv + 0.15 * ag) / 100) * 550);
  // Round amounts, and amounts with cents: the two behave differently in binary.
  const r = rng("thresholds/totals"), totals = [...Array.from({ length: 1000 }, (_, i) => (i + 1) * 10_000), ...Array.from({ length: 4000 }, () => r.int(250, 500_000) * 20)];
  const scenarios = await runScenarios(score);
  return {
    scenarios, version_migrations: versionMigrations(scenarios), minimal_ties: minimalTies(score, { max_cents: 1_000_000 }),
    pillar_bands: pillarTies(score, { max_cents: 10_000_000 }), base_score: baseScores(inline), coverage: coverages(score),
    versions: [await scoresNear80(score, "2026.11", { totals }), await scoresNear80(score, "2026.12", { totals })],
    very_large: await scoresNear80(score, "2026.12", { totals: [1e10, 1e11, 1e12, 1e13] }),
    threshold_count: thresholdCounts(conc.thresholdCount, { seed: "thresholds/1", n: 5000 }),
  };
}

export function checkProduct(repo, commit = PIN.commit) {
  if (!/^[0-9a-f]{40}$/.test(commit)) return { status: "refused", reason: "commit_not_full" };
  const git = (args, options) => execFileSync("git", ["-C", repo, ...args], { maxBuffer: 1 << 28, stdio: ["ignore", "pipe", "ignore"], ...options });
  const dir = realpathSync(mkdtempSync(join(tmpdir(), "dsi-thresholds-")));
  try {
    const files = Object.fromEntries(FILES.map((f) => [f, sha256Hex(git(["show", `${commit}:${f}`]))]));
    execFileSync("tar", ["-x", "-C", dir], { input: git(["archive", commit, "worker", "package.json"]) });
    const r = spawnSync(process.execPath, ["--permission", `--allow-fs-read=${dir}/*`, `--allow-fs-read=${ROOT}/*`, "--no-warnings", SELF, "--child", dir], { encoding: "utf8", env: { TZ: "UTC" }, timeout: 120_000, maxBuffer: 1 << 26 });
    if (r.status !== 0) return { status: "refused", reason: "product_did_not_run", detail: (/^\w*Error.*$/m.exec(r.stderr)?.[0] ?? "").slice(0, 200) };
    const results = JSON.parse(r.stdout);
    return seal({ schema: "dsi.threshold-check/1", status: "completed", commit, files, same_score_code_as_pin: files["worker/lib/score.js"] === PIN.files["worker/lib/score.js"], same_code_as_pin: FILES.every((f) => files[f] === PIN.files[f]), results, results_digest: digest(results) });
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

/** Did the behaviour of a named model version change between two commits? */
export function compareCommits(repo, before, after = PIN.commit) {
  if (typeof before !== "string") return { status: "refused", reason: "commit_not_full" };
  let a, b; try { [a, b] = [before, after].map((c) => checkProduct(repo, c)); } catch { return { status: "refused", reason: "commit_not_readable" }; }
  if (a.status !== "completed" || b.status !== "completed") return { status: "refused", reason: a.reason ?? b.reason };
  const changed = changedUnderOneVersion(a.results.scenarios, b.results.scenarios);
  return seal({ schema: "dsi.version-behaviour/1", status: changed.length ? "changed_under_one_version" : "no_change_shown", before, after, changed, results: [a.results_digest, b.results_digest] });
}

if (process.argv[1] === SELF) {
  if (process.argv[2] === "--child") console.log(JSON.stringify(await child(process.argv[3])));
  else if (!process.argv[2]) { console.error("usage: product.mjs WEBSITE_CLONE [COMMIT]"); process.exitCode = 2; }
  else if (process.argv[3] === "--changed-since") { const r = compareCommits(process.argv[2], process.argv[4]); console.log(JSON.stringify(r, null, 1)); process.exitCode = r.status === "no_change_shown" ? 0 : 1; }
  else { const r = checkProduct(process.argv[2], process.argv[3]); console.log(JSON.stringify(r, null, 1)); process.exitCode = r.status === "completed" ? 0 : 1; }
}
