import test from "node:test";
import assert from "node:assert/strict";
import { digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";
import { asKnown, reconstruct } from "../../src/validation/point-in-time.mjs";
import { evaluate, modelProblems } from "../../src/validation/table-model.mjs";
import { buildManifest, manifestDiff, manifestProblems, replay } from "../../src/validation/replay.mjs";
import { compareMetric, metricRuleProblems } from "../../src/validation/compare.mjs";
import { boundaryCases, gridCases, mutants, mutationReport, sensitivity, subjectOf, versionStability } from "../../src/validation/robustness.mjs";
import { walkForward } from "../../src/validation/walk-forward.mjs";
import { governancePacket } from "../../src/validation/packet.mjs";
import { COHORT, FIELDS, METRICS, MODEL, UNITS, obs, reference, setup } from "./fixtures.mjs";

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
  m({ metrics: { score: { kind: "ratio", abs: "1000", rel: "0" }, grade: { kind: "grade" }, state: { kind: "state" } } }, "required_metric:score"); m({ metrics: { score: { kind: "score" } } }, "required_metric:grade");
  m({ fields: { ...FIELDS, value_usd: { unit: "USD", max_age_s: "1d" } } }, "field_rule_invalid:value_usd");
  blocked((s) => { s.artifacts.code += " "; }, "artifact_changed:code"); blocked((s) => { delete s.artifacts.code; }, "artifact_missing:code");
  assert.ok(go(setup({ manifest: { rounding: "down" } })).blocked.includes("rounding_differs_from_model"));
  assert.ok(go(setup({ manifest: { model: { ...model, id: "other@1" } } })).blocked.includes("artifact_for_other_model"));
  assert.equal(buildManifest({}).schema, "dsi.replay-manifest/1");
});
test("a result needs an independent reference, and a wrong or misattributed result is a counterexample", () => {
  const s = setup();
  assert.ok(go(s, { run: evaluate }).blocked.includes("reference_missing"));
  assert.ok(go(s, { run: evaluate, reference: evaluate }).blocked.includes("reference_not_independent"));
  const off = go(s, { run: (m, c) => { const r = evaluate(m, c); return { ...r, score: r.score === "850" ? "849" : r.score }; }, reference });
  assert.deepEqual(off.mismatches, [{ entity: "alpha", metric: "score", why: "not_equal", actual: "849", expected: "850", difference: "-1" }]);
  assert.ok(go(s, { run: (m, c) => ({ ...evaluate(m, c), model: "synthetic-credit@0.9.0" }), reference }).blocked.includes("result_from_other_model:alpha"));
  assert.ok(go(s, { run: evaluate, reference: (m, c) => ({ ...reference(m, c), model: "other@9" }) }).blocked.includes("reference_from_other_model:alpha"));
  assert.equal(go(s, { run: (m, c) => { m.scale.max = "1"; c.inputs.x = "1"; return reference(m, c); }, reference: evaluate }).status, "reproduced"); // cannot alter the shared inputs
});
test("overrides are shown next to the calculated value and never replace it", () => {
  const s = setup({ manifest: { overrides: [{ entity: "alpha", metric: "score", value: "700", reason: "manual review", authority: "owner" }] } }), r = go(s);
  assert.equal(r.results.alpha.score, "850"); assert.deepEqual([r.overrides[0].value, r.overrides[0].calculated], ["700", "850"]);
  assert.ok(go(setup({ manifest: { overrides: [{ entity: "alpha", metric: "scoer", value: "1", reason: "r", authority: "a" }] } })).blocked.includes("override_for_unknown_metric:scoer"));
  assert.ok(go(setup({ manifest: { overrides: [{ entity: "nobody", metric: "score", value: "1", reason: "r", authority: "a" }] } })).blocked.includes("override_for_unknown_entity:nobody"));
});
test("tolerances are declared, and grades, money and scores have none", () => {
  const ratio = { kind: "ratio", abs: "0.01", rel: "0" };
  assert.equal(compareMetric(ratio, "1.01", "1"), null); assert.equal(compareMetric(ratio, "1.0101", "1").why, "outside_tolerance");
  assert.equal(compareMetric({ kind: "money" }, "1.00", "1"), null); assert.equal(compareMetric({ kind: "money" }, "1.0000001", "1").why, "not_equal");
  assert.equal(compareMetric({ kind: "score" }, null, "1").why, "one_side_withheld"); assert.equal(compareMetric(ratio, "1", undefined).why, "reference_missing"); assert.equal(compareMetric({ kind: "score" }, "n/a", "1").why, "not_a_number");
  assert.ok(metricRuleProblems({ x: { kind: "ratio" } }).includes("tolerance_undeclared:x")); assert.ok(metricRuleProblems({ loss_usd: { kind: "ratio", unit: "USD", abs: "1000", rel: "0" } }).includes("tolerance_needs_dimensionless_unit:loss_usd")); assert.ok(metricRuleProblems({}).includes("no_metrics"));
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
  assert.equal(gap(obs("alpha", "health_factor", "1.0"), obs("alpha", "health_factor", "1.1")), "conflicting"); assert.equal(gap(obs("alpha", "health_factor", "2.5"), obs("alpha", "health_factor", "2.5"), obs("alpha", "health_factor", "0.9")), "conflicting");
  for (const v of ["N/A", true]) assert.equal(gap(obs("alpha", "health_factor", v)), "unusable");
  const r = go(setup({ observations: [obs("alpha", "value_usd", "10")] }));
  assert.equal(r.status, "reproduced"); assert.deepEqual([r.results.alpha.state, r.results.alpha.score, r.counts.withheld], ["withheld", null, 2]);
});
test("a later delisted entity stays in the cohort; earlier and future ones do not", () => {
  assert.deepEqual(Object.keys(at([]).entities), ["alpha", "beta"]);
  const c = structuredClone(COHORT); Object.assign(c.members[1], { delisted_at: "2026-02-01T00:00:00Z", delisting_known_at: "2026-03-20T00:00:00Z" }); // delisted before, recorded after
  assert.deepEqual(Object.keys(at([], { cohort: c }).entities), ["alpha", "beta"]); assert.deepEqual(Object.keys(at([], { cohort: c, known_by: "2026-03-20T00:00:00Z" }).entities), ["alpha"]);
  assert.deepEqual(Object.keys(at([], { as_of: "2026-03-20T00:00:00Z", known_by: "2026-03-20T00:00:00Z" }).entities), ["alpha"]);
});
test("a member with an unreadable date stops the replay instead of vanishing", () => {
  for (const [k, v] of [["delisted_at", "2026-03-10"], ["delisted_at", "2026-03-10T00:00:00.000Z"], ["delisted_at", undefined], ["eligible_from", "2025"], ["entity", "__proto__"], ["listing_known_at", undefined], ["delisting_known_at", null], ["delisted_at", "2024-01-01T00:00:00Z"]]) {
    const cohort = structuredClone(COHORT); if (v === undefined) delete cohort.members[1][k]; else cohort.members[1][k] = v;
    const r = at([], { cohort }); assert.ok(!r.ok && /^cohort_/.test(r.problems[0]), `${k}=${v}`);
  }
});
test("invalid observations stop the reconstruction", () => {
  const bad = (over, why) => { const r = at([obs("alpha", "health_factor", "1", over)]); assert.ok(!r.ok && r.problems[0].endsWith(why), String(r.problems)); };
  bad({ known_at: "2026-02-01T00:00:00Z" }, "known_before_it_happened"); bad({ value: 1.1 }, "inexact_value"); bad({ as_of: "yesterday" }, "time_invalid"); bad({ unit: "" }, "unit_missing"); bad({ revision: -1 }, "revision_invalid");
  const o = obs("alpha", "health_factor", "1"); assert.deepEqual(at([o, o]).problems, ["duplicate_observation_id"]);
});

