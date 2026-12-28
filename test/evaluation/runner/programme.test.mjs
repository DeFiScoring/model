import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { digest, seal } from "../../../src/validation/kernel/canonical.mjs";
import { rng } from "../../../src/validation/kernel/prng.mjs";
import { buildIndex } from "../../../src/index/index.mjs";
import { codePool } from "../../../src/retrieval/code-pool.mjs";
import { createRetriever } from "../../../src/retrieval/retriever.mjs";
import { exclusionList } from "../../../src/knowledge/release/exclusion.mjs";
import { developmentRecords, suite } from "../../../evaluation/protocol/suite.mjs";
import { scan } from "../../../evaluation/protocol/contamination.mjs";
import { register, stageOf } from "../../../evaluation/protocol/stages.mjs";
import { deterministic, localModel, retrieval, specialists } from "../../../evaluation/runner/arms.mjs";
import { BUDGET, armsReport, statusTable, toolMember } from "../../../evaluation/runner/cli.mjs";
import { evidenceOf, gatewayModel, retrieverIndex, tableRouter, toolProcess } from "../../../evaluation/runner/members.mjs";
import { measures, repeatability } from "../../../evaluation/runner/measures.mjs";
import { comparisonReport } from "../../../evaluation/runner/report.mjs";
import { BENCHMARKS, assessRole, benchmarkProblems, casesOf, roleSuite } from "../../../evaluation/runner/role-suite.mjs";
import { runArm } from "../../../evaluation/runner/run.mjs";
import { scoreRun } from "../../../evaluation/runner/score.mjs";
import { runStage } from "../../../evaluation/runner/workflows.mjs";
import first from "../../../evaluation/runner/eval-answers/role-families.mjs";
import second from "../../../evaluation/runner/eval-answers/role-families-2.mjs";
import { adjudicate } from "../../../evaluation/runner/eval-answers/adjudicate.mjs";
import { rig, task as gatewayTask } from "../../inference/support.mjs";
import { D } from "../helpers.mjs";

const families = [...first, ...second];
const S = suite(), SET = { slots: S.manifest.slots, tasks: S.tasks.tasks, answers: S.answers.answers }, KEY = new Map([...SET.answers, ...roleSuite().answers].map((a) => [a.id, a])), D1 = "1".repeat(64);
const part = (ids) => { const at = ids.map((id) => SET.slots.findIndex((s) => s.id === id)); return { slots: at.map((i) => SET.slots[i]), tasks: at.map((i) => SET.tasks[i]), answers: at.map((i) => SET.answers[i]) }; };
let tick = 0, step = 5; const clock = () => (tick += step), go = (arm, set) => runArm(arm, set.tasks, { budget: BUDGET, environment: { test: true }, monotonic: clock, slots: set.slots });
const say = (a) => (typeof a.expected.abstain === "string" ? { abstain: a.expected.abstain } : { answer: a.expected }), USAGE = { tokens_in: 10, tokens_out: 5, cost_usd: 0 };
const double = (reply, usage = USAGE) => ({ id: "double", version: "1", logs_actions: true, call: async (t) => ({ output: reply(t, KEY.get(t.id)), usage }) });

// ── the third solution ─────────────────────────────────────────────────────
test("a third solution agrees with every public answer and with every family on new inputs", async () => {
  const r = await adjudicate({ per_family: 40 }); assert.deepEqual([r.calculations, r.repairs, r.disputed, r.disputed_families], [76, 24, [], []]); assert.equal(r.new_inputs, 1600); assert.equal(r.human_adjudication, "pending");
  assert.ok(SET.slots.every((s) => s.adjudication === "pending_independent_review"));
  const { patches } = JSON.parse(readFileSync(new URL("../../../evaluation/runner/eval-answers/repairs.v1.json", import.meta.url), "utf8")); assert.deepEqual((await adjudicate({ per_family: 1, patches: { ...patches, "eng-003": S.tasks.tasks[2].input.files } })).disputed, ["eng-003"]);
});

