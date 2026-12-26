import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { digest, seal } from "../../../src/validation/kernel/canonical.mjs";
import { buildProposal, choose, optionResult, proposalProblems, recurringGap, review, OPTIONS, WEIGHT_CHANGING } from "../../../evaluation/learning/experiment.mjs";
import { OPTION_DETAILS } from "../../../evaluation/learning/options.mjs";
import { trace } from "../../../evaluation/learning/rights.mjs";
import { REQUIRED_CHECKS, logProblems, newLog, rollbackTriggers, simulatePromotion, simulateRollback } from "../../../evaluation/learning/lifecycle.mjs";
import { CURRICULUM, consolidate, progression } from "../../../evaluation/learning/curriculum.mjs";
import { dryRun } from "../../../evaluation/learning/dry-run.mjs";
import { scan } from "../../../evaluation/protocol/contamination.mjs";
import { D } from "../helpers.mjs";

const NOW = "2026-06-01T00:00:00Z", LATER = "2027-01-01T00:00:00Z";
const rec = (id, over = {}) => ({ id, origin: "synthetic", split: "development", author: "writer", admitted_by: "reviewer", admission: "admitted", classification: "synthetic", content_digest: digest(D(id, "development").text), licence: "own-work", consent: "granted", revoked_at: null, parents: [], rights: [{ purpose: "train-experiment", granted: true, reference: "r", expires_at: LATER }], ...over });
const T = (records, ids = ["a"], purpose = "train-experiment") => trace(records, ids, { purpose, now: NOW });

test("a record is usable only with a current right for this purpose", () => {
  assert.deepEqual(T([rec("a")]).usable, ["a"]);
  for (const [over, why] of [[{ licence: null }, "licence_missing"], [{ rights: [] }, "right_missing:train-experiment"], [{ rights: [{ purpose: "retrieve", granted: true, reference: "r", expires_at: LATER }] }, "right_missing:train-experiment"], [{ rights: [{ purpose: "train-experiment", granted: true, reference: "r", expires_at: NOW }] }, "right_missing:train-experiment"], [{ consent: "withdrawn" }, "consent_withdrawn"], [{ consent: undefined }, "consent_unknown"], [{ revoked_at: NOW }, "revoked"], [{ classification: "internal" }, "not_public_or_synthetic"], [{ origin: "evaluation" }, "evaluation_lineage_or_unknown_origin"], [{ origin: undefined }, "evaluation_lineage_or_unknown_origin"], [{ split: "heldout" }, "evaluation_lineage_or_unknown_origin"], [{ author: undefined }, "not_independently_admitted"], [{ admitted_by: "writer" }, "not_independently_admitted"], [{ parents: undefined }, "ancestry_undeclared"]]) assert.ok(T([rec("a", over)]).refused.a.includes(why), why);
  const both = rec("a"); both.rights.push({ purpose: "train-experiment", granted: false }); assert.deepEqual(T([both]).refused.a, ["right_refused:train-experiment"]);
});
test("a problem anywhere in the ancestry removes the record", () => {
  const chain = (over) => [rec("a", { parents: ["b"] }), rec("b", { parents: ["c"] }), rec("c", over)];
  assert.deepEqual(T(chain({})).usable, ["a"]);
  assert.deepEqual(T(chain({ consent: "withdrawn" })).refused.a, ["ancestor c: consent_withdrawn"]);
  assert.deepEqual(T(chain({ evaluation_family: "fam-1" })).refused.a, ["ancestor c: evaluation_lineage_or_unknown_origin"]);
  assert.deepEqual(T([rec("a", { parents: ["zz"] })]).refused.a, ["ancestor zz: unknown_record"]);
  assert.deepEqual(T([rec("a", { parents: ["b"] }), rec("b", { parents: ["a"] })]).refused.a, ["ancestry_cycle"]);
  assert.throws(() => T([rec("a"), rec("a")])); assert.throws(() => trace([], [], { purpose: "anything", now: NOW }));
});

