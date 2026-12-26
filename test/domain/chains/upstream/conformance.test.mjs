import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { conformance } from "./conformance.mjs";

const script = fileURLToPath(new URL("./conformance.mjs", import.meta.url)), repo = process.env.DSI_WEBSITE_REPO, only = { skip: repo ? false : "DSI_WEBSITE_REPO is not set" };
test("without a website clone the run says that it did not happen", () => { const r = spawnSync(process.execPath, [script], { env: { PATH: process.env.PATH }, encoding: "utf8" }); assert.equal(r.status, 2); assert.match(r.stderr, /not run/); });
test("the website's adapter checks pass before and after a fork, a restart and a filled gap", only, () => {
  const r = conformance(repo), answers = (n, stage) => r.stages.find((s) => s.network === n && s.stage === stage).answers; assert.deepEqual(r.failed, []); assert.equal(r.checks, 3 * 5 * 17 + 5 * 13);
  for (const n of ["ethereum", "solana", "base", "bitcoin"]) { assert.equal(answers(n, "orphans")["a4 by hash"], "unavailable:orphaned"); assert.equal(answers(n, "orphans")["b4 by hash"], "ok"); assert.equal(answers(n, "missing logs")["logs over the hole"], "unavailable:logs_incomplete"); assert.match(answers(n, "missing header")["logs over the hole"], /^unavailable:/); }
  for (const n of ["ethereum", "solana", "base"]) { assert.equal(answers(n, "missing header").head, "unavailable:head_unresolved"); assert.ok(Object.values(answers(n, "finalized conflict")).every((a) => a === "unavailable:halted:finalized_conflict")); } assert.equal(answers("bitcoin", "orphans").finalized, "unsupported:no_protocol_finality");
});
test("a changed website file stops the run", only, () => { const lock = JSON.parse(readFileSync(new URL("./upstream-lock.json", import.meta.url), "utf8")); assert.throws(() => conformance(repo, { ...lock, files: { ...lock.files, "test/chain-conformance.mjs": "0".repeat(64) } }), /drift/); });
