import test from "node:test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { loadCommands, main, similar } from "../../src/cli/dsi.mjs";
import { EXIT } from "../../src/lib/errors.mjs";
import { tempDir } from "../support/repo.mjs";
import { samples } from "../support/samples.mjs";

async function run(...argv) {
  let out = "";
  let err = "";
  const code = await main(argv, { out: (s) => { out += s; }, err: (s) => { err += s; } });
  return { code, out, err };
}

test("lists commands and separates usage errors from results", async (t) => {
  const help = await run("help");
  assert.equal(help.code, EXIT.ok);
  for (const name of ["contract", "compat", "ownership"]) assert.match(help.out, new RegExp(`\\b${name}\\b`));
  assert.equal((await run()).code, EXIT.usage);
  assert.equal((await run("nope")).code, EXIT.usage);
  assert.equal((await run("compat", "--nope")).code, EXIT.usage);
  const dir = tempDir(t);
  const file = path.join(dir, "t.json");
  writeFileSync(file, JSON.stringify(samples.task));
  assert.equal((await run("contract", "task", file)).code, EXIT.ok);
  assert.equal((await run("contract", "receipt", file)).code, EXIT.failed);
  assert.equal((await run("contract", "task", path.join(dir, "none"))).code, EXIT.usage);
});

test("help explains one command, and a mistyped name gets a hint", async () => {
  for (const args of [["help", "tasks"], ["tasks", "--help"]]) { const r = await run(...args); assert.equal(r.code, EXIT.ok); assert.match(r.out, /^dsi tasks\n/); assert.equal(r.err, ""); }
  for (const c of (await loadCommands()).keys()) assert.equal((await run("help", c)).code, EXIT.ok, c);
  for (const args of [["taks"], ["help", "taks"]]) { const r = await run(...args); assert.equal(r.code, EXIT.usage); assert.match(r.err, /did you mean: tasks\n/); assert.equal(r.out, ""); }
  assert.doesNotMatch((await run("zzzzzz")).err, /did you mean/);
  assert.deepEqual(similar("rep", ["repair", "plan", "ask"]), ["repair"]);
  assert.deepEqual([similar("a", ["ask"]), similar("x".repeat(9000), ["ask"]), similar("add", ["ask"])], [[], [], []]);
});

test("the import gate refuses while no approval is recorded", async () => {
  const r = await run("compat", "gate", "tools/intel/contracts/interfaces.v1.json");
  assert.equal(r.code, EXIT.refused);
  assert.match(r.out, /review_missing/);
});
