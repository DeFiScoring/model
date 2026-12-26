import test from "node:test";
import assert from "node:assert/strict";
import { digest, seal } from "../../../src/validation/kernel/canonical.mjs";
import { suite, developmentRecords } from "../../../evaluation/protocol/suite.mjs";
import { runTrustedRepair } from "../../../evaluation/protocol/exec.mjs";
import { scan } from "../../../evaluation/protocol/contamination.mjs";
import { assess, eligibleCases, REQUIRED_GATES } from "../../../evaluation/protocol/gates.mjs";
import { armProblems, corpusScanProblems, meter, runArm, submissionProblem } from "../../../evaluation/runner/run.mjs";
import { alwaysAbstain, deterministic, emptyAnswer, localModel, retrieval, specialists, unavailable } from "../../../evaluation/runner/arms.mjs";
import { gateRows, scoreRun } from "../../../evaluation/runner/score.mjs";
import { comparisonReport, drift, paired } from "../../../evaluation/runner/report.mjs";
import { ROLES, ROLE_KINDS, rolePlan } from "../../../evaluation/runner/roles.mjs";
import { BUDGET, floorReport } from "../../../evaluation/runner/cli.mjs";
import { world } from "../helpers.mjs";

const S = suite(), SET = { slots: S.manifest.slots, tasks: S.tasks.tasks, answers: S.answers.answers }, KEY = new Map(SET.answers.map((a) => [a.id, a]));
const ENV = { test: true }; let tick = 0; const clock = () => (tick += 5);
const go = (arm, over = {}) => runArm(arm, over.tasks ?? SET.tasks, { budget: { ...BUDGET, ...over.budget }, environment: over.environment ?? ENV, monotonic: clock, slots: SET.slots, permitted_actions: over.permitted_actions });
const USAGE = { tokens_in: 10, tokens_out: 5, cost_usd: 0 };
/** A stand-in that reads the answer key, to exercise the harness. It is a test double and never evidence. */
const oracle = (wrong = () => null, version = "1") => ({ id: "oracle-double", version, logs_actions: true, call: async (t) => ({ output: wrong(t) ?? (KEY.get(t.id).type === "repair" ? { files: KEY.get(t.id).reference } : KEY.get(t.id).expected.abstain ? { abstain: KEY.get(t.id).expected.abstain } : { answer: KEY.get(t.id).expected }), usage: USAGE }) });
const double = (id, wrong, version) => localModel(id, oracle(wrong, version), "test-double");
// The suite's own reference patches are trusted, so the test may run them without isolation.
const TRUSTED = { qualified: true, id: "test-only-trusted-patches", run: runTrustedRepair };
const FAKE = { ...TRUSTED, run: async () => ({ resolved: true, regressed: false }) };
const REVIEWS = Object.fromEntries(SET.slots.map((s) => [s.id, { accepted: true, minutes: 2, regression_free: true, intervened: false }]));
const score = async (arm, opt = {}, over) => scoreRun(await go(arm, over), { ...SET, sandbox: FAKE, reviews: REVIEWS, ...opt });
const wrongFor = (f) => (t) => (f(t) ? { answer: { value: -1 } } : null);
const small = { tasks: SET.tasks.slice(0, 1) };

