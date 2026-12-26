import test from "node:test";
import assert from "node:assert/strict";
import { PILLAR_VALUES, baseScores, coverages, pillarTies, scoresNear80, thresholdCounts } from "../../../src/validation/thresholds/check.mjs";
import { PENALTY, baseScore, portfolioPillar, spreadBand, unitsToExceed } from "../../../src/validation/thresholds/reference.mjs";
import { PIN, checkProduct, compareCommits } from "../../../src/validation/thresholds/product.mjs";
import { SCENARIOS, changedUnderOneVersion, minimalTies, runScenarios, versionMigrations } from "../../../src/validation/thresholds/scenarios.mjs";

const cents = (p) => { if (!p.success && p.success !== undefined) return [0, 100]; const total = Math.round(p.portfolioFiat * 100), top = p.chains[0].tokens[0]?.valueFiat; return [Number.isFinite(top) ? Math.round(top * 100) : total, total]; };
const exact = { pillarPortfolioHealth: (p) => ({ value: portfolioPillar(...cents(p), p.activeChains) }), coverageOf: (o) => Object.keys(o).filter((k) => o[k].real).reduce((s, k) => s + { loan_reliability: 35, portfolio_health: 25, liquidity_provision: 15, governance: 10, account_age: 15 }[k], 0) / 100 };
/** A product with one rule replaced. */
const product = (change = {}) => ({ ...exact, computeWalletScore: async (_e, _w, { portfolio: p }, { model }) => {
  const [top, total] = cents(p), value = (change.pillarPortfolioHealth ?? exact.pillarPortfolioHealth)(p).value, penalty = (change.penalty ?? PENALTY[model])(top, total);
  return { score: baseScore([50, value, 50, 50, 50]) - (penalty ? 50 : 0), adjustments: penalty ? [{ name: "over_concentrated" }] : [], pillars: { portfolio_health: { value } } };
}, ...change });

test("hand-worked expectations", () => {
  assert.deepEqual([[79, 100], [80, 100], [8001, 10000], [95, 100], [9501, 10000], [100, 100], [40, 100], [4001, 10000], [60, 100]].map(([a, b]) => spreadBand(a, b)), [65, 65, 45, 45, 20, 20, 95, 80, 80]);
  assert.equal(baseScore([50, 50, 50, 50, 50]), 575); assert.equal(baseScore([0, 0, 0, 0, 0]), 300); assert.equal(baseScore([95, 100, 100, 100, 100]), 840); // 300 + 5.5 x 98.25 = 840.375
  assert.equal(portfolioPillar(1, 1_000_000, 3), 100, "capped"); assert.equal(portfolioPillar(81, 100, 1), 28, "27.5 rounds up");
  assert.deepEqual([PENALTY["2026.11"](8004, 10000), PENALTY["2026.11"](8005, 10000), PENALTY["2026.12"](8000, 10000), PENALTY["2026.12"](80001, 100000)], [false, true, false, true]);
  assert.deepEqual([unitsToExceed([1, 1, 1], 1, 3), unitsToExceed([1, 1], 1, 2), unitsToExceed([3, 1, 1], 1, 2), unitsToExceed([], 1, 2)], [2, 2, 1, null]);
});

test("an exact product has no difference; binary division differs on ties only", () => {
  const ok = pillarTies(product(), { max_cents: 100_000 }); for (const l of Object.values(ok.limits)) assert.deepEqual([l.wrong_on_tie, l.wrong_beside], [0, 0]);
  const binary = (p) => { const s = p.chains[0].tokens[0].valueFiat / p.portfolioFiat, z = p.portfolioFiat; const v = (s > 0.95 ? 20 : s > 0.8 ? 45 : s > 0.6 ? 65 : s > 0.4 ? 80 : 95) + (z < 50 ? 10 : z < 250 ? 35 : z < 1000 ? 60 : z < 10000 ? 80 : 95); return { value: Math.round(v / 2) }; };
  const b = pillarTies(product({ pillarPortfolioHealth: binary }), { max_cents: 100_000 });
  assert.ok(b.limits[80].wrong_on_tie > 0 && b.limits[95].wrong_on_tie > b.limits[80].wrong_on_tie); for (const l of Object.values(b.limits)) assert.equal(l.wrong_beside, 0);
  assert.equal(b.examples.length, 5);
});

test("a wrong limit, a wrong weight and a wrong rounding are found", () => {
  const shifted = pillarTies(product({ pillarPortfolioHealth: (p) => ({ value: portfolioPillar(cents(p)[0] - 1, cents(p)[1], p.activeChains) }) }), { max_cents: 100_000 }); assert.ok(shifted.limits[60].wrong_beside > 0);
  assert.equal(baseScores((...v) => baseScore(v)).wrong, 0); assert.ok(baseScores((...v) => baseScore(v)).cases > 90_000);
  assert.ok(baseScores((a, b, c, d, e) => Math.floor(300 + (0.35 * a + 0.25 * b + 0.15 * c + 0.1 * d + 0.15 * e) * 5.5)).wrong > 0); assert.ok(baseScores((a, b, c, d, e) => baseScore([a, b, d, c, e])).wrong > 0);
  assert.equal(coverages(product()).wrong, 0); assert.ok(coverages(product({ coverageOf: () => 1 })).wrong > 0);
});