test("invalid models are refused, and a skipped adjustment is reported", () => {
  const bad = (change, why) => { const m = structuredClone(MODEL); change(m); assert.ok(modelProblems(m).some((x) => x.startsWith(why)), `${why} in ${modelProblems(m)}`); const s = setup(); s.artifacts.model = m; s.manifest = buildManifest({ ...s.manifest, model: { ...s.manifest.model, params_digest: digest(m) } }); assert.equal(go(s).status, "blocked"); };
  bad((m) => { m.pillars[0].weight = "1.5"; m.pillars[1].weight = "-0.5"; }, "weight_out_of_range"); bad((m) => { m.pillars[0].steps[0].value = "4500"; }, "step:collateral"); bad((m) => { m.rounding = "x"; }, "rounding");
  bad((m) => { m.adjustments[1].feild = m.adjustments[1].field; delete m.adjustments[1].field; }, "unknown_key:concentrated.feild"); bad((m) => { delete m.adjustments[1].on_gap; }, "adjustment:concentrated"); bad((m) => { m.pillars[0].steps[0].op = "constructor"; }, "step:collateral");
  bad((m) => { m.pillars[0].steps.reverse(); }, "step_unreachable:collateral"); bad((m) => { m.bands[0].floor = "900"; }, "bands"); bad((m) => { m.pillars[0].steps[0].note = "x"; }, "unknown_key:collateral.steps");
  const typo = setup(); typo.artifacts.model.adjustments[0].field = "helth_factor"; typo.manifest = buildManifest({ ...typo.manifest, model: { ...typo.manifest.model, params_digest: digest(typo.artifacts.model) } }); assert.deepEqual(go(typo).blocked, ["model_field_undeclared:helth_factor"]);
  const { top_share: _drop, ...rest } = BASE; assert.deepEqual(evaluate(MODEL, { inputs: rest, gaps: { top_share: "stale" } }).unchecked, ["concentrated:stale"]);
  const strict = structuredClone(MODEL); strict.adjustments[1].on_gap = "withhold"; assert.equal(evaluate(strict, { inputs: rest }).state, "withheld");
});