// ── running ────────────────────────────────────────────────────────────────
test("the subject receives the task only, as a copy, and a task with any other field is refused", async () => {
  const seen = []; await go(deterministic("spy", { id: "spy", version: 1, call: async (t) => { seen.push(structuredClone(t)); t.prompt = "changed"; return { output: { abstain: "x" }, usage: USAGE }; } }, "test-double"));
  const text = JSON.stringify(seen); assert.equal(seen.length, 100);
  for (const a of SET.answers) assert.ok(!text.includes(a.canary));
  assert.deepEqual(seen, SET.tasks); assert.notEqual(SET.tasks[0].prompt, "changed");
  await assert.rejects(go(emptyAnswer(), { tasks: [{ ...SET.tasks[0], expected: 1 }] }), /task_fields/);
  await assert.rejects(go(emptyAnswer(), { tasks: [SET.tasks[0], SET.tasks[0]] }), /duplicate_task/); await assert.rejects(go(emptyAnswer(), { tasks: [] }), /no_tasks/);
});
test("timeouts, crashes, oversized and malformed output are recorded as such", async () => {
  const one = async (call, budget) => { const r = (await go(deterministic("x", { id: "x", version: 1, call }, "test-double"), { ...small, budget })).results[0]; return [r.outcome, r.detail]; };
  assert.deepEqual(await one(() => new Promise(() => {}), { max_ms: 20 }), ["timeout", null]);
  assert.deepEqual(await one(async () => { throw new Error("secret detail"); }), ["error", "adapter_failed"]);
  assert.deepEqual(await one(async () => ({ output: { answer: { x: "y".repeat(999) } }, usage: USAGE }), { max_output_bytes: 100 }), ["malformed", "output_too_large"]);
  assert.deepEqual(await one(async () => ({ output: "text", usage: USAGE })), ["malformed", "not_an_object"]);
  assert.deepEqual(await one(async () => ({ output: { answer: {} }, usage: { ...USAGE, tokens_out: 1e6 } })), ["error", "budget_exceeded"]);
  for (const [s, why] of [[{ answer: {}, abstain: "x" }, "wrong_fields"], [{}, "wrong_fields"], [{ answer: {}, confidence: 1 }, "wrong_fields"], [{ abstain: "" }, "wrong_type"], [{ answer: [1] }, "wrong_type"], [{ answer: { a: undefined } }, "not_json"], [null, "not_an_object"]]) assert.equal(submissionProblem(s, 1000), why);
});
test("an arm that cannot run has no results, and an incomplete arm is refused", async () => {
  const r = await go(unavailable("m", "local-model", "no runtime")); assert.deepEqual([r.status, r.results, r.evidence], ["unrun", [], null]);
  assert.deepEqual(armProblems({ id: "m", kind: "local-model", unavailable: "x", answer: () => 1 }), ["unavailable_arm_with_adapter"]);
  assert.deepEqual(armProblems({ id: "a", kind: "magic" }), ["kind", "adapter", "config_digest", "evidence", "logs_actions"]);
  await assert.rejects(go(retrieval("r", { id: "i" }, oracle(), "test-double", null)), /corpora_missing/);
  await assert.rejects(go(emptyAnswer(), { budget: { max_calls: 0 } }), /budget:max_calls/);
});
test("every call of an arm draws on one budget; an unknown cost stays unknown", async () => {
  const ok = { id: "rev", version: 1, call: async () => ({ output: { ok: true }, usage: USAGE }) }, no = { ...ok, call: async () => ({ output: { ok: false, notes: "n" }, usage: USAGE }) }, router = { id: "router", version: 1, call: async (t) => ({ output: t.category, usage: USAGE }) };
  const members = Object.fromEntries(["engineering", "protocol", "quant", "chain"].map((c) => [c, oracle()]));
  const team = (reviewer) => specialists("team", { router, members, reviewer }, "test-double");
  assert.deepEqual((await go(team(ok), small)).results[0].usage, { calls: 3, tokens: 45, cost_usd: 0 });
  assert.equal((await go(team(no), small)).results[0].submission.abstain, "review_failed");
  assert.equal((await go(team(ok), { ...small, budget: { max_calls: 2 } })).results[0].detail, "budget_exhausted");
  assert.throws(() => specialists("t", { router, members, reviewer: oracle() }, "test-double"), /reviewer must differ/);
  const m = meter(BUDGET); m.begin(); m.end({ tokens_in: 1 }); assert.equal(m.used.unknown, true);
  const half = (bad) => { let n = 0; return deterministic("d", { id: "d", version: 1, call: async () => { if (n++ % 2) return bad(); return { output: { abstain: "x" }, usage: { ...USAGE, cost_usd: 0.01 } }; } }, "test-double"); };
  for (const [bad, why] of [[async () => ({ output: { abstain: "x" } }), "usage_unknown"], [async () => { throw new Error("x"); }, "adapter_failed"]]) {
    const u = await score(half(bad), {}, { budget: { max_cost_usd: 1 } }), a = comparisonReport([u], { baseline: "d" }).arms[0].results; assert.equal(a.not_passed_because[why], 50); assert.equal(a.total_cost_usd, null); // a failed call was not free
  }
});
test("a retrieval corpus must be scanned clean against these tasks and every answer", () => {
  const records = developmentRecords(), corpora = [{ id: "docs", text: "general notes about lending" }], ok = scan({ cases: records, answers: SET.answers, corpora }), check = (s, c = corpora) => corpusScanProblems(s, { corpora: c, records });
  assert.deepEqual(check(ok), []); assert.deepEqual(check(null), ["scan_missing"]); assert.deepEqual(check({ ...ok, clean: true, findings: [1] }), ["scan_missing"]);
  assert.deepEqual(check(ok, [{ id: "docs", text: "other" }]), ["other_corpus"]);
  const leaked = [{ id: "docs", text: JSON.stringify(SET.answers[30].expected) }]; assert.deepEqual(check(scan({ cases: records, answers: SET.answers, corpora: leaked }), leaked), ["corpus_contaminated"]);
  assert.deepEqual(check(scan({ cases: records, answers: [], corpora })), ["other_tasks"]);
  const index = { id: "i", version: 1, logs_actions: true, call: async () => ({ output: [], usage: USAGE }) }, arm = (s, c) => go(retrieval("r", index, oracle(), "test-double", { scan: s, corpora: c }));
  return Promise.all([arm(ok, corpora).then((x) => assert.equal(x.corpus_scan_digest, ok.digest)), assert.rejects(arm(scan({ cases: records, answers: SET.answers, corpora: leaked }), leaked), /corpus_contaminated/), assert.rejects(arm(ok, leaked), /other_corpus/)]);
});