test("the versions are judged by their own rule, and an inconsistency between two rules is visible", async () => {
  const totals = [10_000, 700_000];
  for (const m of ["2026.11", "2026.12"]) for (const k of Object.values((await scoresNear80(product(), m, { totals })).kinds)) assert.deepEqual([k.wrong_pillar, k.wrong_penalty, k.wrong_score], [0, 0, 0]);
  assert.equal((await scoresNear80(product(), "2026.11", { totals })).kinds.at_80_04.pillar_and_penalty_disagree, 2); assert.equal((await scoresNear80(product(), "2026.12", { totals })).kinds.at_80_04.pillar_and_penalty_disagree, 0);
  assert.deepEqual(Object.fromEntries(Object.entries((await scoresNear80(product(), "2026.12", { totals: [10_000] })).kinds).map(([k, v]) => [k, v.pillar_and_penalty_disagree])), { at_80_00: 0, one_cent_above_80: 0, at_80_04: 0, at_80_05: 0, at_80_06: 0 });
  const tops = []; await scoresNear80(product({ penalty: (top, total) => { tops.push([top, total]); return false; } }), "2026.12", { totals: [10_000, 150] }); assert.deepEqual(tops, [[8000, 10_000], [8001, 10_000], [8004, 10_000], [8005, 10_000], [8006, 10_000], [120, 150], [121, 150]], "a share that is not a whole cent is left out");
  assert.deepEqual(PILLAR_VALUES.ph.slice(0, 5), [15, 20, 25, 28, 33]); assert.equal(PILLAR_VALUES.ph.at(-1), 100);
  const swapped = await scoresNear80(product({ penalty: PENALTY["2026.11"] }), "2026.12", { totals }); assert.deepEqual([swapped.kinds.at_80_04.wrong_penalty, swapped.kinds.at_80_04.max_points, swapped.kinds.at_80_06.wrong_penalty], [2, 50, 0]);
});

test("threshold counts: exact counting agrees, summing binary fractions does not", () => {
  const o = { seed: "t", n: 200 }, right = thresholdCounts((w, q) => unitsToExceed(w.map((x) => Math.round(x * 100)), 1, Math.round(1 / q)), o); assert.deepEqual([right.equal_weights.wrong, right.random_weights.wrong], [0, 0]);
  const binary = thresholdCounts((w, q) => { const s = [...w].sort((a, b) => b - a), t = s.reduce((a, b) => a + b, 0); let x = 0; for (let i = 0; i < s.length; i++) { x += s[i]; if (x / t > q) return i + 1; } return null; }, o); assert.ok(binary.equal_weights.wrong > 0); assert.equal(binary.random_weights.wrong, 0);
});

test("the product at the pinned website commit", { skip: process.env.DSI_WEBSITE_REPO ? false : "set DSI_WEBSITE_REPO to run" }, () => {
  const r = checkProduct(process.env.DSI_WEBSITE_REPO); assert.equal(r.status, "completed", r.detail); assert.equal(r.same_score_code_as_pin, true); assert.equal(r.same_code_as_pin, true);
  assert.equal(r.results.base_score.wrong, 0); for (const l of Object.values(r.results.pillar_bands.limits)) assert.equal(l.wrong_beside, 0);
  assert.equal(checkProduct(process.env.DSI_WEBSITE_REPO, "main").reason, "commit_not_full"); assert.equal(PIN.commit, r.commit);
});

test("the scenarios agree with an exact product, and show a change of version and a change without one", async () => {
  const rows = await runScenarios(product()), of = (id) => rows.filter((r) => r.id === id).map((r) => r.score);
  assert.equal(rows.length, 2 * SCENARIOS.length); assert.ok(rows.filter((r) => r.exact !== null).every((r) => r.agrees));
  assert.deepEqual([of("at-80"), of("above-80"), of("above-80.05")], [[575, 575], [561, 511], [511, 511]]);
  assert.deepEqual([of("revision-on-the-day"), of("revision-after-the-correction")], [[575, 575], [511, 511]], "a later correction does not reach back");
  assert.deepEqual(versionMigrations(rows).map((m) => m.id), ["above-80", "huge-above-80"], "also one cent above 80% of ten billion");
  assert.deepEqual(changedUnderOneVersion(rows, rows), []);
  const later = rows.map((r) => (r.id === "at-80" && r.model === "2026.11" ? { ...r, score: r.score - 58 } : r)); assert.deepEqual(changedUnderOneVersion(rows, later), [{ id: "at-80", model: "2026.11", before: 575, after: 517 }]);
});
test("the smallest wrong tie is found, and none for an exact product", () => {
  assert.deepEqual(Object.values(minimalTies(product(), { max_cents: 10_000 })), [null, null, null, null]);
  const off = minimalTies(product({ pillarPortfolioHealth: (p) => ({ value: portfolioPillar(cents(p)[0] + (cents(p)[1] >= 60 ? 1 : 0), cents(p)[1], 1) }) }), { max_cents: 10_000 }); assert.deepEqual(off[80], { top_cents: 48, total_cents: 60, pillar: 28, exact: 38 });
});
test("a served version that changed between two website commits is reported", { skip: process.env.DSI_WEBSITE_REPO ? false : "set DSI_WEBSITE_REPO to run" }, () => {
  const r = compareCommits(process.env.DSI_WEBSITE_REPO, "7c638794f5a8fa9101e690931517721b9c13602c"); assert.equal(r.status, "changed_under_one_version"); assert.deepEqual(r.changed.map((c) => [c.id, c.before, c.after]), [["debt-without-health-factor", 644, 586], ["debt-without-health-factor", 644, 586]]);
  for (const c of ["main", undefined, "1".repeat(40)]) assert.equal(compareCommits(process.env.DSI_WEBSITE_REPO, c).status, "refused");
});
