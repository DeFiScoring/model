import test from "node:test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { main } from "../../src/cli/dsi.mjs";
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

test("the import gate refuses while no approval is recorded", async () => {
  const r = await run("compat", "gate", "tools/intel/contracts/interfaces.v1.json");
  assert.equal(r.code, EXIT.refused);
  assert.match(r.out, /review_missing/);
});