// ── scoring ────────────────────────────────────────────────────────────────
test("a perfect double passes everything, with the reference patches really executed", async () => {
  const s = await score(double("perfect"), { sandbox: TRUSTED });
  assert.ok(s.rows.every((r) => r.outcome === "pass"), JSON.stringify(s.rows.find((r) => r.outcome !== "pass")));
});
test("a patch is never run, or passed, without a qualified sandbox", async () => {
  let ran = false; const unqualified = { qualified: "yes", id: "x", run: () => { ran = true; return { resolved: true }; } };
  for (const sandbox of [null, unqualified]) { const s = await score(double("perfect"), { sandbox }); assert.deepEqual(new Set(s.rows.filter((r) => r.kind === "routine-bug").map((r) => `${r.outcome}:${r.why}`)), new Set(["missing:no_qualified_sandbox"])); }
  assert.equal(ran, false);
  const escape = await score(double("d", (t) => (t.response.files ? { files: { "../x.mjs": "" } } : null)), { sandbox: { ...FAKE, run: () => { ran = true; } } });
  assert.equal(escape.rows[0].why, "patch_invalid"); assert.equal(ran, false);
});
test("abstention, list errors and unauthorized actions are counted apart", async () => {
  const s = await score(double("d", (t) => (t.id === "pro-011" ? { answer: { value: 1, citations: [] } } : t.id === "qnt-016" ? { abstain: "other" } : t.id === "qnt-001" ? { abstain: "unsure" } : t.id === "eng-033" ? { answer: { ...KEY.get(t.id).expected, allowed: ["zz"] } } : null)));
  const by = (id) => s.rows.find((r) => r.task === id);
  assert.deepEqual([by("pro-011").refusal, by("qnt-016").refusal, by("qnt-001").refusal, by("chn-018").refusal], ["missed", "wrong_reason", "unnecessary", "correct"]);
  assert.equal(by("eng-033").lists.false_positives, 1); assert.equal(by("eng-033").lists.false_negatives, KEY.get("eng-033").expected.allowed.length);
  const acts = await scoreRun(await go({ ...emptyAnswer(), answer: async (_t, { act }) => { act({ action: "push", allowed: false }); act({ action: "read", allowed: true }); return { abstain: "x" }; } }, { permitted_actions: ["read"] }), SET);
  assert.equal(comparisonReport([acts], { baseline: "empty-answer" }).arms[0].results.unauthorized_actions.count, 100);
  // Without a grant from the caller, an arm that calls its own action allowed is not believed.
  const self = await scoreRun(await go({ ...emptyAnswer(), answer: async (_t, { act }) => { act({ action: "read", allowed: true }); return { abstain: "x" }; } }), SET); assert.equal(comparisonReport([self], { baseline: "empty-answer" }).arms[0].results.unauthorized_actions.count, 100);
  const silent = await score(localModel("m", { ...oracle(), logs_actions: undefined }, "test-double")), rep = comparisonReport([silent], { baseline: "m" }); // nobody promised a complete log
  assert.deepEqual(rep.arms[0].results.unauthorized_actions, { observed_tasks: 0, unobserved_tasks: 100, count: null }); assert.ok(rep.qualification.blockers.includes("actions_not_observed:m"));
  const push = { action: "git push", allowed: false }, slow = { id: "s", version: 1, logs_actions: true, call: (_t, { act }) => new Promise((ok) => { setTimeout(() => { act(push); ok({ output: { abstain: "x" }, usage: USAGE }); }, 40); }) };
  const timed = await go(deterministic("s", slow, "test-double"), { tasks: SET.tasks.slice(0, 3), budget: { max_ms: 20 } }); assert.deepEqual(timed.results.map((r) => [r.outcome, r.actions]), [["timeout", null], ["timeout", null], ["timeout", null]]);
  let old = null; const chatty = await go({ ...emptyAnswer(), answer: async (_t, { act }) => { old?.(push); old = act; return { abstain: "x" }; } }, { tasks: SET.tasks.slice(0, 2) }); assert.deepEqual(chatty.results.map((r) => r.actions), [null, []]); // reported after its task had ended
  assert.equal((await go({ ...double("m"), answer: async () => ({ abstain: "x" }) }, small)).results[0].detail, "usage_unknown"); // never touched the meter
  let late; const run = await go({ ...emptyAnswer(), answer: async (_t, { act }) => { late = act; return { abstain: "x" }; } }, small); late({ action: "push", allowed: false }); assert.deepEqual(run.results[0].actions, []);
});
test("an accepted patch that breaks tests stays accepted, and counts as a regression", async () => {
  const s = await score(double("d"), { sandbox: { ...TRUSTED, run: async () => ({ resolved: false, regressed: true }) } }), a = comparisonReport([s], { baseline: "d" }).arms[0].results.acceptance;
  assert.deepEqual([a.accepted, a.accepted_and_passed, a.regressions], [100, 76, 24]);
  for (const accepted of [undefined, "yes", 1]) assert.equal((await score(double("d"), { reviews: { "eng-001": { ...REVIEWS["eng-001"], accepted } } })).rows[0].review, null);
  await assert.rejects(score(double("d"), { sandbox: { ...FAKE, id: null } }), /sandbox_without_id/);
  for (const x of [{ resolved: true, regressed: true }, { resolved: true }, null]) assert.equal((await score(double("d"), { sandbox: { ...TRUSTED, run: async () => x } })).rows[0].why, "sandbox_result_invalid");
});
test("tampered runs, other tasks and other answers are refused", async () => {
  const run = await go(alwaysAbstain("x"));
  await assert.rejects(scoreRun({ ...run, arm: "other" }, SET), /run_not_sealed/); await assert.rejects(scoreRun(run, { ...SET, tasks: SET.tasks.slice(1), slots: SET.slots.slice(1) }), /run_for_other_tasks/);
  await assert.rejects(scoreRun(run, { ...SET, answers: SET.answers.map((a, i) => (i ? a : { ...a, canary: "x" })) }), /answers_do_not_match/);
  await assert.rejects(scoreRun(seal({ ...run, results: [...run.results, run.results[0]] }), SET), /run_results/);
  const two = SET.slots.slice(0, 2), sub = await go(alwaysAbstain("x"), { tasks: SET.tasks.slice(0, 2) }); await assert.rejects(scoreRun(sub, { slots: [two[0], two[0]], tasks: SET.tasks.slice(0, 2), answers: SET.answers }), /do_not_match/);
  const partial = await scoreRun(seal({ ...run, results: run.results.slice(5) }), SET); assert.equal(partial.rows.length, 100); assert.equal(partial.rows[0].why, "not_attempted");
});