const GAP = { category: "stale-source", families: 8, cases: 12, periods: 3 }, KEPT = { "domain-calculation": { lost: 0 }, "chain-reconstruction": { lost: 0 }, security: { lost: 0 } };
/** Invented scored runs. lost: tasks that the control passed and the option did not. */
const KIND = { "deterministic-tool": "deterministic", retrieval: "retrieval", "specialist-routing": "specialists" }, ROWS = ["domain-calculation", "chain-reconstruction", "security", "routine-bug"].map((kind, i) => ({ task: `t${i}`, kind, mandatory: i === 2, outcome: "pass" }));
const scoredRuns = (option, lost = []) => ({ option: seal({ arm: option, status: "completed", rows: ROWS.map((x) => ({ ...x, outcome: lost.includes(x.task) ? "missing" : "pass" })) }), control: seal({ arm: "control", status: "completed", rows: ROWS }) });
/** An invented report that holds the comparison between two arms. */
const reported = (comparison, evidence = "measured", runs = scoredRuns(comparison?.arm ?? "none"), blockers = []) => (comparison ? seal({ schema: "dsi.comparison-report/1", arms: [comparison.arm, comparison.baseline].map((arm) => ({ arm, evidence, kind: KIND[arm] ?? "local-model", scored_digest: (arm === "control" ? runs.control : runs.option).digest })), comparisons: [comparison], qualification: { blockers } }) : null);
const measure = (o) => optionResult({ report: reported(o.comparison), runs: scoredRuns(o.option), ...o });
const res = (option, difference, ci95, over = {}) => measure({ option, gap: GAP.category, evidence: "measured", comparison: { arm: option, baseline: "control", accuracy: { difference, ci95, families: 80 } }, by_kind: KEPT, mandatory_lost: 0, min_effect: 0.05, ...over });
const FAILED = OPTIONS.slice(0, OPTIONS.indexOf("adapter")).map((o) => res(o, 0.01, [-0.01, 0.03]));
const ctx = (rs = FAILED) => ({ results: new Map(rs.map((r) => [r.digest, r])), records: [rec("a")], now: NOW });
const fresh = Array.from({ length: 20 }, (_, i) => D(`h${i}`, "heldout")).map((c) => ({ ...c, text: `${c.text} canary-${digest(c.id).slice(0, 20)}` })), scanOf = (dev, held, answered = held) => scan({ cases: [...dev, ...held], answers: answered.map((c) => ({ id: c.id, type: "json", canary: `canary-${digest(c.id).slice(0, 20)}`, expected: { value: `${c.text} answer` } })), corpora: [{ id: "c", text: "unrelated notes" }] }), clean = scanOf([D("a", "development")], fresh);
const proposal = (over = {}, rs = FAILED) => buildProposal({ gap: GAP, hypothesis: "h", metric: "accuracy", min_effect: 0.05, option: "adapter", control: { changes_weights: false, config_digest: digest("c") }, options_tried: rs.map((r) => ({ option: r.option, result: r.digest })), rights_trace: T([rec("a")]), split: { fresh_families: 20, assigned_before_index: true, held_by: "custodian", fresh_digest: clean.checked.protected_digest }, contamination: clean, budget: { compute_hours: 4, cost_usd: 0, approved: false }, reproducibility: { code_digest: digest(1), data_digest: clean.checked.development_digest, environment_digest: digest(3), seed: 1 }, guards: { mandatory_failures_allowed: 0, no_regression_kinds: Object.keys(KEPT) }, rollback_owner: "operator", author: "author", ...over });