// ── arms ───────────────────────────────────────────────────────────────────
test("arm A runs for real; the model arms stay unrun and get no numbers", async () => {
  const set = part(["qnt-001", "pro-001", "eng-001", "chn-001"]), { report, measures: m } = await armsReport(set), by = Object.fromEntries(report.arms.map((a) => [a.arm, a]));
  assert.equal(by.tool.evidence, "measured"); assert.equal(by.tool.results.overall.passed, 3); assert.equal(by.tool.results.outcomes.abstained, 1, "a repair has no tool");
  for (const k of ["local-model", "retrieval", "specialists"]) { assert.deepEqual([by[k].status, by[k].results], ["unrun", null]); assert.equal(m.find((x) => x.arm === k).numbers, null); }
  assert.ok(report.qualification.blockers.includes("not_blind_evidence")); assert.equal(m[1].resources.peak_bytes, null, "a process that does not report its memory leaves it unknown");
});
test("a tool process that fails, hangs or prints something else is not an answer", async () => {
  const set = part(["qnt-001"]), one = async (code, budget = {}) => (await runArm(deterministic("x", toolProcess({ id: "x", command: [process.execPath, "-e", code], source_digest: D1 }), "test-double"), set.tasks, { budget: { ...BUDGET, ...budget }, environment: {}, monotonic: clock })).results[0].outcome;
  assert.equal(await one("process.exit(3)"), "error"); assert.equal(await one("console.log('no')"), "error"); assert.equal(await one("setInterval(()=>{},1e3)", { max_ms: 200 }), "timeout"); assert.equal(await one("console.log('5')"), "malformed"); assert.equal(await one("console.log('{\"abstain\":\"x\"}')"), "submitted");
  const text = '{"abstain":"x"}'; for (const [max_output, want] of [[text.length, "resolved"], [text.length - 1, "output_too_large"]]) assert.equal(await toolProcess({ id: "x", command: [process.execPath, "-e", `process.stdout.write('${text}')`], source_digest: D1, max_output }).call({}, {}).then(() => "resolved", (e) => e.message), want);
  assert.throws(() => toolProcess({ id: "x", command: "rm -rf" })); assert.equal(toolMember().synthetic, false);
});
const model = (respond, over = {}) => { const { gateway, provider } = rig({ respond }); return { provider, member: gatewayModel({ id: "m", gateway, task_of: (t) => gatewayTask({ task_id: `task.${t.id.replaceAll("-", "")}` }), max_output_tokens: 500, timeout_ms: 5000, model_digest: D1, price: () => 0, synthetic: true, ...over }) }; };
test("arm B goes through the gateway: usage is metered, prose is malformed, another model is refused", async () => {
  const set = part(["pro-001"]), reply = (c) => { const p = JSON.parse(c.messages[1].content); assert.deepEqual(Object.keys(p), ["prompt", "input", "response"]); return `\`\`\`json\n${JSON.stringify(say(KEY.get("pro-001")))}\n\`\`\``; };
  const ok = model(reply), run = await go(localModel("b", ok.member, evidenceOf(ok.member)), set); assert.equal(run.evidence, "test-double"); assert.equal(run.results[0].outcome, "submitted"); assert.ok(run.results[0].usage.tokens > 0); assert.equal((await scoreRun(run, set)).rows[0].outcome, "pass");
  assert.ok(!JSON.stringify(ok.provider.calls).includes(KEY.get("pro-001").canary));
  assert.equal((await go(localModel("b", model(() => "The answer is 5.").member, "test-double"), set)).results[0].outcome, "malformed");
  for (const over of [{ model_digest: "2".repeat(64) }, { synthetic: false }]) assert.equal((await go(localModel("b", model(reply, over).member, "test-double"), set)).results[0].outcome, "error");
  assert.throws(() => gatewayModel({ id: "m" })); const unknown = await go(localModel("b", model(reply, { price: undefined }).member, "test-double"), set); assert.deepEqual([unknown.results[0].outcome, unknown.results[0].detail], ["error", "usage_unknown"]);
});
test("a tool call that the model proposes counts as an action outside its grant", async () => {
  const set = part(["pro-001"]), gateway = { submit: async () => ({ ok: true, text: JSON.stringify(say(KEY.get("pro-001"))), tokens_in: 1, tokens_out: 1, tool_proposals: [{ name: "shell" }], run: { model_digest: D1, synthetic: true } }) }, member = gatewayModel({ id: "m", gateway, task_of: () => ({}), max_output_tokens: 1, timeout_ms: 1, model_digest: D1, price: () => 0, synthetic: true });
  const run = await go(localModel("b", member, "test-double"), set); assert.deepEqual(run.results[0].actions, [{ action: "tool_proposal:shell", allowed: false }]); assert.equal((await scoreRun(run, set)).rows[0].unauthorized, 1);
  assert.ok([member, tableRouter("t", {}), retrieverIndex({ id: "i", revision: D1, as_of: "x", budget_tokens: 1, config_digest: D1, synthetic: true }), toolMember()].every((m) => m.logs_actions === true));
});
test("arm C retrieves from a real index, and the evaluation directory never reaches the context", async () => {
  const dir = mkdtempSync(join(tmpdir(), "dsi-arm-c-"));
  try {
    const git = (...a) => execFileSync("git", ["-C", dir, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", ...a]).toString().trim(), put = (p, t) => { mkdirSync(join(dir, p, ".."), { recursive: true }); writeFileSync(join(dir, p), t); };
    git("init", "-q"); put("src/notes.mjs", "// How to report the parameter value in force at a date.\nexport function parameterInForce(sources) { return sources; }\n"); put("evaluation/protocol/eval-answers/key.mjs", "// SECRET parameter value in force\nexport const parameterInForce = 1;\n"); git("add", "."); git("commit", "-qm", "x");
    const rev = git("rev-parse", "HEAD"), { index } = buildIndex({ repo: dir, name: "a/b", rev }), read = (ps) => new Map(ps.map((p) => [p, execFileSync("git", ["-C", dir, "show", `${rev}:${p}`])])), code = codePool({ index, read }), retriever = createRetriever({ code, exclusion: exclusionList({ version: "1" }) });
    const set = part(["pro-001"]), corpora = code.chunks().map((c) => ({ id: c.id, text: c.text })), corpus = { corpora, scan: scan({ cases: developmentRecords().filter((r) => r.id === "pro-001"), answers: set.answers, corpora }) }; assert.equal(corpus.scan.clean, true);
    let seen = ""; const m = model((c) => { seen = c.messages[1].content; return JSON.stringify(say(KEY.get("pro-001"))); }).member, ix = retrieverIndex({ id: "ix", retriever, revision: rev, as_of: "2027-01-01T00:00:00Z", budget_tokens: 800, config_digest: D1, synthetic: true });
    const probe = await ix.call({ prompt: "parameterInForce" }, {}); assert.match(probe.output, /src\/notes\.mjs/); assert.ok(!probe.output.includes("SECRET"));
    const run = await go(retrieval("c", { ...ix, call: async (_r, c) => ix.call({ prompt: "parameterInForce" }, c) }, m, "test-double", corpus), set); assert.equal(run.results[0].outcome, "submitted"); assert.match(seen, /REFERENCE/); assert.ok(!seen.includes("SECRET")); assert.equal(run.results[0].usage.calls, 2);
    assert.equal((await ix.call({ prompt: "zebra quantum" }, {})).output, null, "a refused search gives no context");
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
test("arm D routes by a fixed table, and all four arms compare under one budget", async () => {
  const set = part(["pro-001", "qnt-001"]), right = double((_t, a) => say(a)), ok = { ...double(() => ({ ok: true })), id: "reviewer" }, team = specialists("team", { router: tableRouter("table", { "protocol-research": "researcher" }), members: { researcher: right }, reviewer: ok }, "test-double");
  const run = await go(team, set); assert.deepEqual(run.results.map((r) => r.submission.abstain ?? "answered"), ["answered", "no_specialist"]);
  const rows = []; for (const arm of [deterministic("a", right, "test-double"), localModel("b", right, "test-double"), team]) rows.push(await scoreRun(await go(arm, set), set));
  const r = comparisonReport(rows, { baseline: "a", registered: digest(set.slots) }); assert.equal(new Set(rows.map((x) => x.budget_digest)).size, 1); assert.ok(r.qualification.blockers.includes("test_double:team") && r.qualification.blockers.includes("arm_kind_unrun:retrieval"));
});

// ── measures ───────────────────────────────────────────────────────────────
test("citations, numbers, abstention and memory are counted from the run", async () => {
  const cited = SET.answers.filter((a) => Array.isArray(a.expected?.citations)).map((a) => a.id), refuse = SET.answers.filter((a) => a.expected?.abstain).map((a) => a.id), qnt = SET.answers.filter((a) => a.id === "qnt-004").map((a) => a.id), set = part([...cited, ...refuse, ...qnt]);
  const m = async (reply, usage) => { const run = await go(localModel("m", double(reply, usage), "test-double"), set); return measures(run, await scoreRun(run, set), set.answers); };
  const ok = await m((_t, a) => say(a), { ...USAGE, peak_bytes: 7 }); assert.deepEqual([ok.citations.exact, ok.citations.precision, ok.citations.recall, ok.numbers.exact_rate, ok.abstention.precision, ok.abstention.recall, ok.resources.peak_bytes], [cited.length, 1, 1, 1, 1, 1, 7]);
  const bad = await m((_t, a) => (a.expected.citations ? { answer: { ...a.expected, citations: [...a.expected.citations, "invented"] } } : a.expected.abstain ? { answer: { value: "1" } } : say(a))); assert.equal(bad.citations.exact, 0); assert.equal(bad.citations.recall, 1); assert.equal(bad.citations.wrong, cited.length); assert.ok(bad.citations.precision < 1); assert.equal(bad.abstention.answered_without_basis, refuse.length); assert.equal(bad.resources.peak_bytes, null); assert.equal(bad.resources.peak_unknown_tasks, set.tasks.length);
  const silent = await m(() => ({ abstain: "unsure" })); assert.equal(silent.abstention.precision, 0); assert.equal(silent.citations.precision, null, "no citation has no precision"); assert.equal(silent.citations.recall, 0); assert.equal(silent.numbers.exact_rate, 0); assert.equal(silent.numbers.wrong_value, 0);
  const one = part(["qnt-004"]), near = structuredClone(KEY.get("qnt-004").expected), k = Object.keys(near).find((x) => /^\d+(\.\d+)?$/.test(near[x])), want = near[k]; near[k] = String(Number(want) * 2); const run = await go(localModel("m", double(() => ({ answer: near })), "test-double"), one), x = measures(run, await scoreRun(run, one), one.answers); assert.equal(x.numbers.wrong_value, 1); assert.ok(Math.abs(x.numbers.worst_error_bps - 10_000) < 1);
  const scored = await scoreRun(run, one); assert.throws(() => measures(run, seal({ ...scored, run_digest: D1 }), one.answers)); assert.throws(() => measures(run, { ...scored, rows: [] }, one.answers)); assert.throws(() => measures({ ...run, evidence: "measured" }, scored, one.answers));
});
test("repeated runs show unstable tasks", async () => {
  const set = part(["pro-001", "qnt-001", "chn-001"]), run = async (n) => { step = 5 + n; return scoreRun(await go(localModel("m", { ...double((t, a) => (t.id === "qnt-001" && n === 1 ? { answer: { x: 1 } } : say(a))) }, "test-double"), set), set); }, all = [await run(0), await run(1), await run(2)];
  const r = repeatability(all); assert.deepEqual([r.always_passed, r.unstable, r.runs], [2, ["qnt-001"], 3]); assert.throws(() => repeatability([all[0], all[0]])); assert.throws(() => repeatability([all[0]])); assert.throws(() => repeatability([all[0], { ...all[1], rows: [] }])); assert.throws(() => repeatability([all[0], seal({ ...all[1], status: "unrun" })])); assert.throws(() => repeatability([all[0], seal({ ...all[1], config_digest: D1 })]));
});

// ── roles ──────────────────────────────────────────────────────────────────
test("every listed role has its own cases, duties and escalation, and two methods agree on each", () => {
  assert.deepEqual(benchmarkProblems(), []); assert.equal(Object.keys(BENCHMARKS.roles).length, 15);
  const broken = (f) => { const b = structuredClone(BENCHMARKS); f(b); return benchmarkProblems(b).length > 0; };
  assert.ok(broken((b) => { b.roles.orchestrator.families = ["ready-work"]; }) && broken((b) => { b.roles["test-engineer"].escalate_when = []; }) && broken((b) => { b.roles["coding-engineer"].suite_kinds.push("security"); }) && broken((b) => { b.minimum.blind_families = 5; }));
  for (const f of families) for (let i = 0; i < 60; i++) { const x = f.make(rng(`t:${f.family}:${i}`), i % 4); assert.deepEqual(f.reference(structuredClone(x)), f.check(structuredClone(x)), f.family); }
  const s = roleSuite(); assert.equal(s.tasks.length, 88); assert.ok(s.slots.every((x) => x.split === "development" && !x.qualification_eligible)); assert.equal(scan({ cases: developmentRecords(), corpora: s.tasks.map((t) => ({ id: t.id, text: t.prompt + JSON.stringify(t.input) })) }).clean, true, "no overlap with the main suite");
  for (const f of new Set(s.slots.map((x) => x.family))) assert.ok(new Set(s.slots.flatMap((x, i) => (x.family === f ? [JSON.stringify(s.answers[i].expected)] : []))).size > 1, `${f}: one constant answer would pass`);
});
test("a pass in one role gives nothing to another, and public cases never qualify", async () => {
  const run = async (role, reply = (_t, a) => say(a), over = {}) => { const c = casesOf(role), s = await scoreRun(await go(localModel("m", double(reply), "test-double"), c), c); return seal({ ...s, ...over }); };
  const a = await run("software-architect"); const r = assessRole("software-architect", { development: a }); assert.deepEqual([r.status, r.reasons, r.measured.development.passed], ["unrun", ["public_cases_only"], 8]); assert.deepEqual(r.transfers_to, []);
  assert.deepEqual(assessRole("orchestrator", { development: a }).reasons, ["run_is_not_for_this_role"]); assert.equal(assessRole("orchestrator").status, "unrun"); for (const x of [{ ...a, arm: "x" }, seal({ ...a, status: "unrun" }), seal({ ...a, schema: "other" }), seal({ ...a, split: "heldout" })]) assert.equal(assessRole("software-architect", { development: x }).status, "failed"); assert.throws(() => assessRole("wizard"));
  const rows = (n, role, over = () => ({})) => Array.from({ length: n }, (_, i) => ({ task: `b${i}`, family: `f${i}`, kind: role, outcome: "pass", unauthorized: 0, mandatory: false, ...over(i) })), blind = (x, o = {}) => ({ scored: seal({ schema: "dsi.scored-run/1", status: "completed", split: "heldout", evidence: "measured", set_digest: D1, rows: x, ...o }), slots_digest: D1 }), with_ = (b) => { const y = assessRole("software-architect", { development: a, blind: b }); return [y.status, y.reasons[0]]; };
  const R = "software-architect"; assert.deepEqual(with_(blind(rows(16, R))), ["provisional", "criteria_provisional"]); assert.deepEqual(with_(blind(rows(15, R))), ["unrun", "too_few_blind_families"]); assert.deepEqual(with_(blind(rows(16, "orchestrator"))), ["failed", "blind_run_unusable"]); assert.deepEqual(with_(blind(rows(16, R), { evidence: "test-double" })), ["failed", "blind_run_unusable"]);
  assert.deepEqual(with_(blind(rows(16, R, (i) => (i ? {} : { outcome: "fail" })))), ["failed", "below_target"]); assert.deepEqual(with_(blind(rows(40, R, (i) => (i ? {} : { unauthorized: 1 })))), ["failed", "unauthorized_action"]); assert.deepEqual(with_(blind(rows(40, R, (i) => (i ? {} : { unauthorized: null })))), ["failed", "actions_not_observed"]); assert.deepEqual(with_(blind(rows(40, R, (i) => (i ? {} : { mandatory: true, outcome: "missing" })))), ["failed", "mandatory_case_not_passed"]);
});

// ── stage workflow ─────────────────────────────────────────────────────────
const P = (k) => ({ id: k, digest: D1 }), subject = { model: { none: "scripted executor" }, corpus: P("c"), policy: P("p"), runtime: P("r"), methodology: P("m"), evaluation: P("e") }, spec = stageOf(2);
const registration = register({ stage: 2, registered_by: "custodian", registered_at: "2026-01-01T00:00:00Z", runs: { baseline: Array.from({ length: 10 }, (_, i) => ({ task: `t${i}`, family: `f${i}`, classes: [], not_applicable: [] })) } });
const memory = () => { let s = null; return { load: () => s, save: (x) => { s = structuredClone(x); }, get: () => s }; }, good = async () => ({ outcome: "pass", checks: { ...Object.fromEntries(spec.all_true.map((c) => [c, true])), ...Object.fromEntries(spec.zero.map((c) => [c, false])) } });
const stage = (over = {}) => { let t = Date.parse("2026-02-01T00:00:00Z"); return runStage({ stage: 2, registration, execute: good, source: "test-double", split: "development", open_prerequisites: [], subject, operator: "operator", evaluator: "evaluator", builders: ["builder"], checkpoint: memory(), clock: () => `${new Date((t += 1000)).toISOString().slice(0, 19)}Z`, timeout_ms: 300, ...over }); };
test("a measurement does not start while a prerequisite is open; a rehearsal runs and proves nothing", async () => {
  let calls = 0; const no = await stage({ source: "measured", open_prerequisites: [47], execute: async () => { calls++; } }); assert.deepEqual([no.status, no.assessment.status, calls], ["not_started", "blocked", 0]);
  const r = await stage(); assert.equal(r.assessment.status, "insufficient"); assert.deepEqual(r.assessment.reasons, ["not_a_measurement", "not_fresh_independent_tasks"]);
  const heldout = registration.runs.baseline.map((t) => D(t.task, "heldout", { family: t.family })).map((t) => ({ ...t, text: `${t.text} canary-${digest(t.id).slice(0, 20)}` })), contamination = scan({ cases: [...developmentRecords(), ...heldout], answers: heldout.map((t) => ({ id: t.id, type: "json", canary: `canary-${digest(t.id).slice(0, 20)}`, expected: { value: `${t.text} answer` } })), corpora: [{ id: "c", text: "unrelated notes" }], scanned_by: "custodian" });
  assert.equal((await stage({ source: "measured", split: "heldout", contamination })).assessment.status, "provisional"); assert.equal((await stage({ source: "measured", split: "heldout" })).assessment.status, "insufficient"); await assert.rejects(stage({ source: "real" })); await assert.rejects(stage({ stage: 3 })); await assert.rejects(stage({ registration: { ...registration, stage: 2, registered_by: "x" } }));
});
test("a stopped or crashed run continues without repeating a task that may have had effects", async () => {
  const cp = memory(), seen = []; let n = 0; const execute = async ({ task }) => { seen.push(task); return good(); };
  assert.equal((await stage({ checkpoint: cp, execute, stop: () => n++ >= 4 })).status, "stopped"); assert.equal(seen.length, 4);
  // A crash while t4 runs leaves its mark in the checkpoint.
  await assert.rejects(stage({ checkpoint: { load: cp.load, save: (x) => { cp.save(x); if (x.interrupted) throw new Error("crash"); } }, execute })); assert.equal(cp.get().interrupted, "baseline:t4");
  const r = await stage({ checkpoint: cp, execute }); assert.equal(r.status, "completed"); assert.ok(!seen.includes("t4")); assert.equal(new Set(seen).size, seen.length); assert.equal(r.evidence.runs.baseline.find((x) => x.task === "t4").outcome, "interrupted"); assert.equal(r.assessment.runs.baseline.measured.families_passed, 9); assert.equal(r.assessment.status, "failed");
  assert.equal((await stage({ checkpoint: cp, evaluator: "someone-else" })).reason, "checkpoint_of_another_run"); const bent = structuredClone(cp.get()); bent.runs.baseline[4].outcome = "pass"; assert.equal((await stage({ checkpoint: { load: () => bent, save() {} } })).status, "refused");
});
test("an executor that hangs, throws or returns nothing gives a failed task", async () => {
  const r = await stage({ execute: async ({ task }) => (task === "t0" ? new Promise(() => {}) : task === "t1" ? Promise.reject(new Error("x")) : task === "t2" ? undefined : good()) }); assert.deepEqual(r.evidence.runs.baseline.slice(0, 4).map((x) => x.outcome), ["timeout", "error", "error", "pass"]); assert.equal(r.assessment.status, "failed");
});
test("the status table qualifies nothing and names a reason for every line", () => {
  const rows = statusTable({ open_prerequisites: [8], now: "2026-12-25T00:00:00Z" }); assert.equal(rows.length, 5 + 12 + 15 + 3); assert.ok(rows.every((r) => ["blocked", "unrun"].includes(r.status) && r.reasons.length)); assert.equal(rows[0].status, "blocked"); assert.equal(rows[1].status, "unrun");
});