// ── robustness ─────────────────────────────────────────────────────────────
const EQUIVALENT = { "very_safe.on_gap": "without a health factor the collateral pillar already withholds the score", "band.B-1": "no input reaches a score of 646" };
test("every one-constant or one-comparison mutant is detected, except two that cannot matter", () => {
  const plain = mutationReport(MODEL, evaluate, CASES, { units: UNITS });
  assert.ok(plain.mutants > 25); assert.deepEqual(plain.unexplained, Object.keys(EQUIVALENT)); assert.ok(mutationReport(MODEL, evaluate, CASES, { units: UNITS, equivalent: EQUIVALENT }).ok);
  const reachable = new Set(GRID.map((c) => evaluate(MODEL, c).score));
  assert.ok(!reachable.has("646")); for (const x of ["734", "735", "647"]) assert.ok(reachable.has(x));
  assert.ok(!mutationReport(MODEL, evaluate, [{ inputs: BASE }], { units: UNITS }).ok);                                              // a weak set of cases is visible
  assert.deepEqual(mutationReport(MODEL, evaluate, CASES, { units: UNITS, equivalent: { "scale.max": "x" } }).stale_exemptions, ["scale.max"]);
  const without = CASES.filter((c) => !["0.9999", "1.4999", "9999/10000", "14999/10000"].includes(c.inputs.health_factor));
  assert.ok(without.length < CASES.length && mutationReport(MODEL, evaluate, without, { units: UNITS }).unexplained.includes("collateral.steps[0].at-unit"), "a missing just-below case is visible");
  assert.throws(() => mutants(MODEL, { health_factor: "0.1" }), /unit:/);
  assert.equal(new Set(mutants(MODEL, UNITS).map((m) => digest(m.model))).size, mutants(MODEL, UNITS).length);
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
  const next = structuredClone(MODEL); next.id = "synthetic-credit@1.1.0"; next.bands[0].floor = "780"; next.pillars[0].otherwise = "90";
  const V = { from: subjectOf(MODEL), to: subjectOf(next) }, r = versionStability(scores(MODEL), scores(next), LIMITS, V);
  const small = structuredClone(MODEL); small.id = next.id; assert.equal(versionStability(scores(MODEL), scores(small), LIMITS, V).status, "within_limits");
  assert.deepEqual(versionStability(scores(next), scores(next), LIMITS, V).problems, ["results_from_other_version"]);
  const silent = (m) => Object.fromEntries(["a", "b", "c", "d", "e"].map((e) => [e, evaluate(m, { inputs: {} })])); assert.equal(versionStability(silent(MODEL), silent(next), LIMITS, V).status, "insufficient_population");
  assert.throws(() => sensitivity(MODEL, evaluate, CASES, { units: { top_share: "0.1" } }), /unit:/); assert.throws(() => sensitivity(MODEL, evaluate, CASES, { units: UNITS, directions: { health_factr: "increasing" } }), /direction:/);
  assert.equal(r.status, "outside_limits"); assert.ok(r.exceeded.includes("grade_changes") && r.migration["A>B"] > 0);
  assert.equal(Object.values(r.migration).reduce((a, b) => a + b, 0), CASES.length);
  assert.ok(versionStability({}, { a: {} }, LIMITS, V).problems.includes("different_populations")); assert.equal(versionStability({}, {}, LIMITS, V).status, "insufficient_population");
  assert.deepEqual(versionStability({}, {}, { ...LIMITS, min_entities: 0 }, V).problems, ["limit_invalid"]); assert.deepEqual(versionStability({}, {}, LIMITS).problems, ["versions_not_named"]); assert.deepEqual(versionStability({}, {}, LIMITS, { from: V.to, to: V.to }).problems, ["same_version"]);
});