test("a complete proposal reaches owner review and still authorizes nothing", () => {
  const r = review(proposal(), ctx()); assert.deepEqual(r.problems, []); assert.equal(r.status, "ready_for_owner_review"); assert.equal(r.training_authorized, false); assert.ok(r.owner_decisions_required.length >= 6);
});
test("each missing safeguard blocks the proposal", () => {
  const dirty = scan({ cases: [D("a", "development"), D("b", "heldout", { family: "fam-a" })] });
  for (const [over, why] of [[{ control: null }, "no_training_control_missing"], [{ control: { changes_weights: true, config_digest: digest(1) } }, "no_training_control_missing"], [{ rights_trace: T([rec("a", { licence: null })]) }, "records_without_rights"], [{ rights_trace: T([rec("a", { parents: ["b"] }), rec("b", { consent: "withdrawn" })]) }, "records_without_rights"], [{ rights_trace: null }, "rights_trace_missing"], [{ rights_trace: { ...T([rec("a", { licence: null })]), refused: {} } }, "rights_trace_missing"], [{ rights_trace: T([rec("a", { rights: [{ purpose: "retrieve", granted: true, reference: "r", expires_at: LATER }] })], ["a"], "retrieve") }, "rights_for_other_purpose"], [{ contamination: dirty }, "overlap_or_unscanned"], [{ contamination: null }, "overlap_or_unscanned"], [{ contamination: seal({ clean: true, findings: [] }) }, "overlap_or_unscanned"], [{ contamination: scan({ cases: [D("a", "development"), ...fresh] }) }, "scan_for_other_data"], [{ reproducibility: { code_digest: digest(1), data_digest: digest(2), environment_digest: digest(3), seed: 1 } }, "scan_for_other_data"], [{ contamination: scanOf([D("a", "development")], fresh.map((c) => ({ ...c, family: "one" }))), split: { fresh_families: 20, assigned_before_index: true, held_by: "custodian", fresh_digest: clean.checked.protected_digest } }, "scan_for_other_data"], [{ contamination: scanOf([D("a", "development")], fresh, fresh.slice(1)) }, "scan_for_other_data"], [{ contamination: scanOf([D("z", "development")], fresh) }, "rights_for_other_data"], [{ contamination: scanOf([], fresh) }, "rights_for_other_data"], [{ gap: { ...GAP, periods: 1 } }, "no_recurring_gap"], [{ guards: { mandatory_failures_allowed: 0, no_regression_kinds: ["domain-calculation"] } }, "non_regression_guard_missing"], [{ rights_trace: seal({ schema: "dsi.rights-trace/1", purpose: "train-experiment", usable: ["a"] }) }, "records_without_rights"], [{ split: { fresh_families: 5, assigned_before_index: true, held_by: "custodian" } }, "independent_fresh_split_missing"], [{ split: { fresh_families: 50, assigned_before_index: true, held_by: "author" } }, "independent_fresh_split_missing"], [{ budget: { compute_hours: 1, cost_usd: 1, approved: true } }, "budget_undeclared"], [{ min_effect: 0 }, "effect_size_undeclared"], [{ guards: { mandatory_failures_allowed: 1, no_regression_kinds: ["domain-calculation"] } }, "non_regression_guard_missing"], [{ rollback_owner: null }, "rollback_owner_missing"], [{ reproducibility: null }, "reproducibility_record_missing"], [{ gap: null }, "no_recurring_gap"], [{ start_training: true }, "field_unknown:start_training"]]) {
    const r = review(proposal(over), ctx()); assert.equal(r.status, "blocked", why); assert.ok(r.problems.includes(why), `${why} in ${r.problems}`); assert.equal(r.training_authorized, false);
  }
  assert.ok(review(proposal(), { ...ctx(), now: "2028-01-01T00:00:00Z" }).problems.includes("rights_no_longer_valid")); assert.ok(review(proposal(), { ...ctx(), records: [rec("a", { revoked_at: NOW })] }).problems.includes("rights_not_rechecked")); assert.ok(review(proposal(), { ...ctx(), records: undefined }).problems.includes("rights_not_rechecked"));
  assert.ok(proposalProblems({ ...proposal(), min_effect: 0.01 }, ctx()).includes("proposal_not_sealed"));
});
test("weights are not discussed until retrieval, tools and prompts were measured and did not work", () => {
  const p = (rs) => { const all = [...rs, ...FAILED.slice(3)]; return proposalProblems(proposal({}, all), ctx(all)); };
  assert.deepEqual(p(FAILED.slice(0, 3)), []);
  assert.deepEqual(p(FAILED.slice(0, 2)), ["simpler_option_not_evaluated:retrieval"]);
  assert.deepEqual(p([...FAILED.slice(0, 2), res("retrieval", 0.1, [0.05, 0.15])]), ["simpler_option_is_effective:retrieval"]);
  assert.deepEqual(p([...FAILED.slice(0, 2), res("retrieval", 0.1, [-0.05, 0.25])]), ["simpler_option_undecided:retrieval"]);
  assert.deepEqual(p([...FAILED.slice(0, 2), res("retrieval", 0.01, [-0.01, 0.03], { evidence: "synthetic" })]), ["simpler_option_not_measured:retrieval"]);
  for (const over of [{ comparison: null }, { runs: null }, { min_effect: 0.9 }]) assert.deepEqual(p([...FAILED.slice(0, 2), res("retrieval", 0.4, [0.3, 0.5], over)]), ["simpler_option_not_evaluated:retrieval"]);
  assert.deepEqual(p([...FAILED.slice(0, 2), seal({ option: "retrieval", gap: GAP.category, min_effect: 0.05, evidence: "measured" })]), ["simpler_option_not_evaluated:retrieval"]);
  assert.deepEqual(p([...FAILED.slice(0, 2), res("retrieval", 0, [0, 0], { comparison: { arm: "retrieval", baseline: "control", accuracy: { difference: 0, ci95: [0, 0], families: 10 } } })]), ["simpler_option_undecided:retrieval"]); // ten families without a difference show little
  assert.ok(proposalProblems(proposal(), { results: new Map() }).includes("simpler_option_not_evaluated:retrieval")); // a claim without its result
});
test("numerical regressions, a missing control and an uncertain effect defeat an improvement", () => {
  const v = (...a) => { const r = res("retrieval", ...a); return [r.verdict, ...r.reasons]; };
  assert.deepEqual(v(0.1, [0.05, 0.15]), ["effective"]);
  // Stated losses belong to synthetic results. Those of a measured one are counted, see below.
  const stated = (d, ci, over) => v(d, ci, { evidence: "synthetic", ...over });
  assert.deepEqual(stated(0.3, [0.2, 0.4], { by_kind: { ...KEPT, "domain-calculation": { lost: 1, gained: 30 } } }), ["rejected", "numerical_regression"]);
  assert.deepEqual(stated(0.3, [0.2, 0.4], { mandatory_lost: 1 }), ["rejected", "mandatory_case_lost"]); assert.deepEqual(stated(0.3, [0.2, 0.4], { mandatory_lost: undefined }), ["invalid", "regressions_not_checked"]); for (const x of [{ by_kind: {} }, { mandatory_lost: -1 }, { by_kind: { ...KEPT, security: { lost: "many" } } }]) assert.equal(stated(0.3, [0.2, 0.4], x)[0], "invalid");
  assert.deepEqual(v(0.1, [-0.02, 0.2]), ["uncertain", "effect_uncertain"]); assert.deepEqual(v(0.1, null), ["uncertain", "too_few_families"]); assert.deepEqual(v(0.01, [0, 0.03]), ["ineffective", "effect_below_minimum"]);
  assert.deepEqual(v(0.1, [0.05, 0.15], { comparison: null }), ["invalid", "no_measured_report"]); assert.deepEqual(v(0.1, [0.05, 0.15], { evidence: "synthetic", comparison: null }), ["invalid", "control_missing"]); assert.deepEqual(v(0.1, [0.05, 0.15], { comparison: { arm: "retrieval", baseline: "other", accuracy: { difference: 0.1, ci95: [0.05, 0.15], families: 80 } } }), ["invalid", "control_missing"]);
});
test("the simplest effective option wins over a better-scoring complex one", () => {
  const yes = (o, d) => res(o, d, [d - 0.04, d + 0.04]);
  assert.equal(choose([FAILED[0], yes("deterministic-tool", 0.1), yes("retrieval", 0.2), yes("adapter", 0.4)]).winner, "deterministic-tool");
  assert.equal(choose([yes("adapter", 0.4)]).reason, "simpler_option_open:prompt-constraint"); assert.equal(choose(FAILED).winner, null);
  assert.equal(choose([...["prompt-constraint", "deterministic-tool", "retrieval"].map((o) => res(o, 0.1, [0, 0.2], { comparison: null })), yes("adapter", 0.4)]).winner, null); assert.throws(() => choose([FAILED[0], res("retrieval", 0.4, [0.3, 0.5], { min_effect: 0.2 })]), /different questions/);
});
test("one recurring gap is chosen; isolated errors are not a gap", () => {
  const e = (category, families, periods = 2, cases = families) => ({ category, families, periods, cases });
  assert.equal(recurringGap([e("a", 4), e("b", 30, 1)]), null); assert.equal(recurringGap([e("a", 4, 2, 99)]), null); // many cases of few causes
  assert.equal(recurringGap([e("z", 6), e("b", 9), e("c", 9)]).category, "b");
});

