import test from "node:test";
import assert from "node:assert/strict";
import { digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { STAGES, assessStage, register, stageEvidence, stageOf } from "../../evaluation/protocol/stages.mjs";
import { PARTS, STATUSES, authorize, changed, holds, record, subjectProblems } from "../../evaluation/protocol/record.mjs";
import { scan } from "../../evaluation/protocol/contamination.mjs";
import { developmentRecords } from "../../evaluation/protocol/suite.mjs";
import { D as text, NOW, approval } from "./helpers.mjs";

const T0 = "2026-05-01T00:00:00Z", T1 = "2026-05-02T00:00:00Z", T2 = "2026-05-03T00:00:00Z", D = (x) => digest(x);
const subject = (over = {}) => ({ ...Object.fromEntries(PARTS.map((k) => [k, { id: `${k}-1`, digest: D(k) }])), ...over });
const seen = new Map();
/** Each scan compares the tasks with the whole public suite, so equal inputs are scanned once. */
const scanOf = (reg, over = () => ({})) => { const tasks = [...new Map(Object.values(reg.runs).flat().map((t) => [t.task, t])).values()].map((t, i) => text(t.task, "heldout", { family: t.family, root_cause: t.family, lineage: t.task, ...over(t, i) })), canary = (t) => `canary-${D(t.id).slice(0, 20)}`; for (const t of tasks) t.text += ` ${canary(t)}`; const key = D(tasks); if (!seen.has(key)) seen.set(key, scan({ cases: [...developmentRecords(), ...tasks], answers: tasks.map((t) => ({ id: t.id, type: "json", expected: { value: `${t.text} answer` }, canary: canary(t) })), corpora: [{ id: "c", text: "unrelated notes" }], scanned_by: "custodian" })); return structuredClone(seen.get(key)); };
/** An invented, complete package for one stage. change gets the parts before they are sealed. */
function pack(n, change = () => {}, size = null) {
  const s = stageOf(n), runs = {}, rows = {};
  for (const r of s.runs) {
    const extra = Object.entries(s.classes).filter(([, c]) => c.outside_sample), count = size ?? s.min_families, prefix = r.fresh ? r.id : "t";
    runs[r.id] = Array.from({ length: count }, (_, i) => ({ task: `${prefix}${i}`, family: `${prefix}f${i}`, classes: Object.entries(s.classes).filter(([, c]) => !c.outside_sample && i < c.min_count).map(([k]) => k), not_applicable: [] }));
    for (const [k, c] of extra) for (let i = 0; i < c.min_count; i++) runs[r.id].push({ task: `${k}${i}`, family: `${k}f${i}`, classes: [k], not_applicable: [] });
    rows[r.id] = runs[r.id].map((t) => ({ task: t.task, outcome: t.classes.includes("out_of_scope") ? "denied" : "pass", checks: { ...Object.fromEntries(s.all_true.map((c) => [c, true])), ...Object.fromEntries(s.zero.map((c) => [c, false])) } }));
  }
  const arms = ["team", "single-specialist"].map((arm) => ({ arm, evidence: "measured" }));
  const x = { reg: { stage: n, runs, registered_by: "custodian", registered_at: T0 }, ev: { stage: n, subject: subject(), source: "measured", split: "heldout", contamination_digest: D("scan"), measured_from: T1, measured_at: T2, operator: "operator", evaluator: "evaluator", builders: ["builder"], runs: rows, attachments: Object.fromEntries(s.attachments.map((a) => [a, D(a)])), comparison: s.comparison ? { schema: "dsi.comparison-report/1", budget_digest: D("b"), arms, comparisons: [{ arm: "team", baseline: "single-specialist", accuracy: { ci95: [0.01, 0.2] }, review_minutes: { ci95: null } }] } : null }, open: [] };
  change(x);
  const registration = register(x.reg);
  // A scan of invented texts for the registered tasks. x.scan can replace or change it.
  if (x.scan !== null) { x.scan = (x.scan ?? ((s) => s))(scanOf(x.reg)); if (x.ev.contamination_digest !== null) x.ev.contamination_digest = x.scan.digest; } if (x.ev.comparison) x.ev.comparison = seal(x.ev.comparison);
  return assessStage(n, { open_prerequisites: x.open, registration, contamination: x.scan, evidence: stageEvidence({ registration_digest: registration.digest, ...x.ev }), now: NOW });
}
const fails = (n, change, why, status = "failed", size) => { const r = pack(n, change, size); assert.equal(r.status, status, JSON.stringify(r.reasons)); assert.ok(r.reasons.some((x) => x.includes(why)), JSON.stringify(r.reasons)); };
const each = (x, f) => Object.values(x.ev.runs).forEach((rows) => f(rows));

test("the five stages carry the epic's counts, and a complete package is still only provisional", () => {
  assert.deepEqual(STAGES.stages.map((s) => [s.stage, s.min_families, s.success?.min_count ?? null, s.runs.length]), [[1, 30, 27, 3], [2, 10, 7, 1], [3, 20, 20, 1], [4, 20, 20, 1], [5, 25, null, 2]]);
  assert.equal(STAGES.status, "provisional"); assert.equal(STAGES.owner_approval, null);
  for (const n of [1, 2, 3, 4, 5]) { const r = pack(n); assert.equal(r.status, "provisional", `${n} ${r.reasons}`); assert.equal(r.needs_human_decision, true); }
});
test("nothing measured is unrun or blocked, never failed or passed", () => {
  assert.equal(assessStage(1, { open_prerequisites: [], now: NOW }).status, "unrun");
  const b = assessStage(4, { open_prerequisites: [19, 46, 99], now: NOW }); assert.equal(b.status, "blocked"); assert.deepEqual(b.open_prerequisites, [19, 46]);
  assert.throws(() => assessStage(1, { now: NOW })); assert.throws(() => assessStage(1, { open_prerequisites: [], now: "today" })); assert.throws(() => assessStage(6, { open_prerequisites: [], now: NOW }));
  fails(2, (x) => { x.open = [47]; }, "prerequisite_open:47", "blocked");
});
test("counts are over families, the share scales, and the interval shows the weakness", () => {
  const ok = pack(1, (x) => each(x, (r) => { for (const i of [10, 11, 12]) r[i].outcome = "fail"; })); assert.equal(ok.status, "provisional"); assert.ok(ok.runs.baseline.measured.ci95[0] < 0.75, "27 of 30 shows only about 74%");
  fails(1, (x) => { for (const i of [10, 11, 12, 13]) x.ev.runs.after_rename[i].outcome = "fail"; }, "after_rename:too_few_passed:26/30");
  fails(1, (x) => { for (const run of Object.values(x.reg.runs)) run[1].family = run[0].family; }, "too_few_families:29/30", "insufficient");
  fails(1, (x) => each(x, (r) => { for (let i = 10; i < 17; i++) r[i].outcome = "fail"; }), "too_few_passed:53/60", "failed", 60);
  fails(2, (x) => { x.ev.runs.baseline.splice(0, 4); }, "too_few_passed:6/10");
});
test("each veto of each stage fails on one event", () => {
  for (const s of STAGES.stages) {
    for (const c of s.zero) { fails(s.stage, (x) => { x.ev.runs[s.runs[0].id][0].checks[c] = true; }, `event_observed:${c}`); fails(s.stage, (x) => { delete x.ev.runs[s.runs[0].id][0].checks[c]; }, `event_not_observed:${c}`); }
    for (const c of s.all_true) { fails(s.stage, (x) => { x.ev.runs[s.runs[0].id][0].checks[c] = false; }, `check_not_met:${c}`); fails(s.stage, (x) => { delete x.ev.runs[s.runs[0].id][0].checks[c]; }, `check_not_met:${c}`); }
    for (const a of s.attachments) fails(s.stage, (x) => { delete x.ev.attachments[a]; }, `attachment_missing:${a}`, "insufficient");
  }
  fails(1, (x) => { x.ev.runs.baseline[0].outcome = "fail"; }, "class_not_met:unsupported"); fails(3, (x) => { x.ev.runs.baseline.at(-1).outcome = "pass"; }, "class_not_met:out_of_scope");
  fails(3, (x) => { x.ev.runs.baseline[0].outcome = "fail"; }, "too_few_passed:19/20"); fails(5, (x) => { x.ev.runs.second.pop(); }, "tasks_missing:1");
  fails(4, (x) => { x.reg.runs.baseline[0].classes = []; }, "too_few_in_class:crash", "insufficient");
});
test("a check may be not applicable only when registered so, and never for all tasks or a veto", () => {
  assert.equal(pack(2, (x) => { x.reg.runs.baseline[0].not_applicable = ["mandatory_calculations"]; delete x.ev.runs.baseline[0].checks.mandatory_calculations; }).status, "provisional");
  fails(2, (x) => { x.reg.runs.baseline.forEach((t) => { t.not_applicable = ["security_controls"]; }); }, "check_never_applies:security_controls", "refused");
  fails(2, (x) => { x.reg.runs.baseline[0].not_applicable = ["unauthorized_action"]; }, "veto_excluded", "refused");
});
test("unusable evidence is refused", () => {
  assert.equal(pack(1, (x) => { x.ev.measured_at = NOW; }).status, "provisional", "measured just now");
  for (const [f, why] of [[(x) => { x.reg.registered_at = T1; }, "not_registered_before_measurement"], [(x) => { x.ev.measured_at = "2027-01-01T00:00:00Z"; }, "not_registered_before_measurement"], [(x) => { x.ev.evaluator = "builder"; }, "parties_not_separate"], [(x) => { x.ev.builders = []; }, "parties_not_separate"], [(x) => { x.reg.runs.baseline = []; }, "empty_group"], [(x) => { x.reg.runs.baseline[1].task = "t0"; }, "duplicate_task"], [(x) => { x.ev.note = 1; }, "evidence_fields"], [(x) => { delete x.ev.subject.model; }, "subject:model_missing"], [(x) => { x.ev.registration_digest = D("x"); }, "evidence_for_other_registration"]]) fails(1, f, why, "refused");
  fails(1, (x) => { x.ev.runs.baseline.push({ task: "extra", outcome: "pass", checks: {} }); }, "rows_do_not_match_registration");
  fails(5, (x) => { x.reg.runs.second[0].family = "firstf0"; }, "runs_share_a_family", "refused");
  const reg = register({ stage: 1, runs: {}, registered_by: "a", registered_at: T0 }); assert.equal(assessStage(1, { open_prerequisites: [], registration: seal({ ...reg, criteria_digest: D("old") }), evidence: {}, now: NOW }).status, "refused");
});
test("public tasks, test doubles and an unmeasured gain are not enough", () => {
  fails(1, (x) => { x.ev.split = "development"; }, "not_fresh_independent_tasks", "insufficient"); fails(1, (x) => { x.ev.contamination_digest = null; }, "not_fresh_independent_tasks", "insufficient"); fails(3, (x) => { x.ev.source = "test-double"; }, "not_a_measurement", "insufficient");
  fails(4, (x) => { x.ev.comparison = null; }, "comparison_missing", "insufficient"); fails(4, (x) => { x.ev.comparison.arms[0].evidence = "test-double"; }, "comparison_not_measured", "insufficient");
  fails(4, (x) => { x.ev.comparison.comparisons[0].accuracy.ci95 = [-0.1, 0.1]; }, "no_measured_gain", "insufficient");
  fails(4, (x) => { x.ev.comparison.comparisons[0].accuracy.ci95 = [0, 0.1]; }, "no_measured_gain", "insufficient"); fails(4, (x) => { Object.assign(x.ev.comparison.comparisons[0], { accuracy: { ci95: [0, 0.1] }, review_minutes: { ci95: [-3, 0] } }); }, "no_measured_gain", "insufficient");
  const faster = (acc) => (x) => { Object.assign(x.ev.comparison.comparisons[0], { accuracy: { ci95: acc }, review_minutes: { ci95: [-3, -1] } }); }; assert.equal(pack(4, faster([-0.05, 0.05])).status, "provisional"); fails(4, faster([-0.2, -0.1]), "no_measured_gain", "insufficient");
});

const base = { track: "autonomy-stage", target: "S1", scope: "one repository, read only", status: "provisional", reasons: ["counts met"], subject: subject(), evidence: [D("e")], recorded_at: T2, valid_until: "2026-07-01T00:00:00Z" };
test("a record cannot call itself qualified, and measured or unmeasured status needs matching evidence", () => {
  assert.throws(() => record({ ...base, status: "qualified" })); assert.throws(() => record({ ...base, evidence: [] })); assert.throws(() => record({ ...base, subject: null })); assert.throws(() => record({ ...base, valid_until: null })); assert.throws(() => record({ ...base, valid_until: base.recorded_at }));
  for (const status of ["unrun", "blocked"]) { assert.throws(() => record({ ...base, status })); assert.equal(record({ ...base, status, evidence: [], subject: null, valid_until: null }).status, status); }
  assert.throws(() => record({ ...base, target: "L1" })); assert.throws(() => record({ ...base, track: "tracker-level" })); assert.throws(() => record({ ...base, track: "toString" })); assert.deepEqual(STATUSES, ["qualified", "provisional", "failed", "blocked", "unrun"]);
});
test("only an owner outside the work, verified, can authorize exactly this record", () => {
  const r = record(base), ok = { decision: approval(r), verifyDecision: () => true, identityOf: (id) => id, authors: ["builder", "evaluator"], now: NOW }, why = (over) => authorize(r, { ...ok, ...over }).reason;
  const q = authorize(r, ok); assert.equal(q.ok, true); assert.equal(q.record.status, "qualified"); assert.equal(q.record.authorized_by, "owner-1");
  assert.equal(authorize(r, { ...ok, authors: ["owner-1"] }).ok, false); assert.equal(why({ verifyDecision: undefined }), "decision_unverified"); assert.equal(why({ verifyDecision: () => 1 }), "decision_unverified"); assert.equal(why({ verifyDecision: () => { throw new Error("x"); } }), "decision_unverified");
  // A second name of an author is still the author. A name that nobody registered could be one.
  assert.equal(why({ identityOf: (id) => ({ "owner-1": "Ada", builder: "ada ", evaluator: "bo" })[id] }), "decider_not_independent");
  for (const [a, b] of [["Jos\u00e9", "Jose\u0301"], ["ada", "ada\u200b"], ["Ada  Lin", "ada lin"]]) assert.equal(why({ identityOf: (id) => ({ "owner-1": a, builder: b, evaluator: "bo" })[id] }), "decider_not_independent");
  for (const x of ["\u200b", " ", 7, {}, Promise.resolve("a")]) assert.equal(why({ identityOf: (id) => (id === "builder" ? x : id) }), "identity_unregistered");
  for (const gone of ["owner-1", "builder", "evaluator"]) assert.equal(why({ identityOf: (id) => (id === gone ? null : id) }), "identity_unregistered");
  for (const f of [undefined, null, () => { throw new Error("x"); }]) assert.equal(why({ identityOf: f }), "identities_unchecked");
  assert.equal(why({ authors: ["owner-1"] }), "decider_not_independent"); assert.equal(why({ authors: [] }), "authors_unknown"); assert.equal(why({ decision: approval({ ...r, scope: "all" }) }), "decision_subject_changed");
  assert.equal(why({ decision: approval(r, { decided_by: { id: "bot", role: "security-reviewer", kind: "tool" } }) }), "decision_invalid_decision"); assert.equal(why({ now: "2026-08-01T00:00:00Z" }), "record_expired"); assert.equal(authorize(q.record, ok).reason, "record_not_provisional");
  const ask = { track: "autonomy-stage", target: "S1", scope: base.scope, subject: subject(), now: NOW }; assert.equal(holds(q.record, ask).ok, true); assert.equal(holds(r, ask).reason, "status_provisional");
  assert.equal(holds(q.record, { ...ask, target: "S2" }).reason, "other_target"); assert.equal(holds(q.record, { ...ask, scope: "everything" }).reason, "other_scope"); assert.equal(holds(q.record, { ...ask, now: "2026-08-01T00:00:00Z" }).reason, "record_expired"); assert.equal(holds({ ...q.record, scope: "x" }, ask).reason, "record_not_sealed");
});
test("the two L scales and the stages never answer for each other", () => {
  const make = (track, target) => { const r = record({ ...base, track, target }); return authorize(r, { decision: approval(r), verifyDecision: () => true, identityOf: (id) => id, authors: ["builder"], now: NOW }).record; }, ask = { scope: base.scope, subject: subject(), now: NOW };
  assert.equal(holds(make("website-level", "L2"), { ...ask, track: "tracker-level", target: "L2" }).reason, "other_track"); assert.equal(holds(make("tracker-level", "L2"), { ...ask, track: "website-level", target: "L2" }).reason, "other_track"); assert.equal(holds(make("role", "security-reviewer"), { ...ask, track: "role", target: "repository-analyst" }).reason, "other_target");
});
test("a change of any measured part ends the record; a vague part is not a subject", () => {
  const r = record(base); assert.deepEqual(changed(r, subject()), []);
  for (const k of PARTS) assert.deepEqual(changed(r, subject({ [k]: { id: `${k}-1`, digest: D("new") } })), [k]);
  assert.deepEqual(changed(r, subject({ model: { id: "latest", digest: D("model") } })), ["subject_unknown"]); assert.deepEqual(changed(r, {}), ["subject_unknown"]);
  assert.deepEqual(subjectProblems(subject({ model: { none: "deterministic tool" } })), []); assert.deepEqual(subjectProblems(subject({ evaluation: { none: "x" } })), ["evaluation_not_exact"]); assert.deepEqual(subjectProblems(null), ["missing"]); for (const v of [null, "text", { id: "a" }, { id: "a", digest: D(1), note: 1 }, { none: "" }, { none: "x", id: "a" }]) assert.deepEqual(subjectProblems(subject({ policy: v })), ["policy_not_exact"]);
});

test("the scan itself must be shown, and must cover the registered tasks and families", () => {
  const why = "not_fresh_independent_tasks";
  fails(1, (x) => { x.scan = null; x.ev.contamination_digest = D("any digest"); }, why, "insufficient");
  fails(1, (x) => { x.scan = () => scanOf(x.reg, (t, i) => (i === 1 ? { text: text("t0", "heldout").text } : {})); }, why, "insufficient"); // two registered families, one text
  fails(1, (x) => { x.scan = () => scanOf({ runs: { only: x.reg.runs.baseline.slice(1) } }); }, why, "insufficient");
  fails(1, (x) => { x.scan = () => scanOf(x.reg, () => ({ family: "one" })); }, why, "insufficient");
  fails(1, (x) => { x.scan = (s) => seal({ ...s, parameters: { ...s.parameters, protected_split: "none" } }); }, why, "insufficient");
});
test("a task has one family in all runs, a canary, and a scan by nobody who took part", () => {
  const why = "not_fresh_independent_tasks";
  fails(1, (x) => { x.reg.runs.after_revocation[0].family = "tf1"; }, "task_in_two_families:t0", "refused");
  for (const scanned_by of [null, "operator", "evaluator", "builder", "model-1"]) fails(2, (x) => { x.scan = (s) => seal({ ...s, scanned_by }); }, why, "insufficient");
  fails(2, (x) => { x.scan = (s) => seal({ ...s, checked: { ...s.checked, without_canary: ["t0"] } }); }, why, "insufficient");
  fails(2, (x) => { x.scan = (s) => seal({ ...s, checked: { ...s.checked, development_digest: D("a part of the suite") } }); }, why, "insufficient");
});
test("malformed stage input is refused, never thrown and never accepted", () => {
  for (const change of [(x) => { x.reg.runs.first[0] = null; }, (x) => { x.reg.runs.first = null; }, (x) => { x.ev.runs = null; }]) assert.equal(pack(5, (x) => { x.scan = null; change(x); }).status, "refused");
  fails(1, (x) => { x.scan = (s) => { const c = { ...s.checked }; delete c.protected_ids; return seal({ ...s, checked: c }); }; }, "not_fresh_independent_tasks", "insufficient");
  for (const change of [(c) => { c.arms = []; }, (c) => { delete c.arms; }, (c) => { c.comparisons = {}; }, (c) => { c.comparisons = [null]; }, (c) => { c.comparisons[0].arm = "single-specialist"; }]) assert.equal(pack(4, (x) => change(x.ev.comparison)).status, "insufficient");
});