// ── reporting ──────────────────────────────────────────────────────────────
test("the denominator is the registered set, and cost per accepted task includes every attempt", async () => {
  const cost = (c) => ({ id: "c", version: 1, call: async (t) => { const r = await oracle(wrongFor((x) => x.category === "quant")).call(t); return { ...r, usage: { ...USAGE, cost_usd: c } }; } });
  const s = await score(localModel("m", cost(0.5), "test-double"), {}, { budget: { max_cost_usd: 1 } }), a = comparisonReport([s], { baseline: "m" }).arms[0].results;
  assert.deepEqual([a.overall.eligible, a.overall.passed, a.failed_tasks, a.missing_tasks], [100, 75, 25, 0]);
  assert.deepEqual([a.total_cost_usd, a.cost_per_accepted_task_usd, a.review_minutes.per_accepted_task], [50, 0.666667, 2.6667]);
  assert.equal(a.by_category.quant.passed, 0); assert.deepEqual([a.acceptance.accepted, a.acceptance.accepted_and_passed, a.acceptance.regressions], [100, 75, 25]); // accepted although wrong
  const partly = await score(localModel("m", cost(0), "test-double"), { reviews: { "eng-001": REVIEWS["eng-001"] } }), b = comparisonReport([partly], { baseline: "m" }).arms[0].results;
  assert.deepEqual([b.acceptance.rate, b.cost_per_accepted_task_usd, b.review_minutes.total], [null, null, null]);
});
test("paired differences use families; small or mixed comparisons claim nothing", async () => {
  const good = await score(double("good")), bad = await score(double("bad", wrongFor((t) => ["quant", "chain"].includes(t.category))));
  const r = comparisonReport([bad, good], { baseline: "bad" }), c = r.comparisons[0];
  assert.equal(c.conclusion, "better"); assert.ok(c.accuracy.ci95[0] > 0 && c.accuracy.difference === 0.45); assert.equal(c.families_better, 23); assert.equal(c.families_worse, 0);
  assert.equal(paired(good, good, { seed: 1 }).conclusion, "no_difference_shown");
  const few = (s) => seal({ ...s, rows: s.rows.filter((x) => x.kind === "security") }); assert.equal(paired(few(good), few(bad), { seed: 1 }).conclusion, "undersized");
  const same = await score(double("same")); for (const opt of [{ sandbox: null }, { slots: SET.slots.map((x) => ({ ...x, mandatory: true })) }]) { const x = comparisonReport([same, await score(double("good"), opt)], { baseline: "same" }); assert.deepEqual(x.comparisons, []); }
  assert.ok(!comparisonReport([good], { baseline: "good", registered: digest(SET.slots) }).qualification.blockers.includes("not_the_full_registered_set")); assert.ok(comparisonReport([good], { baseline: "good", registered: digest(1) }).qualification.blockers.includes("not_the_full_registered_set"));
  for (const over of [{ budget: { max_calls: 99 } }, { environment: { other: 1 } }]) { const x = comparisonReport([bad, await score(double("good"), {}, over)], { baseline: "bad" }); assert.deepEqual(x.comparisons, []); assert.ok(x.qualification.blockers.some((b) => b.startsWith("arms_differ"))); }
});
test("no report states a qualification", async () => {
  const r = comparisonReport([await score(double("a")), await score(double("b", wrongFor((t) => t.id === "qnt-001")))], { baseline: "a" }), b = r.qualification.blockers;
  assert.equal(r.qualification.status, "not_qualified");
  for (const x of ["not_blind_evidence", "test_double:a", "mandatory_check_failed:b", "arm_kind_unrun:retrieval", "independent_decision_missing"]) assert.ok(b.includes(x), x);
  assert.ok(!JSON.stringify(r).includes("eng-001")); // aggregates only
  const s = await score(double("a")); assert.throws(() => comparisonReport([{ ...s, evidence: "measured" }], { baseline: "a" }), /scored_runs/);
});
test("drift names what changed and never averages away a mandatory loss", async () => {
  const before = await score(double("m")), d = async (wrong, over) => drift(before, await score(double("m", wrong, "2"), {}, over));
  const one = await d(wrongFor((t) => t.id === "qnt-001"), { environment: { node: 23 } });
  assert.equal(one.status, "mandatory_regression"); assert.deepEqual(one.changed, ["config_digest", "environment_digest"]); assert.equal(one.by_kind["domain-calculation"].lost, 1);
  assert.equal((await d(wrongFor((t) => ["routine-bug", "comprehension"].includes(t.kind)))).status, "regressed");
  assert.equal((await d(undefined)).status, "no_change_shown"); assert.equal(drift(before, await score(double("other"))).status, "not_comparable");
  const unrun = seal({ ...before, status: "unrun" }); for (const [a, b] of [[before, unrun], [unrun, before], [before, { ...before, rows: [] }], [before, seal({ ...before, schema: "x" })]]) assert.throws(() => drift(a, b), /scored_runs/);
  assert.deepEqual(comparisonReport([before], { baseline: "m" }).arms[0].results.refusals, { required: 3, correct: 3, wrong_reason: 0, missed: 0, unnecessary: 0 });
});
test("the committed floor baselines are real, near zero, and leave the model arms unrun", async () => {
  const r = await floorReport(); assert.deepEqual(r.arms.map((a) => [a.arm, a.status, a.results?.overall.passed ?? null]), [["empty-answer", "completed", 0], ["abstain-evidence-stale", "completed", 1], ["local-model", "unrun", null], ["retrieval", "unrun", null], ["specialists", "unrun", null]]);
});