// ── governance packet ──────────────────────────────────────────────────────
const OLD = (() => { const m = structuredClone(MODEL); m.id = "synthetic-credit@0.9.0"; m.pillars[1].on_gap.value = "49"; return m; })(), BOTH = { from: subjectOf(OLD), to: subjectOf(MODEL) };
const T = (d) => new Date(Date.UTC(2025, 0, 1 + d)).toISOString().replace(".000Z", "Z");
/** A small real walk-forward study of invented labels. */
const CREDIT = (failed = []) => ({ members: [...COHORT.members, ...failed.map((entity) => ({ entity, eligible_from: T(0), listing_known_at: T(0), delisted_at: "2025-12-01T00:00:00Z", delisting_known_at: "2025-12-01T00:00:00Z" }))] });
function study({ failed = [], ...over } = {}) {
  const entities = ["alpha", "beta", "gone", ...failed], dates = [0, 10, 20, 30].map(T);
  return walkForward({ rows: dates.flatMap((as_of, i) => entities.map((entity, j) => ({ entity, as_of, features_known_at: as_of, label_known_at: T(i * 10 + 5), label: (i + j) % 2, features: { x: j } }))), cohort: CREDIT(failed), plan: { dates, features: ["x"], evaluated_at: T(60), label_horizon_s: 86400 * 5, test_starts: [T(20)], test_length_s: 86400 * 20, embargo_s: 0 }, predictors: { incumbent: () => "0.5", candidate: () => "0.4" }, min_events: 2, subject: subjectOf(MODEL), ...over });
}
function packet(over = {}) {
  const s = setup(), r = go(s);
  return governancePacket({ manifest: s.manifest, replay: r, observations: s.artifacts.observations, mutation: mutationReport(MODEL, evaluate, CASES, { units: UNITS, equivalent: EQUIVALENT }), sensitivity: sensitivity(MODEL, evaluate, CASES, { units: UNITS }), stability: versionStability(scores(OLD), scores(MODEL), LIMITS, BOTH), walkForward: study(), conclusions: [{ claim: "reproduced" }, { claim: "value_equals", entity: "alpha", metric: "score", value: "850" }], author_role: "author", ...over });
}
test("a complete packet is ready for a validator and grants nothing", () => {
  const p = packet(); assert.deepEqual(p.findings, []);
  assert.deepEqual([p.recommendation, p.disclosures.with_gaps, p.validator, p.authority, p.lifecycle_action], ["ready_for_independent_validator", 1, null, "none", null]);
  assert.doesNotMatch(JSON.stringify(Object.values(p).filter((v) => typeof v === "string" && v !== p.statement)), /promote|approved|production/);
});
test("missing work, unsupported conclusions and broken provenance block the packet", () => {
  const has = (over, why) => { const p = packet(over); assert.equal(p.recommendation, "blocked"); assert.ok(p.findings.some((f) => f.startsWith(why)), `${why} in ${p.findings}`); };
  has({ mutation: null }, "not_run:mutation"); has({ walkForward: null }, "not_run:walkForward"); has({ author_role: undefined }, "author_role_missing");
  for (const c of [{ claim: "value_equals", entity: "alpha", metric: "score", value: "851" }, { claim: "value_equals", entity: "nobody", metric: "score", value: null }, { claim: "predicts_defaults" }, { claim: "constructor" }, { claim: "withheld", entity: "alpha" }]) has({ conclusions: [c] }, "unsupported_conclusion");
  for (const [k, v] of Object.entries({ mutation: { ok: true }, sensitivity: { monotonicity_violations: [] }, stability: seal({ status: "within_limits" }), walkForward: seal({ status: "completed" }) })) has({ [k]: v }, `report_invalid:${k}`);
  has({ mutation: mutationReport(OLD, evaluate, CASES, { units: UNITS, equivalent: EQUIVALENT }) }, "report_for_other_model:mutation"); has({ sensitivity: sensitivity(MODEL, evaluate, [], { units: UNITS }) }, "report_empty:sensitivity"); has({ mutation: mutationReport(MODEL, evaluate, [], { units: UNITS }) }, "report_empty:mutation");
  has({ stability: versionStability(scores(OLD), scores(MODEL), LIMITS) }, "stability:blocked"); has({ walkForward: study({ subject: null }) }, "report_for_other_model:walkForward"); has({ walkForward: study({ predictors: { incumbent: () => "0.5" } }) }, "report_empty:walkForward"); has({ walkForward: study({ min_events: 99 }) }, "walkForward:insufficient_events");
  for (const c of [{ claim: "reproduced", text: "Approved for production." }, { claim: "value_equals", entity: "constructor", metric: "name", value: "Object" }, null]) { has({ conclusions: [c] }, "unsupported_conclusion"); assert.doesNotMatch(JSON.stringify(packet({ conclusions: [c] })), /Approved/); }
  assert.equal(packet({ replay: null }).recommendation, "blocked");
  assert.deepEqual(packet().disclosures.walk_forward.candidate_not_better_than, ["incumbent", "naive"]); // a poor study is shown, not hidden
  const mute = () => ({ model: MODEL.id, state: "unscored", score: null, grade: null, coverage: "0" }), u = setup(), quiet = go(u, { run: mute, reference: (m) => mute(m) });
  has({ manifest: u.manifest, replay: quiet, observations: u.artifacts.observations, conclusions: [] }, "no_entity_rated"); assert.ok(go(u, { run: () => ({ ...mute(), state: "rated" }), reference: () => ({ ...mute(), state: "rated" }) }).blocked.includes("result_invalid:alpha"));
  const none = setup({ observations: [] }); has({ manifest: none.manifest, replay: go(none), observations: [], conclusions: [] }, "no_entity_rated");
  has({ observations: [] }, "unknown_observation"); has({ observations: setup().artifacts.observations }, "unknown_observation");
  const s = setup(), r = go(s), changed = s.artifacts.observations.map((o, i) => (i ? o : { ...o, value: "9" }));
  has({ manifest: s.manifest, replay: r, observations: changed }, "observation_changed");
  has({ replay: { ...r, status: "reproduced", results: {} } }, "replay_digest_mismatch"); has({ replay: r, manifest: setup().manifest }, "replay_for_other_manifest");
  const late = seal({ ...r, provenance: { alpha: { health_factor: { ...r.provenance.alpha.health_factor } } } });
  has({ manifest: buildManifest({ ...s.manifest, known_by: "2026-03-01T00:00:00Z" }), replay: late, observations: s.artifacts.observations }, "future_information");
});

