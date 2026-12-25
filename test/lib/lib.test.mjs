import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, statSync, symlinkSync } from "node:fs";
import path from "node:path";
import { canonical, digest, pretty } from "../../src/lib/canonical.mjs";
import { DsiError, EXIT } from "../../src/lib/errors.mjs";
import { stateRoot, storeDir } from "../../src/lib/state-dir.mjs";
import { tempDir } from "../support/repo.mjs";

test("canonical JSON ignores key order and refuses values that JSON would lose", () => {
  assert.equal(canonical({ b: [1, null, "é"], a: true }), '{"a":true,"b":[1,null,"é"]}');
  assert.equal(digest({ a: 1, b: 2 }), digest({ b: 2, a: 1 }));
  assert.deepEqual(JSON.parse(pretty({ b: 1, a: { d: 1, c: 2 } })), { a: { c: 2, d: 1 }, b: 1 });
  for (const v of [undefined, NaN, Infinity, { a: undefined }, [undefined], new Array(1), new Date(0), 1n, () => 1]) assert.throws(() => canonical(v), TypeError);
});

test("exit codes are distinct and errors carry them", () => {
  assert.equal(new Set(Object.values(EXIT)).size, Object.keys(EXIT).length);
  assert.equal(new DsiError("drift", "x").exit, 4);
  assert.throws(() => new DsiError("nope", "x"), TypeError);
});

test("private state never resolves inside a checkout, even through a link", (t) => {
  const dir = tempDir(t);
  mkdirSync(path.join(dir, "repo/.git"), { recursive: true });
  symlinkSync(path.join(dir, "repo"), path.join(dir, "link"));
  assert.throws(() => stateRoot({ DSI_HOME: path.join(dir, "repo/state") }), { code: "state_dir_inside_checkout" });
  assert.throws(() => stateRoot({ DSI_HOME: path.join(dir, "link/new/state") }), { code: "state_dir_inside_checkout" });
  assert.throws(() => storeDir("blind", { DSI_HOME: path.join(dir, "ok") }), { code: "unknown_store" });
  for (const name of ["authority", "runner"]) assert.equal(statSync(storeDir(name, { DSI_HOME: path.join(dir, "ok") })).mode & 0o777, 0o700);
  assert.equal(statSync(storeDir("tasks", { DSI_HOME: path.join(dir, "ok") })).mode & 0o777, 0o700);
});

test("tests cannot open a network connection", async () => {
  await assert.rejects(fetch("https://example.invalid"), { code: "DSI_NETWORK_BLOCKED" });
  const { connect } = await import("node:net");
  assert.throws(() => connect(9, "127.0.0.1"), { code: "DSI_NETWORK_BLOCKED" });
});
