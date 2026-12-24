import test from "node:test";
import assert from "node:assert/strict";
import { digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";
import { asKnown, reconstruct } from "../../src/validation/point-in-time.mjs";
import { evaluate, modelProblems } from "../../src/validation/table-model.mjs";
import { buildManifest, manifestDiff, manifestProblems, replay } from "../../src/validation/replay.mjs";
import { compareMetric, metricRuleProblems } from "../../src/validation/compare.mjs";
import { boundaryCases, gridCases, mutants, mutationReport, sensitivity, versionStability } from "../../src/validation/robustness.mjs";
import { governancePacket } from "../../src/validation/packet.mjs";
import { COHORT, FIELDS, MODEL, UNITS, obs, reference, setup } from "./fixtures.mjs";

const both = { run: evaluate, reference };
const go = (s, ports = both) => replay(s.manifest, s.artifacts, ports);
const BASE = { health_factor: "1.7", value_usd: "5000", top_share: "0.5" };
// One value per step, a gap for each field and both adjustment states: every reachable score.
const GRID = gridCases({ health_factor: ["0.9", "1.2", "1.7", "2.5", null], value_usd: ["10", "300", "20000", null], top_share: ["0.3", "0.9"] }).map((c) => ({ ...c, inputs: Object.fromEntries(Object.entries(c.inputs).filter(([, v]) => v !== null)) }));
const CASES = [...boundaryCases(MODEL, BASE, UNITS), ...GRID];

test("a frozen replay matches the independent calculation and is byte-identical when repeated", () => {
  const s = setup(), r = go(s);
  assert.equal(r.status, "reproduced", r.blocked.join()); assert.deepEqual([r.counts.entities, r.counts.compared], [2, 8]);
  assert.equal(r.results.alpha.score, "850"); assert.equal(r.results.beta.score, "482");
  assert.equal(go(structuredClone(s)).digest, r.digest);
});
test("the table engine and the integer reference agree on boundaries, a grid and random inputs", () => {
  assert.deepEqual(modelProblems(MODEL), []);
  const r = rng("replay"), random = Array.from({ length: 3000 }, () => { const inputs = {}; if (r.int(0, 9)) inputs.health_factor = `${r.int(0, 3)}.${String(r.int(0, 9999)).padStart(4, "0")}`; if (r.int(0, 5)) inputs.value_usd = `${r.int(0, 20000)}.${String(r.int(0, 99)).padStart(2, "0")}`; if (r.int(0, 5)) inputs.top_share = `0.${String(r.int(0, 999)).padStart(3, "0")}`; return { inputs }; });
  for (const c of [...CASES, ...random]) { const a = evaluate(MODEL, c), b = reference(MODEL, c); for (const k of ["state", "score", "grade", "coverage"]) assert.equal(a[k], b[k], `${k} ${JSON.stringify(c.inputs)}`); }
});
test("changed, missing or unpinned artifacts and altered assumptions block a replay", () => {
  const blocked = (change, why) => { const s = setup(); change(s); const r = go(s); assert.equal(r.status, "blocked"); assert.ok(r.blocked.some((x) => x.startsWith(why)), `${why} in ${r.blocked}`); };
  blocked((s) => { s.artifacts.model.pillars[0].weight = "0.5"; }, "artifact_changed:model");
  blocked((s) => { s.artifacts.observations[0].value = "2.2"; }, "artifact_changed:observations");
  blocked((s) => { delete s.artifacts.cohort; }, "artifact_missing:cohort");
  blocked((s) => { s.manifest.assumptions = ["other"]; }, "manifest_digest_mismatch");
  const m = (over, why) => { const s = setup({ manifest: over }); assert.ok(manifestProblems(s.manifest).some((x) => x.startsWith(why)), `${why} in ${manifestProblems(s.manifest)}`); assert.equal(go(s).status, "blocked"); };
  const model = setup().manifest.model;
  m({ model: { ...model, code_digest: "main" } }, "model_not_pinned"); m({ model: { ...model, effective_from: "2026-05-01T00:00:00Z" } }, "model_version_not_in_force"); m({ model: { ...model, effective_to: "2026-02-01T00:00:00Z" } }, "model_version_not_in_force");
  m({ known_by: "2026-02-01T00:00:00Z" }, "known_by_before_as_of"); m({ assumptions: [] }, "assumptions_undeclared"); m({ rounding: null }, "rounding_undeclared"); m({ fields: { a: {} } }, "units_undeclared");
  m({ overrides: [{ entity: "alpha", metric: "score", value: "700" }] }, "override_unexplained"); m({ metrics: { grade: { kind: "grade", abs: "1" } } }, "tolerance_on_exact_metric"); m({ extra: 1 }, "manifest_field_unknown");
  assert.deepEqual(manifestDiff(setup({ observations: [] }).manifest, setup({ observations: [], manifest: { known_by: "2026-03-02T00:00:00Z" } }).manifest), ["known_by"]);
  assert.equal(buildManifest({}).schema, "dsi.replay-manifest/1");
});
test("a result needs an independent reference, and a wrong or misattributed result is a counterexample", () => {
  const s = setup();
  assert.ok(go(s, { run: evaluate }).blocked.includes("reference_missing"));
  assert.ok(go(s, { run: evaluate, reference: evaluate }).blocked.includes("reference_not_independent"));
  const off = go(s, { run: (m, c) => { const r = evaluate(m, c); return { ...r, score: r.score === "850" ? "849" : r.score }; }, reference });
  assert.deepEqual(off.mismatches, [{ entity: "alpha", metric: "score", why: "not_equal", actual: "849", expected: "850", difference: "-1" }]);
  assert.ok(go(s, { run: (m, c) => ({ ...evaluate(m, c), model: "synthetic-credit@0.9.0" }), reference }).blocked.includes("result_from_other_model:alpha"));
  assert.equal(go(s, { run: (m, c) => { m.scale.max = "1"; c.inputs.x = "1"; return reference(m, c); }, reference: evaluate }).status, "reproduced"); // cannot alter the shared inputs
});
test("overrides are shown next to the calculated value and never replace it", () => {
  const s = setup({ manifest: { overrides: [{ entity: "alpha", metric: "score", value: "700", reason: "manual review", authority: "owner" }] } }), r = go(s);
  assert.equal(r.results.alpha.score, "850"); assert.deepEqual([r.overrides[0].value, r.overrides[0].calculated], ["700", "850"]);
  assert.ok(go(setup({ manifest: { overrides: [{ entity: "nobody", metric: "score", value: "1", reason: "r", authority: "a" }] } })).blocked.includes("override_for_unknown_entity:nobody"));
});
test("tolerances are declared, and grades, money and scores have none", () => {
  const ratio = { kind: "ratio", abs: "0.01", rel: "0" };
  assert.equal(compareMetric(ratio, "1.01", "1"), null); assert.equal(compareMetric(ratio, "1.0101", "1").why, "outside_tolerance");
  assert.equal(compareMetric({ kind: "money" }, "1.00", "1"), null); assert.equal(compareMetric({ kind: "money" }, "1.0000001", "1").why, "not_equal");
  assert.equal(compareMetric({ kind: "score" }, null, "1").why, "one_side_withheld"); assert.equal(compareMetric(ratio, "1", undefined).why, "reference_missing"); assert.equal(compareMetric({ kind: "score" }, "n/a", "1").why, "not_a_number");
  assert.deepEqual(metricRuleProblems({ x: { kind: "ratio" } }), ["tolerance_undeclared:x"]); assert.deepEqual(metricRuleProblems({}), ["no_metrics"]);
});

// ── point in time ──────────────────────────────────────────────────────────
const at = (observations, over = {}) => reconstruct({ observations, cohort: COHORT, fields: FIELDS, as_of: "2026-03-01T12:00:00Z", known_by: "2026-03-01T12:00:00Z", ...over });
test("a late revision is invisible before it was known and used after", () => {
  const o = [obs("alpha", "health_factor", "2.1"), obs("alpha", "health_factor", "0.9", { known_at: "2026-03-05T00:00:00Z", revision: 1 })];
  const read = (known_by) => asKnown(o, { entity: "alpha", field: "health_factor", as_of: "2026-03-01T12:00:00Z", known_by }).value;
  assert.equal(read("2026-03-01T12:00:00Z"), "2.1"); assert.equal(read("2026-03-05T00:00:00Z"), "0.9");
  const s = (known_by) => go(setup({ observations: o, manifest: { known_by } }));
  assert.notEqual(s("2026-03-01T12:00:00Z").results.alpha.score, s("2026-03-06T00:00:00Z").results.alpha.score);
});
test("gaps are named and never filled", () => {
  const gap = (...o) => at(o).entities.alpha.gaps.health_factor;
  assert.equal(gap(), "missing"); assert.equal(gap(obs("alpha", "health_factor", null)), "withdrawn");
  assert.equal(gap(obs("alpha", "health_factor", "1.0", { unit: "percent" })), "wrong_unit");
  assert.equal(gap(obs("alpha", "health_factor", "1.0", { as_of: "2026-02-01T00:00:00Z", known_at: "2026-02-01T00:00:00Z" })), "stale");
  assert.equal(gap(obs("alpha", "health_factor", "1.0"), obs("alpha", "health_factor", "1.1")), "conflicting");
  const r = go(setup({ observations: [obs("alpha", "value_usd", "10")] }));
  assert.equal(r.status, "reproduced"); assert.deepEqual([r.results.alpha.state, r.results.alpha.score, r.counts.withheld], ["withheld", null, 2]);
});
test("a later delisted entity stays in the cohort; earlier and future ones do not", () => {
  assert.deepEqual(Object.keys(at([]).entities), ["alpha", "beta"]);
  assert.deepEqual(Object.keys(at([], { as_of: "2026-03-20T00:00:00Z", known_by: "2026-03-20T00:00:00Z" }).entities), ["alpha"]);
});
test("invalid observations stop the reconstruction", () => {
  const bad = (over, why) => { const r = at([obs("alpha", "health_factor", "1", over)]); assert.ok(!r.ok && r.problems[0].endsWith(why), String(r.problems)); };
  bad({ known_at: "2026-02-01T00:00:00Z" }, "known_before_it_happened"); bad({ value: 1.1 }, "inexact_value"); bad({ as_of: "yesterday" }, "time_invalid"); bad({ unit: "" }, "unit_missing"); bad({ revision: -1 }, "revision_invalid");
  const o = obs("alpha", "health_factor", "1"); assert.deepEqual(at([o, o]).problems, ["duplicate_observation_id"]);
});

// ── robustness ─────────────────────────────────────────────────────────────
const EQUIVALENT = { "band.B-1": "no input reaches a score of 646" };
test("every one-constant or one-comparison mutant is detected, except one that cannot matter", () => {
  const plain = mutationReport(MODEL, evaluate, CASES);
  assert.ok(plain.mutants > 25); assert.deepEqual(plain.unexplained, Object.keys(EQUIVALENT)); assert.ok(mutationReport(MODEL, evaluate, CASES, EQUIVALENT).ok);
  const reachable = new Set(GRID.map((c) => evaluate(MODEL, c).score));
  assert.ok(!reachable.has("646")); for (const x of ["734", "735", "647"]) assert.ok(reachable.has(x));
  assert.ok(!mutationReport(MODEL, evaluate, [{ inputs: BASE }]).ok);                                              // a weak set of cases is visible
  assert.deepEqual(mutationReport(MODEL, evaluate, CASES, { "scale.max": "x" }).stale_exemptions, ["scale.max"]);
  assert.equal(new Set(mutants(MODEL).map((m) => digest(m.model))).size, mutants(MODEL).length);
});
test("sensitivity finds band flips and a direction the model must not have", () => {
  const r = sensitivity(MODEL, evaluate, CASES, { units: UNITS, directions: { health_factor: "increasing", value_usd: "increasing", top_share: "decreasing" } });
  assert.ok(r.trials > 100 && r.grade_flips.length > 0); assert.deepEqual(r.monotonicity_violations, []);
  const odd = structuredClone(MODEL); odd.adjustments[0].delta = "-200";
  assert.ok(sensitivity(odd, evaluate, CASES, { units: UNITS, directions: { health_factor: "increasing" } }).monotonicity_violations.length);
});
const LIMITS = { max_grade_changes_share: "0.05", max_abs_score_change: "10", max_state_changes_share: "0", min_entities: 5 };
const scores = (m) => Object.fromEntries(CASES.map((c) => [c.id, evaluate(m, c)]));
test("version comparison reports migrations against limits declared beforehand", () => {
  assert.equal(versionStability(scores(MODEL), scores(MODEL), LIMITS).status, "within_limits");
  const next = structuredClone(MODEL); next.id = "synthetic-credit@1.1.0"; next.bands[0].floor = "780"; next.pillars[0].otherwise = "90";
  const r = versionStability(scores(MODEL), scores(next), LIMITS);
  assert.equal(r.status, "outside_limits"); assert.ok(r.exceeded.includes("grade_changes") && r.migration["A>B"] > 0);
  assert.equal(Object.values(r.migration).reduce((a, b) => a + b, 0), CASES.length);
  assert.deepEqual(versionStability({}, { a: {} }, {}).problems.at(-1), "different_populations");
  assert.equal(versionStability({}, {}, LIMITS).status, "insufficient_population");
});

// ── governance packet ──────────────────────────────────────────────────────
function packet(over = {}) {
  const s = setup(), r = go(s), measured = seal({ schema: "dsi.walk-forward/1", status: "completed", overall: { status: "measured" } });
  return governancePacket({ manifest: s.manifest, replay: r, observations: s.artifacts.observations, mutation: mutationReport(MODEL, evaluate, CASES, EQUIVALENT), sensitivity: sensitivity(MODEL, evaluate, CASES, { units: UNITS }), stability: versionStability(scores(MODEL), scores(MODEL), LIMITS), walkForward: measured, conclusions: [{ claim: "reproduced" }, { claim: "value_equals", entity: "alpha", metric: "score", value: "850" }], author_role: "author", ...over });
}
test("a complete packet is ready for a validator and grants nothing", () => {
  const p = packet(); assert.deepEqual(p.findings, []);
  assert.deepEqual([p.recommendation, p.validator, p.authority, p.lifecycle_action], ["ready_for_independent_validator", null, "none", null]);
  assert.doesNotMatch(JSON.stringify(Object.values(p).filter((v) => typeof v === "string" && v !== p.statement)), /promote|approved|production/);
});
test("missing work, unsupported conclusions and broken provenance block the packet", () => {
  const has = (over, why) => { const p = packet(over); assert.equal(p.recommendation, "blocked"); assert.ok(p.findings.some((f) => f.startsWith(why)), `${why} in ${p.findings}`); };
  has({ mutation: null }, "not_run:mutation"); has({ walkForward: null }, "not_run:walkForward"); has({ author_role: undefined }, "author_role_missing");
  for (const c of [{ claim: "value_equals", entity: "alpha", metric: "score", value: "851" }, { claim: "value_equals", entity: "nobody", metric: "score", value: null }, { claim: "predicts_defaults" }, { claim: "constructor" }, { claim: "withheld", entity: "alpha" }]) has({ conclusions: [c] }, "unsupported_conclusion");
  has({ observations: [] }, "unknown_observation"); has({ observations: setup().artifacts.observations }, "unknown_observation");
  const s = setup(), r = go(s), changed = s.artifacts.observations.map((o, i) => (i ? o : { ...o, value: "9" }));
  has({ manifest: s.manifest, replay: r, observations: changed }, "observation_changed");
  has({ replay: { ...r, status: "reproduced", results: {} } }, "replay_digest_mismatch"); has({ replay: r, manifest: setup().manifest }, "replay_for_other_manifest");
  const late = seal({ ...r, provenance: { alpha: { health_factor: { ...r.provenance.alpha.health_factor } } } });
  has({ manifest: buildManifest({ ...s.manifest, known_by: "2026-03-01T00:00:00Z" }), replay: late, observations: s.artifacts.observations }, "future_information");
});
