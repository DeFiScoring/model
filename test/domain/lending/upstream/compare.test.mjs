import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync, rmSync, readFileSync, existsSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { materialize, compare } from "./compare.mjs";
import { sha256 } from "../../../../src/lib/canonical.mjs";

const child = fileURLToPath(new URL("./child.mjs", import.meta.url));
const script = fileURLToPath(new URL("./compare.mjs", import.meta.url));
function withDir(fn) { const d = mkdtempSync(join(tmpdir(), "dsi-cmp-")); try { return fn(d); } finally { rmSync(d, { recursive: true, force: true }); } }

test("a changed, missing or unknown upstream object blocks the comparison", () => withDir((d) => {
  const repo = join(d, "r"), git = (...a) => execFileSync("git", ["-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", ...a], { encoding: "utf8" }).trim();
  execFileSync("git", ["init", "-q", repo]); writeFileSync(join(repo, "a.js"), "export const a = 1;\n"); git("add", "."); git("commit", "-qm", "x");
  const commit = git("rev-parse", "HEAD"), ok = { commit, files: { "a.js": sha256("export const a = 1;\n") } }, out = (n) => { const p = join(d, n); mkdirSync(p); return p; };
  const good = out("1"); materialize(repo, ok, good); assert.equal(readFileSync(join(good, "a.js"), "utf8"), "export const a = 1;\n");
  assert.throws(() => materialize(repo, { commit, files: { "a.js": sha256("other") } }, out("2")), /^Error: drift: a\.js/);
  assert.throws(() => materialize(repo, { commit, files: { "b.js": "0" } }, out("3")), /missing b\.js/);
  assert.throws(() => materialize(repo, { ...ok, commit: "0".repeat(40) }, out("4")));
}));
test("without a website clone the run says it did not run and exits 2", () => {
  const r = spawnSync(process.execPath, [script], { env: { PATH: process.env.PATH }, encoding: "utf8" }); assert.equal(r.status, 2); assert.match(r.stderr, /not run/);
});
test("upstream code cannot read outside its directory, write, or start a process", () => withDir((d) => {
  const marker = join(d, "written"), secret = join(d, "secret"); writeFileSync(secret, "s"); const mods = join(d, "m");
  for (const p of ["worker/lib/lending", "worker/lib/chain", "test/lib"]) mkdirSync(join(mods, p), { recursive: true });
  const probe = `import fs from "node:fs"; import cp from "node:child_process"; const t=(f)=>{try{f();return "allowed"}catch(e){return e.code}};
    export const sealManifest=(x)=>x; export const replay=()=>({aggregates:{accounts:{read:t(()=>fs.readFileSync(${JSON.stringify(secret)})),write:t(()=>fs.writeFileSync(${JSON.stringify(marker)},"x")),spawn:t(()=>cp.execFileSync("true")),env:Object.keys(process.env).filter((k)=>/TOKEN|SECRET|KEY/.test(k)).length}}});`;
  writeFileSync(join(mods, "worker/lib/lending/aave-replay.js"), probe);
  for (const p of ["worker/lib/position-math.js", "worker/lib/chain/fork-recovery.js", "worker/lib/ingest-contract.js"]) writeFileSync(join(mods, p), "export const positionMeasures = 0;");
  writeFileSync(join(mods, "test/lib/fake-observation-store.mjs"), "export const createFakeObservationStore = 0;");
  const r = spawnSync(process.execPath, ["--permission", `--allow-fs-read=${mods}`, `--allow-fs-read=${child}`, "--no-warnings", child, mods], { input: '[{"kind":"aave","input":{}}]', env: {}, encoding: "utf8" });
  assert.equal(r.status, 0, r.stderr); assert.deepEqual(JSON.parse(r.stdout)[0].ok, { read: "ERR_ACCESS_DENIED", write: "ERR_ACCESS_DENIED", spawn: "ERR_ACCESS_DENIED", env: 0 }); assert.equal(existsSync(marker), false);
}));
test("pinned website modules: every divergence follows a named rule", { skip: process.env.DSI_WEBSITE_REPO ? false : "DSI_WEBSITE_REPO is not set" }, () => {
  const r = compare(process.env.DSI_WEBSITE_REPO, { runs: 400 }); assert.equal(r.unexplained, 0); assert.ok(r.report.fork_recovery.finalized_conflict_reported_as_none > 0, "the known fork finding is still present at this commit");
});
