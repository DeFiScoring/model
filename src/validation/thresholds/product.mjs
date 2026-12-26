#!/usr/bin/env node
// Runs the threshold checks on the product's own code at one website commit.
//   node src/validation/thresholds/product.mjs WEBSITE_CLONE [COMMIT]
// The code comes from Git objects, goes to a temporary directory and runs in a
// child process without network or write access. Nothing is copied into this repository.
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { digest, seal, sha256Hex } from "../kernel/canonical.mjs";
import { rng } from "../kernel/prng.mjs";
import { baseScores, coverages, pillarTies, scoresNear80, thresholdCounts } from "./check.mjs";

export const PIN = Object.freeze({ commit: "7c638794f5a8fa9101e690931517721b9c13602c", files: { "worker/lib/score.js": "a8a0a309a2f0a4895872e42f832bd2deac75f98577f1e103f92fb26d1e6dc92e", "worker/lib/concentration.js": null } });
const SELF = fileURLToPath(import.meta.url), ROOT = fileURLToPath(new URL("../../..", import.meta.url)), FILES = Object.keys(PIN.files);

async function child(dir) {
  globalThis.fetch = async () => new Response("unavailable", { status: 503 });
  const at = (f) => import(pathToFileURL(join(dir, f)).href), score = await at("worker/lib/score.js"), conc = await at("worker/lib/concentration.js");
  // The product computes the base score inline, so its expression is repeated here. The end-to-end cases below run the original.
  const inline = (lr, ph, lp, gv, ag) => Math.round(300 + ((0.35 * lr + 0.25 * ph + 0.15 * lp + 0.1 * gv + 0.15 * ag) / 100) * 550);
  // Round amounts, and amounts with cents: the two behave differently in binary.
  const r = rng("thresholds/totals"), totals = [...Array.from({ length: 1000 }, (_, i) => (i + 1) * 10_000), ...Array.from({ length: 4000 }, () => r.int(250, 500_000) * 20)];
  return {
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
    return seal({ schema: "dsi.threshold-check/1", status: "completed", commit, files, same_score_code_as_pin: files["worker/lib/score.js"] === PIN.files["worker/lib/score.js"], results, results_digest: digest(results) });
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

if (process.argv[1] === SELF) {
  if (process.argv[2] === "--child") console.log(JSON.stringify(await child(process.argv[3])));
  else if (!process.argv[2]) { console.error("usage: product.mjs WEBSITE_CLONE [COMMIT]"); process.exitCode = 2; }
  else { const r = checkProduct(process.argv[2], process.argv[3]); console.log(JSON.stringify(r, null, 1)); process.exitCode = r.status === "completed" ? 0 : 1; }
}