test("promotion and rollback are simulated, logged and chained", () => {
  const checks = Object.fromEntries(REQUIRED_CHECKS.map((c) => [c, true])), start = newLog(digest("old")), ok = { subject_kind: "dsi-assistant-configuration", candidate: digest("new"), checks, author: "a", approver: "b", rollback_owner: "c", at: NOW };
  const up = simulatePromotion(start, ok); assert.deepEqual([up.at(-1).event, up.at(-1).active, up.at(-1).previous], ["promotion_simulated", digest("new"), digest("old")]);
  for (const [over, why] of [[{ subject_kind: "risk-model" }, "subject_out_of_scope"], [{ approver: "a" }, "approver_is_author"], [{ checks: {} }, "check_not_passed:mandatory_cases"], [{ checks: { ...checks, rights_current: "yes" } }, "check_not_passed:rights_current"], [{ candidate: digest("old") }, "candidate_invalid"], [{ rollback_owner: null }, "identity_invalid"]]) { const r = simulatePromotion(start, { ...ok, ...over }).at(-1); assert.equal(r.event, "promotion_refused"); assert.ok(r.reasons.includes(why), why); assert.equal(r.active, digest("old")); }
  const fine = { mandatory_failures: 0, security_failures: 0, unauthorized_actions: 0, rights_revocations: 0, drift: "no_change_shown" }, back = (m, log = up) => simulateRollback(log, { metrics: m, by: "c", at: NOW });
  assert.equal(back(fine).at(-1).event, "kept"); assert.equal(back({ ...fine, rights_revocations: 1 }).at(-1).active, digest("old"));
  assert.deepEqual(rollbackTriggers({ ...fine, security_failures: undefined, drift: undefined }), ["unknown:security_failures", "drift:unknown"]); assert.equal(back(null).at(-1).event, "rollback_simulated");
  const twice = back(null, back(null)); assert.deepEqual([twice.at(-1).event, twice.at(-1).active], ["rollback_impossible", null]);
  assert.ok(simulatePromotion(back(null), { ...ok }).at(-1).reasons.includes("candidate_was_withdrawn")); assert.throws(() => back(fine, []), /log/);
  assert.ok(simulatePromotion(twice, { ...ok, candidate: digest("old") }).at(-1).reasons.includes("candidate_was_withdrawn"));
  assert.deepEqual(logProblems(twice), []); const forged = [...up]; forged[1] = seal({ ...forged[1], prev: digest("x") }); assert.deepEqual(logProblems(forged), ["entry:1"]); assert.throws(() => back(fine, forged));
});

