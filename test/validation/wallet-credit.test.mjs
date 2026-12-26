import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { referenceScore } from "../../src/validation/wallet-credit-reference.mjs";
import { atTie, compareUpstream, sampleFacts } from "../../src/validation/upstream.mjs";

const NONE = { lending: null, portfolio: null, liquidity: null, votes: null, age: null };
test("published behaviour of 2026.11 at its boundaries, worked out by hand", () => {
  const s = (f) => { const r = referenceScore({ ...NONE, ...f }); return [r.score, r.grade]; };
  const hf = (v) => ({ lending: { lowest_health_factor: v, has_debt: true } });
  // One observed pillar; the other four count as a neutral 50. 300 + (0.35·v + 0.65·50)/100·550.
  assert.deepEqual(s(hf("0.9999")), ["329", "poor"]);      // 478.75 → 479, −150
  assert.deepEqual(s(hf("1")), ["517", "poor"]);            // 517.25
  assert.deepEqual(s(hf("2")), ["642", "fair"]);            // 642.375 → 642, no bonus at exactly 2
  assert.deepEqual(s(hf("2.0001")), ["692", "good"]);       // +50
  const p = (total_usd, top_position_usd, active_chains = 1) => ({ portfolio: { total_usd, top_position_usd, active_chains, tokens: 1 } });
  assert.deepEqual(referenceScore({ ...NONE, ...p("10000", "8000") }).adjustments, []);
  assert.deepEqual(referenceScore({ ...NONE, ...p("10000", "8004") }).adjustments, []);   // 80.04% rounds to 0.800
  assert.deepEqual(referenceScore({ ...NONE, ...p("10000", "8010") }).adjustments, ["over_concentrated"]);
});
test("no observation, a remembered age alone, or an empty wallet has no score", () => {
  assert.equal(referenceScore(NONE).state, "unscored");
  assert.equal(referenceScore({ ...NONE, age: { days: 900, remembered: true } }).state, "unscored");
  assert.equal(referenceScore({ ...NONE, votes: 0, age: { days: null, remembered: false } }).state, "unscored");
  const unpriced = (tokens) => referenceScore({ ...NONE, votes: 0, portfolio: { total_usd: "0", top_position_usd: null, active_chains: 3, tokens } });
  assert.deepEqual([unpriced(3).score, unpriced(3).grade, unpriced(3).adjustments, unpriced(0).state], ["564", "poor", [], "unscored"]); // tokens without a price still show use
  assert.equal(referenceScore({ ...NONE, votes: 1 }).coverage, "1/10");
});
test("the sample reaches exact ties and every kind of missing input", () => {
  const f = sampleFacts("s", 3000);
  assert.ok(f.some(atTie)); for (const k of Object.keys(NONE)) assert.ok(f.some((x) => x[k] === null) && f.some((x) => x[k] !== null), k);
  assert.ok(f.some((x) => x.portfolio?.total_usd === "0" && x.portfolio.tokens > 0) && f.some((x) => x.portfolio?.tokens && x.portfolio.top_position_usd === null) && f.some((x) => x.age?.days === null) && f.some((x) => x.age?.days !== null && x.age?.remembered === false));
});
test("a clone without the pinned commit is refused", async () => {
  for (const x of [tmpdir(), join(tmpdir(), "no-such-clone")]) assert.deepEqual(await compareUpstream(x, { n: 5 }), { status: "refused", reason: "commit_not_readable" });
});
// Opt-in: DSI_WEBSITE_CHECKOUT names a local website clone that has the pinned commit.
const root = process.env.DSI_WEBSITE_CHECKOUT;
test("the authoritative implementation differs from exact arithmetic only at exact share ties", { skip: root && existsSync(root) ? false : "set DSI_WEBSITE_CHECKOUT to run" }, async () => {
  const r = await compareUpstream(root, { n: 5000 });
  assert.equal(r.status, "agrees_except_exact_ties", JSON.stringify(r.examples)); assert.ok(r.states.unscored > 0);
  assert.equal((await compareUpstream(root, { n: 0 })).status, "refused");
});
test("files changed in the working tree of the clone are never run", { skip: root && existsSync(root) ? false : "set DSI_WEBSITE_CHECKOUT to run" }, async () => {
  const dir = mkdtempSync(join(tmpdir(), "dsi-clone-"));
  try {
    execFileSync("git", ["clone", "-q", "--shared", root, dir], { stdio: "ignore" });
    for (const f of ["score.js", "concentration.js"]) writeFileSync(join(dir, "worker/lib", f), "throw new Error('changed code ran');");
    assert.equal((await compareUpstream(dir, { n: 200 })).status.startsWith("agrees"), true);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
