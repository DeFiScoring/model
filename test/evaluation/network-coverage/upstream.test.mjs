import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DEFECTS, compare, exactDouble } from "../../../evaluation/network-coverage/upstream/compare.mjs";
import { runLimited } from "../../../evaluation/network-coverage/upstream/launch.mjs";

test("doubles are read exactly", () => { assert.deepEqual(exactDouble(0.75), [3n, 4n]); assert.deepEqual(exactDouble(0), [0n, 1n]); const [n, d] = exactDouble(0.1); assert.ok(n * 10n !== d); });

test("pinned code cannot connect, write, start a process, read elsewhere or see the environment", () => {
  const dir = mkdtempSync(join(tmpdir(), "dsi-limits-")), script = join(dir, "probe.mjs");
  writeFileSync(script, `
    const attempt = async (f) => { try { await f(); return "allowed"; } catch (e) { return e.code ?? e.message; } };
    const [fs, net, cp, http] = await Promise.all(["node:fs", "node:net", "node:child_process", "node:http"].map((m) => import(m)));
    console.log(JSON.stringify({ tcp: await attempt(() => net.connect(9, "127.0.0.1")), http: await attempt(() => http.get("http://127.0.0.1:9")), fetch: await attempt(() => fetch("http://127.0.0.1:9")),
      write: await attempt(() => fs.writeFileSync(${JSON.stringify(join(dir, "out"))}, "x")), start: await attempt(() => cp.spawnSync("true")), read: await attempt(() => fs.readFileSync("/etc/hostname")), env: Object.keys(process.env).length }));`);
  try { assert.deepEqual(runLimited(script, []), { tcp: "DSI_NETWORK_BLOCKED", http: "DSI_NETWORK_BLOCKED", fetch: "DSI_NETWORK_BLOCKED", write: "ERR_ACCESS_DENIED", start: "ERR_ACCESS_DENIED", read: "ERR_ACCESS_DENIED", env: 0 }); } finally { rmSync(dir, { recursive: true, force: true }); }
});

test("the website calculator before and after PR 1582", { skip: !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website clone that has both locked commits" }, () => {
  const r = compare(process.env.DSI_WEBSITE_REPO, { runs: 400 }), { base, pr1582, main } = r.upstream;
  assert.equal(base.disagree + pr1582.disagree, 0); assert.ok(base.agree > 300 && base.agree === pr1582.agree); assert.equal(pr1582.only_reference_declines, 0);
  // Every problem that issue 46 names is reproduced on the base and stopped by the change.
  assert.equal(base.defects.negative_cap, "share 2.5"); assert.equal(base.defects.blank_cap, "share 1"); assert.equal(base.defects.repeated_asset, "share 0.769231");
  const open = DEFECTS.map((d) => d.id).filter((id) => pr1582.defects[id] !== "refused");
  assert.deepEqual(open, ["same_asset_other_case", "misspelled_class", "unknown_home_other_case", "network_with_two_families", "bad_retrieval_time", "rank_contradicts_cap"]);
  assert.equal(main.disagree, 0); assert.equal(main.agree, base.agree); assert.deepEqual(DEFECTS.map((d) => d.id).filter((id) => main.defects[id] !== "refused"), ["network_with_two_families", "rank_contradicts_cap"], "what current main still accepts");
  for (const d of DEFECTS) assert.match(r.reference.defects[d.id], /^(refused|withheld|rank_conflict)/, d.id);
});