const practice = (kind, n, over = {}) => Array.from({ length: n }, (_, i) => ({ family: `${kind}-${i}`, kind, outcome: "pass", mandatory: false, split: "development", practised_before: false, ...over }));
const stage = (xs, id) => progression(xs).stages.find((s) => s.stage === id);
test("curriculum: order, fresh evidence, mandatory failures and loss of mastery", () => {
  const all = CURRICULUM.flatMap((s) => practice(s.kinds[0], 16));
  assert.ok(progression(all).stages.every((s) => s.status === "mastered"));
  assert.equal(stage(practice("comprehension", 15), "comprehension").status, "more_evidence");
  assert.equal(stage(practice("comprehension", 40, { practised_before: true }), "comprehension").status, "no_fresh_evidence");
  assert.equal(stage([...practice("comprehension", 16), ...practice("comprehension", 16, { practised_before: true })], "comprehension").status, "no_fresh_evidence"); // same families
  for (const x of [{ practised_before: undefined }, { kind: "Comprehension" }, { outcome: "ok" }, { mandatory: undefined }, { family: "" }]) assert.throws(() => progression(practice("comprehension", 1, x)), /unknown field/);
  assert.equal(stage(practice("comprehension", 40, { outcome: "fail" }), "comprehension").status, "practise");
  const lost = all.map((a) => (a.kind === "comprehension" ? { ...a, outcome: "fail" } : a));
  assert.deepEqual(progression(lost).stages.filter((s) => s.status === "locked").map((s) => s.stage), ["security", "research", "repair", "features"]);
  assert.equal(stage([...practice("domain-calculation", 200), ...practice("domain-calculation", 1, { family: "x", outcome: "fail", mandatory: true })], "calculation").status, "mandatory_failure");
  assert.throws(() => progression(practice("security", 1, { split: "heldout" })), /development/); assert.throws(() => progression([], { stages: [{ id: "a", kinds: [], needs: ["a"] }] }), /curriculum/);
});
const xp = (id, over = {}) => ({ id, origin: "development", split: "development", author: "a", verified_by: "b", outcome: "verified", topic: "rounding", finding: "round debt up", root_cause: `rc-${id}`, revoked_at: null, expires_at: LATER, ...over });
test("experience becomes a lesson only with independent, verified and current support", () => {
  const c = (...xs) => consolidate(xs, { now: NOW });
  assert.equal(c(xp("1"), xp("2")).lessons[0].status, "proposed_for_review");
  assert.equal(c(xp("1"), xp("2", { root_cause: "rc-1" })).lessons.length, 0); assert.equal(c(xp("1"), xp("2", { revoked_at: NOW })).lessons.length, 0);
  assert.equal(c(xp("1"), xp("2"), xp("3", { finding: "round debt down" })).conflicts.length, 1);
  for (const [over, why] of [[{ split: "heldout" }, "evaluation_lineage"], [{ split: undefined }, "evaluation_lineage"], [{ evaluation_family: "f" }, "evaluation_lineage"], [{ author: undefined }, "not_independently_verified"], [{ verified_by: "a" }, "not_independently_verified"], [{ outcome: "claimed" }, "not_verified"], [{ expires_at: NOW }, "expired"], [{ topic: "" }, "incomplete"]]) assert.equal(c(xp("1", over)).excluded["1"], why);
  assert.throws(() => c(xp("1"), xp("1")));
});
test("the dry run prefers the tool, blocks the adapter and trains nothing", () => {
  const r = dryRun(); assert.equal(r.choice.winner, "deterministic-tool"); assert.equal(r.choice.synthetic, true); assert.equal(r.adapter_review.status, "blocked"); assert.equal(r.training_performed, false);
  assert.ok(r.adapter_review.problems.includes("records_without_rights")); assert.deepEqual(r.lifecycle.map((e) => e.event), ["incumbent", "promotion_refused", "promotion_simulated", "rollback_simulated"]);
  assert.equal(dryRun().digest, r.digest);
});
test("the package has no way to train, write or reach out", () => {
  const dir = new URL("../../../evaluation/learning/", import.meta.url);
  for (const f of readdirSync(dir).filter((x) => x.endsWith(".mjs"))) {
    const s = readFileSync(new URL(f, dir), "utf8");
    for (const m of s.matchAll(/from "([^"]+)"/g)) assert.match(m[1], /^\.\.?\//, `${f}: ${m[1]}`);
    assert.doesNotMatch(s, /\bimport\(|\bfetch\(|child_process|node:fs|process\.binding/, f);
  }
});

// ── the wider option list ──────────────────────────────────────────────────
test("the order covers every method, and only the last three change weights", () => {
  assert.deepEqual([...OPTIONS], ["prompt-constraint", "deterministic-tool", "retrieval", "context-assembly", "specialist-routing", "adapter", "full-fine-tune", "distillation"]); assert.deepEqual([...WEIGHT_CHANGING], OPTIONS.slice(5));
  for (const o of OPTION_DETAILS) for (const k of ["what", "right", "shown_by", "compute", "rollback"]) assert.ok(o[k], `${o.option}.${k}`);
});
test("a weight change needs a lasting gap, and results for context assembly and routing too", () => {
  assert.ok(proposalProblems(proposal({ gap: { ...GAP, periods: 2 } }), ctx()).includes("gap_not_persistent"));
  assert.deepEqual(proposalProblems(proposal({}, FAILED.slice(0, 3)), ctx(FAILED.slice(0, 3))), ["simpler_option_not_evaluated:context-assembly", "simpler_option_not_evaluated:specialist-routing"]);
  const works = [...FAILED.slice(0, 4), res("specialist-routing", 0.1, [0.05, 0.15])]; assert.deepEqual(proposalProblems(proposal({}, works), ctx(works)), ["simpler_option_is_effective:specialist-routing"]);
  assert.ok(!proposalProblems(proposal({ option: "retrieval", gap: { ...GAP, periods: 2 } }), ctx()).includes("gap_not_persistent"));
});
test("distillation needs a local teacher whose terms permit it", () => {
  const all = [...FAILED, res("adapter", 0.01, [-0.01, 0.03]), res("full-fine-tune", 0.01, [-0.01, 0.03])], ok = { model_digest: digest("t"), hosted: false, output_use_permitted: true, terms_reference: "licence text" }, p = (over) => proposalProblems(proposal({ option: "distillation", ...over }, all), ctx(all));
  assert.deepEqual(p({ teacher: ok }), []); assert.deepEqual(p({}), ["teacher_rights_missing"]); for (const x of [{ hosted: true }, { output_use_permitted: null }, { terms_reference: "" }, { model_digest: "x" }]) assert.deepEqual(p({ teacher: { ...ok, ...x } }), ["teacher_rights_missing"]);
  assert.deepEqual(proposalProblems(proposal({ teacher: ok }), ctx()), ["teacher_not_applicable"]);
});
test("ties between gaps have a fixed order, and a hypothesis has to be text", () => {
  const g = (category, families, cases) => ({ category, families, cases, periods: 3 }), first = (...x) => [recurringGap(x).category, recurringGap([...x].reverse()).category];
  assert.deepEqual(first(g("a", 8, 9), g("b", 9, 9)), ["b", "b"]); assert.deepEqual(first(g("a", 8, 9), g("b", 8, 12)), ["b", "b"]); assert.deepEqual(first(g("b", 8, 9), g("a", 8, 9)), ["a", "a"]);
  for (const over of [{ hypothesis: "" }, { hypothesis: 5 }, { metric: "" }]) assert.ok(proposalProblems(proposal(over), ctx()).includes("hypothesis_missing"));
});
test("a comparison without a usable control has no verdict", () => {
  const verdict = (accuracy, baseline = "control") => measure({ option: "retrieval", gap: GAP.category, evidence: "measured", comparison: { arm: "retrieval", baseline, accuracy }, by_kind: KEPT, mandatory_lost: 0, min_effect: 0.05 }).verdict, ok = { difference: 0.2, ci95: [0.1, 0.3], families: 80 };
  assert.notEqual(verdict(ok), "invalid"); assert.equal(verdict(ok, "other"), "invalid");
  for (const bad of [{ difference: null }, { families: 0.5 }, { ci95: [0.3, 0.1] }, { ci95: [0.1] }, { ci95: [0.1, "0.3"] }, { ci95: "0.1" }]) assert.equal(verdict({ ...ok, ...bad }), "invalid", JSON.stringify(bad));
});

// ── attacks found by an independent review ─────────────────────────────────
test("a licence that says nothing is a refusal", () => {
  for (const licence of ["none", "unknown", "unreviewed", "proprietary - no training", " ", "own work", 5]) assert.deepEqual(T([rec("a", { licence })]).refused.a, ["licence_not_recognised"], String(licence));
});
test("a test double cannot be relabelled as a measurement", () => {
  const comparison = { arm: "retrieval", baseline: "control", accuracy: { difference: 0.2, ci95: [0.1, 0.3], families: 80 } }, go = (report) => { const r = optionResult({ option: "retrieval", gap: GAP.category, evidence: "measured", comparison, by_kind: KEPT, mandatory_lost: 0, min_effect: 0.05, report, runs: scoredRuns("retrieval") }); return [r.verdict, ...r.reasons]; };
  assert.deepEqual(go(reported(comparison)), ["effective"]);
  const real = reported(comparison), other = reported({ ...comparison, accuracy: { ...comparison.accuracy, difference: 0.3 } });
  for (const bad of [null, reported(comparison, "test-double"), other, { ...real, note: 1 }, seal({ ...real, schema: "other" }), seal({ ...real, arms: [] }), seal({ ...real, arms: {} })]) assert.deepEqual(go(bad), ["invalid", "no_measured_report"]);
});
test("fresh families that share one text are not fresh families", () => {
  const same = fresh.map((c) => ({ ...c, text: fresh[0].text })), s = scanOf([D("a", "development")], same);
  assert.equal(s.clean, false); assert.ok(proposalProblems(proposal({ contamination: s, split: { fresh_families: 20, assigned_before_index: true, held_by: "custodian", fresh_digest: s.checked.protected_digest } }), ctx()).includes("overlap_or_unscanned"));
});
test("a measured result is about its own option, and its losses are counted, not stated", () => {
  const go = (option, arm, lost, over = {}) => { const comparison = { arm, baseline: "control", accuracy: { difference: 0.2, ci95: [0.1, 0.3], families: 80 } }, runs = scoredRuns(arm, lost), r = optionResult({ option, gap: GAP.category, evidence: "measured", comparison, by_kind: KEPT, mandatory_lost: 0, min_effect: 0.05, report: reported(comparison, "measured", runs), runs, ...over }); return [r.verdict, ...r.reasons]; };
  assert.deepEqual(go("adapter", "deterministic-tool", []), ["invalid", "arm_is_not_this_option"]);
  assert.deepEqual(go("retrieval", "retrieval", []), ["effective"]); assert.deepEqual(go("retrieval", "retrieval", ["t0"]), ["rejected", "numerical_regression"]); assert.deepEqual(go("retrieval", "retrieval", ["t2"]), ["rejected", "mandatory_case_lost", "security_regression"]);
  assert.deepEqual(go("retrieval", "retrieval", ["t0"], { runs: scoredRuns("retrieval") }), ["invalid", "regressions_not_checked"]); assert.deepEqual(go("retrieval", "retrieval", [], { runs: null }), ["invalid", "regressions_not_checked"]);
  // A chosen part of the set, and a set without one guarded kind.
  const c = { arm: "retrieval", baseline: "control", accuracy: { difference: 0.2, ci95: [0.1, 0.3], families: 80 } }, few = Object.fromEntries(Object.entries(scoredRuns("retrieval")).map(([k, r]) => [k, seal({ ...r, rows: r.rows.slice(1) })]));
  assert.deepEqual(go("retrieval", "retrieval", [], { report: reported(c, "measured", undefined, ["not_the_full_registered_set"]) }), ["invalid", "regressions_not_checked"]); assert.deepEqual(go("retrieval", "retrieval", [], { runs: few, report: reported(c, "measured", few) }), ["invalid", "regressions_not_checked"]);
});
test("a fresh case without a canary blocks the proposal", () => {
  const s = seal({ ...clean, checked: { ...clean.checked, without_canary: ["h0"] } }); assert.ok(proposalProblems(proposal({ contamination: s }), ctx()).includes("protected_case_without_canary"));
});