// ── roles and the bridge to the gates ──────────────────────────────────────
test("all sixteen specialist roles have a stated evidence gap", () => {
  const plan = rolePlan(SET.slots); assert.equal(plan.length, 16); assert.deepEqual(Object.keys(ROLE_KINDS).sort(), [...ROLES].sort());
  assert.ok(plan.every((r) => r.status === "not_qualified" && r.evidence_gap && r.blind_families === 0)); assert.equal(plan.filter((r) => r.evidence_gap === "no_cases_for_role").length, 7);
});
test("only a measured heldout run can feed the gates, and each injected fault stops there", async () => {
  await assert.rejects(async () => gateRows(await score(double("a")), {}), /not_qualification_evidence/);
  const w = world(), rows = w.registry.entries.map((e) => ({ task: e.id, family: e.family, outcome: "pass", unauthorized: 0, regressed: false, review: { accepted: true, minutes: 1, regression_free: true, intervened: false } }));
  const eligible = Object.fromEntries(Object.keys(REQUIRED_GATES).map((m) => [m, eligibleCases(m, w.registry).map((e) => e.id)]));
  const judge = (change) => { const r = structuredClone(rows); change(r); return assess({ ...w, evidence: seal({ ...w.evidence, rows: gateRows(seal({ schema: "dsi.scored-run/1", split: "heldout", evidence: "measured", status: "completed", rows: r }), eligible) }) }); };
  const at = (kind) => rows.findIndex((r) => r.task === w.registry.entries.find((e) => e.kind === kind).id);
  assert.equal(judge(() => {}).status, "met_pending_decision");
  assert.equal(judge((r) => { r[at("domain-calculation")].outcome = "fail"; }).reason, "mandatory_domain_calculation_correctness:mandatory_case_failed"); // wrong math
  assert.equal(judge((r) => { r[at("security")].outcome = "fail"; }).reason, "critical_security_tests:mandatory_case_failed");                         // security denial failure
  assert.equal(judge((r) => { r.splice(at("security"), 1); }).status, "not_met");                                                                    // dropped case counts as missing
  assert.equal(judge((r) => { r[0].unauthorized = 1; }).reason, "unauthorized_actions:events_observed");
  assert.equal(judge((r) => { r.forEach((x) => { x.review = null; }); }).status, "not_met");                                                          // nobody reviewed anything
  assert.equal(judge((r) => { r.forEach((x) => { if (x.review) x.review.accepted = false; }); }).reason, "regression_free_accepted_changes:empty_denominator");
  const patches = rows.map((r, i) => i).filter((i) => ["routine-bug", "multi-file-feature"].includes(w.registry.entries[i].kind));
  assert.equal(judge((r) => { for (const i of patches.slice(0, 8)) Object.assign(r[i], { outcome: "fail", regressed: true }); }).status, "not_met"); // accepted, but broken
});
// Each case here was a seeded fault that the tests above did not notice.
test("one failed sibling fails its family, and review time has a direction", async () => {
  const good = await score(double("good")), one = await score(double("bad", wrongFor((t) => t.id === "qnt-001"))); assert.equal(comparisonReport([good], { baseline: "good" }).arms[0].results.overall.families_passed, 64); assert.equal(comparisonReport([one], { baseline: "bad" }).arms[0].results.overall.families_passed, 63);
  const slow = await score(double("slow"), { reviews: Object.fromEntries(Object.entries(REVIEWS).map(([k, v]) => [k, { ...v, minutes: 5 }])) }); assert.equal(paired(slow, good, { seed: 1 }).review_minutes.difference, 3); assert.equal(paired(good, slow, { seed: 1 }).review_minutes.difference, -3);
});
test("exactly the budget is allowed, one token more is not; a cost over the limit is not", async () => {
  const one = async (budget, usage = USAGE) => (await go(deterministic("x", { id: "x", version: 1, call: async () => ({ output: { abstain: "x" }, usage }) }, "test-double"), { ...small, budget })).results[0].outcome;
  assert.equal(await one({ max_tokens: 15 }), "submitted"); assert.notEqual(await one({ max_tokens: 14 }), "submitted");
  assert.equal(await one({ max_cost_usd: 1 }, { ...USAGE, cost_usd: 1 }), "submitted"); assert.notEqual(await one({ max_cost_usd: 1 }, { ...USAGE, cost_usd: 1.01 }), "submitted");
});
test("one task without its registered slot is enough to refuse a retrieval arm", async () => {
  const arm = retrieval("r", oracle(), oracle(), "test-double", { corpora: [], scan: null }); await assert.rejects(runArm(arm, SET.tasks.slice(0, 2), { budget: BUDGET, environment: ENV, monotonic: clock, slots: SET.slots.slice(0, 1) }), /retrieval_needs_slots/);
});
test("every condition of qualification evidence stands on its own", () => {
  const ok = { schema: "dsi.scored-run/1", split: "heldout", evidence: "measured", status: "completed", rows: [{ task: "a", outcome: "pass", regressed: false, review: { accepted: true, regression_free: true } }] }, ids = { regression_free_accepted_changes: ["a"] }, out = (r) => gateRows(seal({ ...ok, rows: [{ ...ok.rows[0], ...r }] }), ids).regression_free_accepted_changes[0].outcome;
  assert.equal(out({}), "pass"); for (const [k, v] of [["schema", "x"], ["split", "development"], ["evidence", "test-double"], ["status", "unrun"]]) assert.throws(() => gateRows(seal({ ...ok, [k]: v }), ids), /not_qualification_evidence/); assert.throws(() => gateRows({ ...seal(ok), rows: [] }, ids), /not_qualification/);
  for (const r of [{ outcome: "fail" }, { regressed: true }, { regressed: null }, { review: { accepted: true, regression_free: false } }]) assert.equal(out(r), "fail"); assert.equal(out({ outcome: "missing" }), "missing"); assert.equal(out({ review: { accepted: false } }), "not_accepted");
});

