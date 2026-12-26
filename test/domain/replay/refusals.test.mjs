// Messages end up in logs. A refusal names its reason, never the value that somebody sent.
import test from "node:test";
import assert from "node:assert/strict";
import { createRegister } from "../../../src/domain/assurance/records.mjs";
import { createReplay } from "../../../src/domain/chains/replay.mjs";
import { eventKey } from "../../../src/domain/chains/history.mjs";
import { regimeAt } from "../../../src/domain/chains/profiles.mjs";
import { confirmNetwork } from "../../../src/domain/chains/recovery.mjs";
import { SnapshotError, validateSnapshot } from "../../../src/domain/lending/position.mjs";
import { scaledBalances } from "../../../src/domain/lending/events.mjs";
import { profile } from "../../../src/domain/lending/profiles.mjs";
import { compareStresses } from "../../../src/domain/risk/comparison.mjs";
import { clear } from "../../../src/domain/risk/contagion.mjs";
import { lookThrough } from "../../../src/domain/risk/exposure.mjs";
import { assessStress } from "../../../src/domain/risk/laboratory.mjs";
import { dependencyExposure } from "../../../src/domain/risk/mechanics/dependency.mjs";
import { method } from "../../../src/domain/risk/mechanics/methods.mjs";
import { factorLoss } from "../../../src/domain/risk/mechanics/portfolio.mjs";
import { runScenario, sensitivity } from "../../../src/domain/risk/scenario.mjs";
import { parse } from "../../../src/domain/replay/lib/rational.mjs";

const MARK = "SYNTHETIC-SECRET-7f3a", account = { account_id: MARK, legs: [] };
const CASES = {
  "a network": [() => regimeAt(MARK), MARK], "a network in replay": [() => createReplay({ network: MARK, start: { position: 0, hash: "g" }, maxRewind: 4 })], "a network in recovery": [() => confirmNetwork(MARK, {}, {})], "a network for an event": [() => eventKey(MARK, {})],
  "a record": [() => createRegister().add({ id: MARK, revision: 1, kind: "other" }), MARK],
  "a lending event": [() => scaledBalances([{ kind: MARK }], "aave-v3.7"), undefined],
  "a rounding profile": [() => profile(MARK), MARK], "an account": [() => validateSnapshot({ schema: "dsi-lending-snapshot/1", as_of: "2026-01-01T00:00:00Z", max_price_age_seconds: 60, base_currency: { decimals: 8 }, accounts: [account, account] }), MARK],
  "a stress level": [() => compareStresses(MARK), MARK], "a stress": [() => assessStress(MARK, { points: 3 }), MARK], "a method": [() => method(MARK), MARK], "a scenario method": [() => runScenario({ id: "x", method: MARK, evidence: [], assumptions: [], input: {} }), MARK], "a parameter": [() => sensitivity(() => "0", { [MARK]: ["2", "1", "3"] }), MARK],
  "a cycle of assets": [() => lookThrough([{ holder: "h", asset: MARK, value: "1" }], { [MARK]: [{ underlying: MARK, share: "1" }] }), [MARK, MARK]], "shares above one": [() => lookThrough([{ holder: "h", asset: MARK, value: "1" }], { [MARK]: [{ underlying: "a", share: "2" }] }), MARK],
  "a node without assets": [() => clear({ nodes: [MARK], assets: {}, owes: [] }), MARK], "an obligation": [() => clear({ nodes: ["a", "b"], assets: { a: "1", b: "1" }, owes: [1, 2].map(() => ({ id: MARK, from: "a", to: "b", amount: "1" })) }), MARK],
  "a dependency": [() => dependencyExposure([], [], [MARK]), MARK], "a risk factor": [() => factorLoss([{ id: "p", value: "1", factors: { [MARK]: "1" } }], { a: "0.1" }), MARK], "a number": [() => parse(MARK)],
};
for (const [what, [refused, detail]] of Object.entries(CASES)) test(`the refusal of ${what} does not repeat it`, () => {
  assert.throws(refused, (e) => { assert.ok(!e.message.includes(MARK) && /^[a-z0-9_ ]+$/i.test(e.message), e.message); if (detail) assert.deepEqual(e.detail ?? e.where, detail); return true; });
});
test("a refused account says where, but not in the message", () => { const e = new SnapshotError("duplicate_account", MARK); assert.equal(e.message, "duplicate_account"); });