// ── attacks found by an independent review ─────────────────────────────────
test("a study without the failed entities does not pass as a study of this cohort", () => {
  const failed = ["dead1", "dead2"], all = study({ failed }), pruned = study({}); assert.equal(all.status, "completed");
  assert.notEqual(all.cohort_digest, pruned.cohort_digest); assert.deepEqual([all.members - pruned.members, all.delisted], [2, 4]);
  const s = setup(); s.artifacts.cohort = CREDIT(failed); s.manifest = buildManifest({ ...s.manifest, artifacts: { ...s.manifest.artifacts, cohort: digest(s.artifacts.cohort) } });
  const p = (walkForward) => packet({ manifest: s.manifest, replay: go(s), observations: s.artifacts.observations, walkForward });
  assert.deepEqual(p(all).findings, []); assert.deepEqual(p(pruned).findings, ["walkForward:other_cohort"]);
});
test("an observed entity that the cohort never names blocks the packet", () => {
  const s = setup(); s.artifacts.cohort.members = s.artifacts.cohort.members.filter((m) => m.entity !== "beta"); s.manifest = buildManifest({ ...s.manifest, artifacts: { ...s.manifest.artifacts, cohort: digest(s.artifacts.cohort) } });
  assert.ok(packet({ manifest: s.manifest, replay: go(s), observations: s.artifacts.observations }).findings.includes("observed_entity_not_in_cohort:beta"));
  assert.deepEqual(packet().disclosures.not_eligible, ["gone", "later"]);
});
test("a value that arrived after the date of the result is named and blocks the packet", () => {
  const observations = [obs("alpha", "health_factor", "0.9"), obs("alpha", "health_factor", "2.5", { known_at: "2026-06-01T00:00:00Z", revision: 1 }), obs("alpha", "value_usd", "12000.50"), obs("beta", "health_factor", "1.2")], s = setup({ observations, manifest: { known_by: "2026-06-02T00:00:00Z" } });
  const p = packet({ manifest: s.manifest, replay: go(s), observations }); assert.deepEqual(p.findings.filter((f) => f.startsWith("known_after")), ["known_after_as_of:alpha.health_factor"]);
  assert.deepEqual([p.disclosures.as_of, p.disclosures.known_by], ["2026-03-01T12:00:00Z", "2026-06-02T00:00:00Z"]);
});
test("a difference in a value without a rule blocks the replay, and tolerances are shown", () => {
  const more = (f, loss_usd) => (m, e) => ({ ...f(m, e), loss_usd }), s = setup();
  const r = go(s, { run: more(evaluate, "1000000"), reference: more(reference, "0") }); assert.equal(r.status, "blocked"); assert.ok(r.blocked.includes("undeclared_difference:alpha:loss_usd"));
  assert.equal(go(s, { run: more(evaluate, "1"), reference: more(reference, "1") }).status, "reproduced");
  const wide = setup({ manifest: { metrics: { ...METRICS, loss_usd: { kind: "ratio", unit: "ratio", abs: "9999999", rel: "0" } } } });
  const hidden = go(wide, { run: more(evaluate, "1000000"), reference: more(reference, "0") }); assert.equal(hidden.status, "blocked"); assert.ok(JSON.stringify(hidden.blocked).includes("tolerance_accepts_anything:loss_usd"));
  assert.deepEqual(packet().disclosures.tolerances, [{ metric: "coverage", unit: "ratio", abs: "0", rel: "0" }]);
});
test("the text of an unknown claim is not repeated", () => {
  const p = packet({ conclusions: [{ claim: "SECRET-MARKER-9" }] }); assert.ok(p.findings.some((f) => f.startsWith("unsupported_conclusion"))); assert.doesNotMatch(JSON.stringify(p), /SECRET/);
});
test("the packet is for the observations and the knowledge of its own replay", () => {
  // Leaving the unlisted entity out of the hand-over would hide it.
  const s = setup(); s.artifacts.cohort.members = s.artifacts.cohort.members.filter((m) => m.entity !== "beta"); s.manifest = buildManifest({ ...s.manifest, artifacts: { ...s.manifest.artifacts, cohort: digest(s.artifacts.cohort) } });
  assert.ok(packet({ manifest: s.manifest, replay: go(s), observations: s.artifacts.observations.filter((o) => o.entity !== "beta") }).findings.includes("other_observations"));
  const late = (over) => { const u = setup({ ...over, manifest: { known_by: "2026-06-02T00:00:00Z" } }); return packet({ manifest: u.manifest, replay: go(u), observations: u.artifacts.observations }).findings.filter((f) => f.startsWith("known_after")); };
  const base = [obs("alpha", "health_factor", "2.5"), obs("alpha", "value_usd", "12000.50"), obs("beta", "health_factor", "1.2")];
  assert.deepEqual(late({ observations: base }), []);
  assert.deepEqual(late({ observations: [...base, obs("alpha", "value_usd", null, { known_at: "2026-06-01T00:00:00Z", revision: 1, status: "withdrawn" })] }), ["known_after_as_of:alpha.value_usd"], "a value that was withdrawn later leaves a gap that nobody had on the day");
});
test("a delisting that was learned later is hindsight", () => {
  const s = setup({ manifest: { known_by: "2026-06-02T00:00:00Z" } }), m = s.artifacts.cohort.members.find((x) => x.entity === "beta"); Object.assign(m, { delisted_at: "2026-02-20T00:00:00Z", delisting_known_at: "2026-05-01T00:00:00Z" });
  s.manifest = buildManifest({ ...s.manifest, artifacts: { ...s.manifest.artifacts, cohort: digest(s.artifacts.cohort) } });
  assert.ok(packet({ manifest: s.manifest, replay: go(s), observations: s.artifacts.observations }).findings.includes("known_after_as_of:member:beta"));
});
test("input that cannot be read gives a blocked packet", () => {
  for (const over of [{ manifest: null }, { observations: null }, { observations: [null] }, { conclusions: null }]) { const p = packet(over); assert.equal(p.recommendation, "blocked"); assert.ok(p.findings.length); }
  assert.equal(governancePacket(null).recommendation, "blocked");
});
test("a value that only one side gives is named", () => { const s = setup(); assert.deepEqual(go(s, { run: (m, e) => ({ ...evaluate(m, e), extra: 1 }), reference }).unreferenced, ["adjustments", "extra", "pillars", "reasons", "unchecked"]); });
