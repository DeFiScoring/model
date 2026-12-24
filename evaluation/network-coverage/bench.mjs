// Time and peak memory for generated snapshots, each size in its own process.
//
//   [DSI_WEBSITE_REPO=DIR] node evaluation/network-coverage/bench.mjs [SIZE...]
//
// Timings describe the machine that ran them. The digests must not change.
import { cpus } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { coverage } from "./coverage.mjs";
import { QUERY, snapshot } from "./generate.mjs";
import { LOCK, toCsv, withUpstream } from "./upstream/compare.mjs";
import { runLimited } from "./upstream/launch.mjs";

const self = fileURLToPath(import.meta.url), ROOT = fileURLToPath(new URL("../..", import.meta.url)), REPEATS = 7;
async function child(what, size, dir) {
  const s = snapshot(`bench:${size}`, size), csv = what === "reference" ? null : toCsv(s);
  const decision = { overrides: {}, family_by_home_chain: {}, supported_evm_home_chains: ["ethereum"], scenarios: [{ id: "a", adds: [] }, { id: "b", any_evm: true, adds: [] }, { id: "c", any_evm: true, adds: ["utxo"] }, { id: "d", any_evm: true, adds: ["solana"] }] };
  const run = what === "reference" ? () => coverage(s, QUERY) : ((m) => () => m.run(csv, decision))(await import(pathToFileURL(join(dir, LOCK.file)).href));
  const before = process.resourceUsage().maxRSS, times = []; let out;
  for (let i = 0; i < REPEATS; i++) { const t = performance.now(); out = run(); times.push(performance.now() - t); }
  times.sort((a, b) => a - b);
  console.log(JSON.stringify({ what, rows: size, median_ms: Number(times[3].toFixed(1)), slowest_ms: Number(times[6].toFixed(1)), peak_mb: Math.round(process.resourceUsage().maxRSS / 1024), before_mb: Math.round(before / 1024), native_shares: (what === "reference" ? out.cohorts.native : out.native_assets).scenarios.slice(1).map((x) => x.share?.decimal ?? x.cap_share.toFixed(12)), ...(out.digest ? { digest: out.digest } : {}) }));
}
const [mode, ...rest] = process.argv.slice(2);
if (mode === "--child") await child(rest[0], Number(rest[1]), rest[2]);
else {
  const sizes = (mode ? [mode, ...rest] : ["10000", "20000"]).map(Number), repo = process.env.DSI_WEBSITE_REPO, results = [];
  const go = (what, size, dir = "") => { results.push(runLimited(self, ["--child", what, String(size), dir], { read: [ROOT, ...(dir ? [dir] : [])] })); };
  for (const n of sizes) { go("reference", n); if (repo) for (const name of Object.keys(LOCK.revisions)) withUpstream(repo, name, (dir) => go(name, n, dir)); }
  console.log(JSON.stringify({ schema: "dsi.coverage-bench/1", node: process.version, cpu: cpus()[0].model, repeats: REPEATS, results }, null, 2));
}