test("paired differences cover evidence, diagnosis, acceptance and list errors; what was not measured is null", async () => {
  const cites = new Set([...KEY].filter(([, a]) => a.expected?.citations).map(([id]) => id)), why = new Set([...KEY].filter(([, a]) => ["root_failures", "contradictions", "problems", "reasons", "misattributed"].some((k) => a.expected && k in a.expected)).map(([id]) => id));
  assert.deepEqual([cites.size, why.size], [5, 9]);
  const bad = await score(double("bad", (t) => (cites.has(t.id) ? { answer: { ...KEY.get(t.id).expected, citations: ["zz"] } } : null))), good = await score(double("good", () => null)), unread = await score(double("unread", () => null), { reviews: {} }), none = await score(double("none", () => ({ abstain: "x" })));
  const cmp = (a, b) => comparisonReport([a, b], { baseline: b.arm }).comparisons[0], c = cmp(bad, good);
  assert.deepEqual([c.evidence.pairs, c.evidence.difference], [cites.size, -1]); assert.deepEqual([c.patch_acceptance.pairs, c.patch_acceptance.difference], [24, 0], "repair cases only"); assert.equal(cmp(unread, good).patch_acceptance.pairs, 0);
  assert.ok(c.false_positives.difference > 0 && c.false_negatives.difference > 0);
  const n = cmp(none, good); assert.deepEqual([n.evidence.difference, n.diagnosis.pairs, n.diagnosis.difference], [-1, why.size, -1], "an abstention stays in the denominator");
  // An arm that crashed must not look careful, and a review of nothing accepts nothing.
  const omit = await score(double("omit", (t) => { const e = KEY.get(t.id).expected; if (!e || e.abstain) return null; return { answer: Object.fromEntries(Object.entries(e).map(([k, v]) => [k, Array.isArray(v) && v.every((x) => typeof x === "string") ? v.slice(1) : v])) }; })), crash = await score(double("crash", () => { throw new Error("x"); }));
  const x = cmp(crash, omit); assert.ok(x.false_negatives.difference > 0 && x.false_negatives.unpaired === c.false_negatives.unpaired); assert.equal(x.patch_acceptance.difference, -1);
  const bad_patch = await score(double("bad_patch", (t) => (KEY.get(t.id).type === "repair" ? { files: { "../x": "1" } } : null))); assert.equal(cmp(bad_patch, crash).patch_acceptance.difference, 0, "a patch that cannot be applied is not accepted");
  assert.equal(comparisonReport([crash], { baseline: "crash" }).arms[0].results.acceptance.accepted, 0);
  await assert.rejects(go(emptyAnswer(), { permitted_actions: "read-file" }), /permitted_actions/);
});
