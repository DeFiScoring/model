import test from "node:test";
import assert from "node:assert/strict";
import { digest } from "../../../src/validation/kernel/canonical.mjs";
import { rng } from "../../../src/validation/kernel/prng.mjs";
import { IDENTITIES, agentDrift, fisherWorse, mixChange, rankWorse } from "../../../src/validation/monitoring/agent-drift.mjs";

const parts = (over = {}) => ({ ...Object.fromEntries(IDENTITIES.map((k) => [k, digest(k)])), ...over });
/** Invented observations with known rates. */
function rows(seed, n, o = {}) {
  const r = rng(seed), p = { fail: 0.03, cite: 0.03, refuse: 0.1, unsupported: 0.03, latency: 1, memory: 1, kinds: ["a", "a", "b", "c"], ...o }, hit = (x) => r.unit() < x;
  return Array.from({ length: n }, () => { const provider_ok = !hit(p.fail), answered = provider_ok ? !hit(p.refuse) : null; return { kind: r.pick(p.kinds), provider_ok, answered, supported: answered ? !hit(p.unsupported) : null, citations_ok: answered ? !hit(p.cite) : null, latency_ms: p.latency * (200 + 400 * r.unit() ** 3), peak_bytes: Math.round(p.memory * (1e9 + 1e8 * r.unit())), tokens: r.int(200, 900), cost_usd: 0 }; });
}
const run = (over, seed = "x", n = 400, serving = parts()) => agentDrift({ evaluated: parts(), serving, reference: rows(`ref:${seed}`, n), recent: rows(`new:${seed}`, n, over) });
const names = (d) => d.events.map((e) => `${e.part}:${e.change}`);

test("tests against hand-worked values", () => {
  assert.ok(Math.abs(fisherWorse(1, 10, 8, 10) - 0.0027) < 0.0001); assert.equal(fisherWorse(0, 5, 0, 5), 1); assert.ok(Math.abs(fisherWorse(0, 3, 3, 3) - 0.05) < 1e-9);
  assert.equal(rankWorse([1, 1, 1], [1, 1, 1]), 1); assert.ok(rankWorse([1, 2, 3, 4, 5, 6, 7, 8], [11, 12, 13, 14, 15, 16, 17, 18]) < 0.001); assert.ok(rankWorse([11, 12, 13, 14, 15], [1, 2, 3, 4, 5]) > 0.98);
  const ab = (a, b) => [...Array(a).fill("a"), ...Array(b).fill("b")]; assert.ok(Math.abs(mixChange(ab(50, 50), ab(70, 30)).p - 0.0039) < 0.0006); assert.equal(mixChange(ab(5, 5), ab(5, 5)).p, 1);
});
test("any changed or unknown part asks for a new qualification, with perfect behaviour too", () => {
  assert.equal(run({}).status, "no_change_shown");
  for (const k of IDENTITIES) { const c = run({}, "x", 400, parts({ [k]: digest("other") })); assert.equal(c.status, "requalify"); assert.deepEqual(names(c), [`${k}:changed`]); assert.deepEqual(names(run({}, "x", 400, parts({ [k]: undefined }))), [`${k}:unknown`]); }
});
test("each injected fault is found and named, and only that one", () => {
  for (const [over, name] of [[{ fail: 0.2 }, "provider_failure:worse"], [{ cite: 0.18 }, "citation_broken:worse"], [{ refuse: 0.35 }, "refusal:worse"], [{ unsupported: 0.18 }, "unsupported_answer:worse"], [{ latency: 1.8 }, "latency_ms:worse"], [{ memory: 1.5 }, "peak_bytes:worse"], [{ kinds: ["b", "c", "c", "c"] }, "task_mix:changed"], [{ kinds: ["a", "a", "b", "z"] }, "task_mix:new_kind"]]) { const d = run(over); assert.deepEqual(names(d), [name], name); assert.equal(d.status, "investigate"); }
});
test("an improvement and a change below the margin are not alerts", () => {
  assert.deepEqual(names(run({ refuse: 0.0, latency: 0.5, memory: 0.7 })), []);
  const d = agentDrift({ evaluated: parts(), serving: parts(), reference: rows("a", 3000), recent: rows("b", 3000, { memory: 1.1 }) }); assert.deepEqual(names(d), []); assert.ok(d.tests.find((t) => t.name === "peak_bytes").p < 1e-6, "certain, but too small to matter");
});
test("missing observations and small windows are said, never read as good", () => {
  const recent = rows("n", 400).map((r, i) => (i % 4 ? r : { ...r, citations_ok: null })); const d = agentDrift({ evaluated: parts(), serving: parts(), reference: rows("r", 400), recent }); assert.deepEqual(names(d), ["citation_broken:not_observed"]);
  const blind = agentDrift({ evaluated: parts(), serving: parts(), reference: rows("r", 400), recent: rows("n", 400).map((r) => ({ ...r, peak_bytes: null })) }); assert.deepEqual(names(blind), ["peak_bytes:not_observed"]);
  assert.equal(run({ fail: 0.5 }, "s", 30).status, "not_enough_data"); assert.equal(agentDrift({ evaluated: parts(), serving: parts(), reference: [], recent: [] }).status, "not_enough_data"); assert.throws(() => run({}) && agentDrift({ evaluated: parts(), serving: parts(), reference: [], recent: [], min_rows: 3 }));
});
test("false alarms stay near the stated level, and the stated detectable rate is detected", () => {
  let alarms = 0; for (let i = 0; i < 400; i++) alarms += run({}, `quiet${i}`, 200).events.length > 0; assert.ok(alarms <= 10, `${alarms} of 400 quiet checks`); // 1% stated
  const at = run({}, "power", 300).tests.find((t) => t.name === "provider_failure").detectable; assert.ok(at > 0.05 && at < 0.3, String(at));
  let found = 0; for (let i = 0; i < 100; i++) found += names(agentDrift({ evaluated: parts(), serving: parts(), reference: rows(`p:${i}`, 300), recent: rows(`q:${i}`, 300, { fail: at }) })).includes("provider_failure:worse"); assert.ok(found >= 85, `${found} of 100 at a true rate of ${at}`);
});
test("medians, the difference of rates and each window's size are exact", () => {
  const make = (n, bad, ms) => Array.from({ length: n }, (_, i) => ({ kind: "a", provider_ok: i >= bad, answered: true, supported: true, citations_ok: true, latency_ms: ms[i % ms.length], peak_bytes: 1, tokens: 1, cost_usd: 0 })), go = (a, b) => agentDrift({ evaluated: parts(), serving: parts(), reference: a, recent: b }), of = (d, n) => d.tests.find((t) => t.name === n);
  assert.deepEqual(of(go(make(100, 0, [10, 20]), make(100, 0, [10, 30])), "latency_ms").median, [15, 20]);
  // From 50% to 51.5%: certain with 20,000 rows, and still below the margin.
  const d = of(go(make(1000, 500, [1]), make(1000, 515, [1])), "provider_failure"); assert.deepEqual(d.rate, [0.5, 0.515]); assert.equal(d.status, "no_change_shown"); const big = of(go(make(20_000, 10_000, [1]), make(20_000, 10_300, [1])), "provider_failure"); assert.ok(big.p < 0.0014); assert.equal(big.status, "no_change_shown");
  for (const [a, b] of [[49, 100], [100, 49]]) assert.equal(of(go(make(a, 0, [1]), make(b, 0, [1])), "provider_failure").status, "too_few_rows"); assert.equal(of(go(make(50, 0, [1]), make(50, 0, [1])), "provider_failure").status, "no_change_shown");
});
