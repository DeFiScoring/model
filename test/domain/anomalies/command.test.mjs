import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { main } from "../../../src/cli/dsi.mjs";
import { dev } from "./support.mjs";

const call = async (...argv) => { let out = "", err = ""; const code = await main(["anomalies", ...argv], { out: (s) => { out += s; }, err: (s) => { err += s; } }); return { code, out, err }; };
test("replaying a tape from a file gives the same events as the built-in scenario", async () => {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-anomalies-"));
  try {
    const file = path.join(dir, "tape.json"), x = dev("outlier_feed");
    writeFileSync(file, JSON.stringify(x));
    const a = await call("replay", file), b = await call("run", "outlier_feed", "--seed", "test-1");
    assert.equal(a.code, 0); assert.equal(a.out, b.out); assert.equal(a.out.trim().split("\n").length, 160);
    writeFileSync(file, JSON.stringify({ ...x, records: [{ ...x.records[0], id: "secret marker" }] }));
    const bad = await call("replay", file);
    assert.equal(bad.code, 2); assert.ok(bad.err.includes("record 0: id") && !bad.err.includes("secret"));
    writeFileSync(file, "{"); assert.equal((await call("replay", file)).code, 2);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
test("bad arguments are refused", async () => {
  for (const argv of [[], ["run"], ["run", "nope"], ["bench", "--events", "5"], ["bench", "x"], ["replay", "/nonexistent"], ["send"], ["run", "quiet", "x"]]) assert.equal((await call(...argv)).code, 2, argv.join(" "));
  assert.ok((await call("families")).out.includes("market_jump"));
});
