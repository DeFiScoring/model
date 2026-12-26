import test from "node:test";
import assert from "node:assert/strict";
import { createRegister, RecordError } from "../../../src/domain/assurance/records.mjs";
import { evaluate, timeline, invalidations, dependencyClosure, STATES, CAUSES } from "../../../src/domain/assurance/evaluate.mjs";
import { CHECKLIST, SOURCES, gapReport } from "../../../src/domain/assurance/checklist.mjs";
import { forAll } from "../../../src/domain/replay/lib/prng.mjs";

const D = (n) => new Date(Date.UTC(2026, 0, n)).toISOString().replace(".000", ""), H = (c) => c.repeat(64), ev = ["synthetic:doc"];
const dep = (o = {}) => ({ kind: "deployment", id: "pool", revision: 1, effective_at: D(1), known_at: D(1), evidence: ev, proxy: "direct", component: "Pool", code_hash: H("a"), depends_on: ["oracle"], ...o });
const claim = (o = {}, scope = {}) => ({ kind: "claim", id: "audit", revision: 1, effective_at: D(5), known_at: D(5), evidence: ev, claim_type: "audit", report_status: "published", deployment_id: "pool", valid_until: D(300), findings: [{ id: "F1", status: "fixed_reviewed" }], assumes: [{ subject_id: "oracle", surface: "oracle" }],
  scope: { source_revision: "synthetic-rev", code_hash: H("a"), compiler: { version: "0.8.0", optimizer_runs: 200, evm_version: "synthetic", settings_digest: H("0") }, components: ["Pool"], ...scope }, ...o });
const change = (o = {}) => ({ kind: "change", id: "chg", revision: 1, effective_at: D(10), known_at: D(10), evidence: ev, subject_id: "pool", surface: "implementation", stage: "executed", confidence: "confirmed", new_code_hash: H("b"), ...o });
const incident = (o = {}) => ({ kind: "incident", id: "inc", revision: 1, effective_at: D(8), known_at: D(12), evidence: ev, confidence: "confirmed", subject_ids: ["pool"], ...o });
const reg = (...rs) => { const r = createRegister(); [dep(), dep({ id: "oracle", depends_on: [] }), claim(), ...rs].forEach((x) => r.add(x)); return r; };
const ask = (r, n, known = n) => evaluate(r, { claim_id: "audit", effectiveAt: D(n), knownAt: D(known) });
const causes = (a) => a.reasons.map((x) => x.cause);

test("an unchanged, in-scope claim applies, with its limitation and without a safety statement", () => {
  const a = ask(reg(), 20); assert.equal(a.state, "applies"); assert.equal(a.may_show_as_verified, true); assert.match(a.limitation, /not a statement that the protocol is safe/); assert.equal(ask(reg(), 4, 6).state, "not_yet_effective"); assert.equal(ask(reg(), 4).state, "unknown_claim");
});
test("an executed upgrade invalidates the claim and leaves the earlier answer unchanged", () => {
  const r = reg(), before = ask(r, 9); r.add(change()); const a = ask(r, 10);
  assert.equal(a.state, "invalidated"); assert.deepEqual(causes(a), ["implementation_changed"]); assert.equal(a.reasons[0].record_id, "chg"); assert.deepEqual(ask(r, 9), before); assert.equal(ask(r, 9, 30).state, "applies"); assert.equal(ask(r, 20, 9).state, "applies", "not known yet");
});
test("an unexecuted proposal changes nothing and is listed", () => {
  const r = reg(change({ id: "p", stage: "proposed", proposal_id: "P1", effective_at: D(7), known_at: D(7) }), change({ id: "q", stage: "queued", proposal_id: "P1", effective_at: D(9), known_at: D(9) }));
  assert.equal(ask(r, 20).state, "applies"); assert.deepEqual(ask(r, 20).pending_changes.map((x) => x.stage), ["proposed", "queued"]);
  r.add(change({ id: "x", proposal_id: "P1", effective_at: D(21), known_at: D(21) })); assert.equal(ask(r, 21).state, "invalidated"); assert.equal(ask(r, 21).pending_changes.length, 0);
  assert.deepEqual(timeline(r, { proposal_id: "P1", knownAt: D(30) }), { proposed_at: D(7), queued_at: D(9), executed_at: D(21), cancelled_at: null }); assert.equal(timeline(r, { proposal_id: "P1", knownAt: D(20) }).executed_at, null);
});
test("a cancelled proposal is not pending; execution after cancellation is disputed", () => {
  const p = change({ id: "p", stage: "proposed", proposal_id: "P", effective_at: D(7), known_at: D(7) }), c = change({ id: "c", stage: "cancelled", proposal_id: "P", effective_at: D(8), known_at: D(8) });
  assert.equal(ask(reg(p, c), 20).pending_changes.length, 0); const a = ask(reg(p, c, change({ id: "x", proposal_id: "P", new_code_hash: H("a") })), 20); assert.equal(a.state, "disputed"); assert.ok(causes(a).includes("execution_after_cancellation"));
});
test("a mismatched or unidentifiable deployment is never verified", () => {
  const one = (scope, d = {}, c = {}) => { const r = createRegister(); [dep(d), dep({ id: "oracle", depends_on: [] }), claim(c, scope)].forEach((x) => r.add(x)); return ask(r, 20); };
  for (const [a, cause] of [[one({ code_hash: H("c") }), "scope_mismatch"], [one({ code_hash: null }), "scope_code_unknown"], [one({}, { code_hash: null }), "code_hash_unknown"], [one({}, { proxy: "unknown" }), "proxy_unresolved"], [one({ compiler: null }), "compiler_settings_unknown"], [one({ source_revision: null }), "source_revision_unknown"], [one({}, {}, { deployment_id: "absent" }), "deployment_unknown"], [one({}, {}, { valid_until: null }), "expiry_unknown"]]) { assert.equal(a.state, "unverified", cause); assert.ok(causes(a).includes(cause), cause); assert.equal(a.may_show_as_verified, false); }
});
const COMPILER = { version: "0.8.0", optimizer_runs: 200, evm_version: "synthetic", settings_digest: H("0") }, own = (d = {}, scope = {}, ...rest) => { const r = createRegister(); [dep(d), dep({ id: "oracle", depends_on: [] }), claim({}, scope), ...rest].forEach((x) => r.add(x)); return ask(r, 20); };
test("scope: a report on one component does not cover another one with the same code", () => {
  const other = own({}, { components: ["Rewards"] }); assert.equal(other.state, "unverified"); assert.deepEqual(other.reasons.map((x) => [x.cause, x.field]), [["scope_mismatch", "component"]]); assert.deepEqual([other.covers, other.deployed_component], [["Rewards"], "Pool"]);
  assert.equal(own({}, { components: ["Rewards", "Pool"] }).state, "applies"); assert.equal(own({}, { components: ["pool"] }).state, "unverified", "names are compared exactly"); const { component: _component, ...unnamed } = dep(); for (const d of [unnamed, { ...unnamed, component: null }]) { const g = createRegister(); [d, dep({ id: "oracle", depends_on: [] }), claim()].forEach((x) => g.add(x)); const a = ask(g, 20); assert.deepEqual([a.state, causes(a), a.deployed_component], ["unverified", ["component_unknown"], null]); }
});
test("scope: another source revision or compiler than the reviewed one is a mismatch, and what is not recorded is listed", () => {
  const fields = (a) => a.reasons.map((x) => [x.cause, x.field]); assert.deepEqual(own().not_compared, ["source_revision", "compiler"]); const same = own({ source_revision: "synthetic-rev", compiler: COMPILER }); assert.deepEqual([same.state, same.not_compared], ["applies", []]);
  assert.deepEqual(fields(own({ source_revision: "r2", compiler: { ...COMPILER, version: "0.7.0" } })), [["scope_mismatch", "compiler"], ["scope_mismatch", "source_revision"]]); for (const [k, v] of Object.entries({ version: "0.8.1", optimizer_runs: 1, evm_version: "other", settings_digest: H("1") })) assert.deepEqual(fields(own({ source_revision: "synthetic-rev", compiler: { ...COMPILER, [k]: v } })), [["scope_mismatch", "compiler"]], k);
  const part = own({ source_revision: "synthetic-rev", compiler: { ...COMPILER, optimizer_runs: null } }); assert.deepEqual([part.state, part.not_compared], ["applies", ["compiler"]]);
  const again = (o) => own({ source_revision: "synthetic-rev", compiler: COMPILER }, {}, change({ new_code_hash: H("a"), ...o })); assert.deepEqual(fields(again({ new_source_revision: "r2" })), [["scope_mismatch", "source_revision"]], "the same bytes from another stated source"); assert.deepEqual(again({}).not_compared, ["source_revision", "compiler"], "the earlier values say nothing about the new code"); assert.deepEqual(again({ new_source_revision: "synthetic-rev", new_compiler: COMPILER }).not_compared, []);
});
test("scope: after an upgrade the changed code is the reason, not its source", () => { const a = own({}, {}, change({ new_source_revision: "r2", new_compiler: { ...COMPILER, version: "0.9.0" } })); assert.deepEqual([causes(a), a.not_compared], [["implementation_changed"], []]); });
test("news that arrives at the moment of the review is not late, and open changes keep the order of the records", () => {
  assert.equal(ask(reg(change({ subject_id: "oracle", surface: "oracle", effective_at: D(3), known_at: D(5) })), 20).state, "applies"); assert.deepEqual(causes(ask(reg(change({ subject_id: "oracle", surface: "oracle", effective_at: D(3), known_at: D(5).replace("Z", ".001Z") })), 20)), ["change_disclosed_after_review"]);
  assert.deepEqual(ask(reg(change({ id: "p1", stage: "proposed", subject_id: "oracle", surface: "oracle" }), change({ id: "p2", stage: "proposed" })), 20).pending_changes.map((x) => x.record_id), ["p1", "p2"]);
});
test("a field that nothing reads is refused", () => {
  const code = (x) => { try { createRegister().add(x); return null; } catch (e) { return e.code; } }; for (const x of [dep({ audited: true }), claim({ note: "x" }), claim({}, { commit: "x" }), claim({}, { compiler: { ...COMPILER, via_ir: true } }), change({ component: "Pool" }), incident({ surface: "oracle" }), dep({ compiler: { ...COMPILER, via_ir: true } })]) assert.equal(code(x), "unknown_field", x.kind);
  assert.deepEqual([dep({ component: "" }), dep({ component: 1 }), dep({ source_revision: "" }), dep({ compiler: { version: "1" } }), dep({ compiler: "0.8.0" }), change({ new_source_revision: "" }), change({ new_compiler: { version: "1" } }), { ...dep(), kind: "constructor" }].map(code), ["bad_component", "bad_component", "bad_source_revision", "compiler_settings_incomplete", "compiler_settings_incomplete", "bad_source_revision", "compiler_settings_incomplete", "bad_kind"]);
});
test("an answer does not change with what was asked before, and a new record counts at once", () => {
  const r = reg(change({ known_at: D(12) })), days = Array.from({ length: 40 }, (_, i) => i + 5), first = days.map((n) => ask(r, 20, n)); assert.deepEqual([...days].reverse().map((n) => ask(r, 20, n)).reverse(), first); assert.deepEqual([first[6].state, first[7].state], ["applies", "invalidated"]);
  for (const n of days) assert.deepEqual(ask(reg(change({ known_at: D(12) })), 20, n), first[n - 5]); r.add(claim({ revision: 2, known_at: D(13), report_status: "withdrawn" })); assert.deepEqual([ask(r, 20, 12).state, ask(r, 20, 13).state], ["invalidated", "withdrawn"]); assert.throws(() => r.asKnown(D(20)).push(1), TypeError, "nobody can change the stored view");
});
test("a withdrawn report stops applying from the day that is known", () => { const r = reg(claim({ revision: 2, report_status: "withdrawn", known_at: D(30) })); assert.equal(ask(r, 29).state, "applies"); assert.equal(ask(r, 30).state, "withdrawn"); assert.equal(ask(r, 10, 29).state, "applies"); });
test("expiry and findings", () => {
  const f = (status) => { const r = createRegister(); [dep(), dep({ id: "oracle", depends_on: [] }), claim({ findings: [{ id: "F", status }] })].forEach((x) => r.add(x)); return ask(r, 20).state; };
  assert.deepEqual(["open", "acknowledged", "fixed_unreviewed", "fixed_reviewed", "disputed"].map(f), ["review_required", "review_required", "review_required", "applies", "disputed"]);
  const r = reg(claim({ revision: 2, known_at: D(6), valid_until: D(15) })); assert.equal(ask(r, 14).state, "applies"); assert.equal(ask(r, 15).state, "invalidated");
});
test("dependency change: declared assumptions invalidate, undeclared ones need review, older ones do not count", () => {
  assert.deepEqual(causes(ask(reg(change({ subject_id: "oracle", surface: "oracle" })), 20)), ["assumption_changed"]);
  const deep = [dep({ revision: 2, known_at: D(2), depends_on: ["oracle", "bridge"] }), dep({ id: "bridge", depends_on: ["signer"] }), dep({ id: "signer", depends_on: ["pool"] })];
  const a = ask(reg(...deep, change({ subject_id: "signer", surface: "access_control" })), 20); assert.equal(a.state, "review_required"); assert.deepEqual(a.reasons[0].via, ["pool", "bridge"]);
  assert.equal(ask(reg(change({ subject_id: "oracle", surface: "oracle", effective_at: D(3), known_at: D(3) })), 20).state, "applies"); assert.deepEqual(causes(ask(reg(change({ subject_id: "oracle", surface: "oracle", effective_at: D(3) })), 20)), ["change_disclosed_after_review"]); assert.equal(ask(reg(change({ subject_id: "elsewhere" })), 20).state, "applies");
  const r = reg(...deep); assert.deepEqual([...dependencyClosure(r.asKnown(D(20)), "pool").keys()], ["oracle", "bridge", "signer"]);
});
test("a beacon upgrade changes every proxy attached to it", () => {
  const r = createRegister(); [dep({ proxy: "beacon", beacon_id: "beacon", code_hash: null, depends_on: [] }), dep({ id: "beacon", depends_on: [] }), claim({ assumes: [] })].forEach((x) => r.add(x));
  assert.equal(ask(r, 9).state, "applies"); r.add(change({ subject_id: "beacon" })); assert.deepEqual(causes(ask(r, 20)), ["implementation_changed"]);
  const loop = createRegister(); [dep({ proxy: "beacon", beacon_id: "pool", code_hash: null, depends_on: [] }), claim()].forEach((x) => loop.add(x)); assert.ok(causes(ask(loop, 20)).includes("proxy_unresolved"));
});
test("a rollback to reviewed code needs review, and a disputed or unidentified upgrade is not ignored", () => {
  assert.deepEqual(causes(ask(reg(change(), change({ id: "back", effective_at: D(12), known_at: D(12), new_code_hash: H("a") })), 20)), ["reverted_to_reviewed_code"]);
  assert.ok(causes(ask(reg(change({ confidence: "disputed", new_code_hash: H("a") })), 20)).includes("change_disputed")); assert.equal(ask(reg(change({ new_code_hash: null })), 20).state, "unverified"); assert.equal(ask(reg(change({ confidence: "retracted" })), 20).state, "applies");
});
test("incidents: disputed blocks, confirmed needs review, a corrected date keeps both answers", () => {
  assert.equal(ask(reg(incident({ confidence: "disputed" })), 20).state, "disputed"); assert.equal(ask(reg(incident()), 20).state, "review_required"); assert.equal(ask(reg(incident({ subject_ids: ["oracle"] })), 20).state, "review_required"); assert.equal(ask(reg(incident()), 11).state, "applies", "not disclosed yet");
  const r = reg(incident(), incident({ revision: 2, effective_at: D(3), known_at: D(25) })); assert.equal(ask(r, 24).state, "review_required"); assert.deepEqual([causes(ask(r, 24)), causes(ask(r, 25))], [["incident_after_review"], ["incident_disclosed_after_review"]]); assert.equal(ask(reg(incident({ effective_at: D(3), known_at: D(4) })), 25).state, "applies", "the reviewer could know"); assert.equal(ask(r, 20, 24).reasons[0].effective_at, D(8)); assert.equal(r.history("inc").length, 2);
});
test("a pause is a control state, not an invalidation", () => {
  const r = reg(change({ id: "p", stage: "paused", surface: "access_control", effective_at: D(10), known_at: D(10) })); assert.equal(ask(r, 9).pause_state, "not_recorded"); assert.equal(ask(r, 11).pause_state, "paused"); assert.equal(ask(r, 11).state, "applies");
  r.add(change({ id: "u", stage: "unpaused", surface: "access_control", effective_at: D(13), known_at: D(13) })); assert.equal(ask(r, 14).pause_state, "unpaused");
});
test("invalidation notices name the cause, the times and the dossiers", () => {
  const r = reg(change({ effective_at: D(10), known_at: D(11) })); assert.deepEqual(invalidations(r, { from: D(9), to: D(20), dossiers: { audit: ["d2", "d1"] } }), [{ claim_id: "audit", cause: "implementation_changed", state: "invalidated", record_id: "chg", effective_at: D(10), known_at: D(11), affected_dossier_ids: ["d1", "d2"] }]);
  assert.deepEqual(invalidations(r, { from: D(12), to: D(20) }), []); assert.deepEqual(invalidations(reg(), { from: D(9), to: D(20) }), []);
});
test("register: refuses bad records, conflicting revisions and out-of-order knowledge", () => {
  const r = reg(), code = (x) => { try { r.add(x); return null; } catch (e) { assert.ok(e instanceof RecordError); return e.code; } };
  assert.equal(code(claim()), null); assert.equal(code(claim({ valid_until: D(9) })), "revision_conflict"); assert.equal(code(claim({ revision: 2, known_at: D(4) })), "revision_order_conflicts_with_known_at"); assert.equal(code(change({ id: "audit", revision: 2 })), "kind_changed");
  assert.equal(code(change({ evidence: [] })), "evidence_required"); assert.equal(code(change({ stage: "done" })), "bad_stage"); assert.equal(code(change({ effective_at: D(20) })), "known_before_it_happened"); assert.equal(code(change({ new_code_hash: "b" })), "bad_code_hash"); assert.equal(code(dep({ id: "z", proxy: "beacon" })), "bad_beacon"); assert.equal(code(claim({ id: "z" }, { compiler: { version: "1" } })), "compiler_settings_incomplete"); assert.equal(code({ ...dep(), id: "z", kind: "score" }), "bad_kind"); assert.equal(code(dep({ id: "z", effective_at: "2026-02-30T00:00:00Z" })), "bad_time");
});
test("property: later knowledge never changes an as-of answer, and only a clean claim is shown as verified", () => {
  forAll({ seed: 41, runs: 300, gen: (r) => Array.from({ length: r.int(1, 7) }, (_, i) => { const e = r.int(2, 40), k = e + r.int(0, 10); return r.bool(0.7) ? change({ id: `c${i}`, effective_at: D(e), known_at: D(k), subject_id: r.pick(["pool", "oracle", "other"]), surface: r.pick(["implementation", "oracle", "admin"]), stage: r.pick(["proposed", "executed", "executed", "cancelled", "paused"]), confidence: r.pick(["confirmed", "confirmed", "disputed", "retracted"]), new_code_hash: r.pick([H("a"), H("b"), null]), proposal_id: r.pick(["P", "Q"]) }) : incident({ id: `i${i}`, effective_at: D(e), known_at: D(k), confidence: r.pick(["confirmed", "disputed", "retracted"]) }); }),
    prop: (rs) => { const full = reg(...rs); for (const n of [6, 15, 30, 50]) { const seen = reg(...rs.filter((x) => Date.parse(x.known_at) <= Date.parse(D(n)))); const a = ask(full, n); assert.deepEqual(a, ask(seen, n)); assert.equal(a.may_show_as_verified, a.reasons.length === 0); for (const x of a.reasons) assert.equal(CAUSES[x.cause], x.state); assert.ok(STATES.includes(a.state)); } } });
});
test("checklist: every item needs evidence, citations are pinned, and gaps are reported with dates", () => {
  assert.equal(new Set(CHECKLIST.map((c) => c.id)).size, CHECKLIST.length); for (const c of CHECKLIST) { assert.ok(c.evidence.length); for (const s of c.sources) assert.match(SOURCES[s].commit, /^[0-9a-f]{40}$/); }
  const all = Object.fromEntries(CHECKLIST.flatMap((c) => c.evidence).map((e) => [e, D(10)])), g = (held, n = 20) => gapReport({ deployment_id: "pool", held, asOf: D(n), maxAgeDays: 30 }).gaps;
  assert.equal(g(all).length, 0); assert.ok(g(all, 41).every((x) => x.state === "stale")); assert.equal(g(all, 40).length, 0); assert.equal(g({}).length, CHECKLIST.reduce((a, c) => a + c.evidence.length, 0)); assert.deepEqual([...new Set(g({ ...all, report: null }).map((x) => x.state))], ["never_verified"]); assert.deepEqual([...new Set(g({ ...all, report: D(21) }).map((x) => x.state))], ["verified_after_as_of"]);
  assert.throws(() => gapReport({ deployment_id: "p", held: {}, asOf: D(1) }), /max_age_required/);
});

// ---- regressions from the independent review -------------------------------
test("review 1: a change on a beacon proxy itself is not hidden by its beacon", () => { const r = createRegister(); [dep({ proxy: "beacon", beacon_id: "beacon", code_hash: null, depends_on: [] }), dep({ id: "beacon", depends_on: [] }), claim({ assumes: [] })].forEach((x) => r.add(x)); r.add(change()); assert.deepEqual(causes(ask(r, 20)), ["proxy_unresolved"]); assert.equal(ask(r, 9).state, "applies"); });
test("review 2: incidents and changes behind an assumed subject count", () => {
  const r = (...x) => { const g = createRegister(); [dep(), dep({ id: "bridge", depends_on: ["signer"] }), dep({ id: "signer", depends_on: [] }), claim({ assumes: [{ subject_id: "bridge", surface: "bridge" }] }), ...x].forEach((y) => g.add(y)); return ask(g, 20); };
  assert.equal(r().state, "applies"); assert.equal(r(incident({ subject_ids: ["bridge"], confidence: "disputed" })).state, "disputed"); assert.equal(r(incident({ subject_ids: ["bridge"] })).state, "review_required"); assert.deepEqual(causes(r(change({ subject_id: "signer", surface: "access_control" }))), ["undeclared_dependency_changed"]);
});
test("review 3: notices cover claims published in the window and claims already blocked", () => {
  const r = reg(change({ effective_at: D(15), known_at: D(15) })), later = createRegister(); [dep(), dep({ id: "oracle", depends_on: [] }), claim({ effective_at: D(10), known_at: D(10) }), change({ effective_at: D(15), known_at: D(15) })].forEach((x) => later.add(x)); assert.deepEqual(invalidations(later, { from: D(9), to: D(20) }).map((x) => x.cause), ["implementation_changed"]);
  r.add(claim({ revision: 2, known_at: D(18), report_status: "withdrawn" })); assert.deepEqual(invalidations(r, { from: D(16), to: D(20) }).map((x) => x.cause), ["report_withdrawn"]);
});
test("review 13: an empty scope, revision or compiler value is refused", () => { const bad = (scope) => assert.throws(() => createRegister().add(claim({}, scope)), RecordError); bad({ components: [] }); bad({ components: null }); bad({ source_revision: "" }); bad({ compiler: { version: "", optimizer_runs: 1, evm_version: "x", settings_digest: H("0") } }); });
test("review 14, 15: a corrected dependency list needs review; a later deployment state must be a change record", () => {
  assert.deepEqual(causes(ask(reg(dep({ revision: 2, known_at: D(12), depends_on: ["oracle2"] })), 20)), ["dependency_record_changed"]); assert.throws(() => reg(dep({ revision: 2, effective_at: D(15), known_at: D(15), code_hash: H("b") })), /record_a_change_instead/);
  assert.deepEqual(causes(ask(reg(dep({ id: "pool2" }), change({ effective_at: "2025-12-31T00:00:00Z", known_at: "2025-12-31T00:00:00Z", new_code_hash: H("a") })), 20)), ["change_history_inconsistent"]);
});
test("review 18, 19: unrelated changes do not hide a proposal; two different upgrades at one instant are inconsistent", () => {
  assert.equal(ask(reg(change({ id: "p", stage: "proposed" }), change({ id: "x", surface: "parameter" })), 20).pending_changes.length, 1); for (const [a, b] of [["a", "b"], ["b", "a"]]) assert.deepEqual(causes(ask(reg(change({ id: "c1", new_code_hash: H(a) }), change({ id: "c2", new_code_hash: H(b) })), 20)), ["change_history_inconsistent"]);
});
test("review 20: a refused record leaves nothing behind", () => { const r = reg(); assert.throws(() => r.add(change({ note: undefined }))); assert.equal(r.history("chg").length, 0); assert.equal(ask(r, 20).state, "applies"); });
test("an internal review is never shown as verified", () => assert.deepEqual(causes(ask(reg(claim({ revision: 2, known_at: D(6), claim_type: "internal_review" })), 20)), ["not_independent"]));
// ---- second review ----------------------------------------------------------
test("late news covers dependency code, later revisions and dependencies of dependencies", () => {
  const late = (o) => change({ subject_id: "oracle", surface: "implementation", effective_at: D(3), known_at: D(12), ...o }); assert.deepEqual(causes(ask(reg(late()), 20)), ["change_disclosed_after_review"]); assert.equal(ask(reg(late({ known_at: D(4) })), 20).state, "applies");
  assert.deepEqual(causes(ask(reg(late({ surface: "oracle", stage: "proposed", known_at: D(3) }), late({ surface: "oracle", revision: 2 })), 20)), ["change_disclosed_after_review"]);
  const old = (o) => incident({ effective_at: D(3), known_at: D(4), ...o }); assert.deepEqual(causes(ask(reg(old({ subject_ids: ["elsewhere"] }), old({ revision: 2, known_at: D(12), subject_ids: ["pool"] })), 20)), ["incident_disclosed_after_review"]); assert.deepEqual(causes(ask(reg(old({ confidence: "retracted" }), old({ revision: 2, known_at: D(12) })), 20)), ["incident_disclosed_after_review"]);
  assert.deepEqual(causes(ask(reg(dep({ id: "oracle", revision: 2, known_at: D(12), depends_on: ["signer"] })), 20)), ["dependency_record_changed"]);
});
test("one instant with two spellings is one instant; a return to reviewed code before the review needs nothing", () => {
  assert.deepEqual(causes(ask(reg(change({ id: "c1", new_code_hash: H("b") }), change({ id: "c2", new_code_hash: H("a"), effective_at: D(10).replace("Z", ".000Z") })), 20)), ["change_history_inconsistent"]);
  const at = (d, h) => change({ id: `c${d}`, effective_at: D(d), known_at: D(d), new_code_hash: H(h) }); assert.equal(ask(reg(at(2, "b"), at(3, "a")), 20).state, "applies"); assert.equal(ask(reg(at(7, "b"), at(8, "a")), 20).state, "review_required");
});
// ---- gaps found by the mutation run -----------------------------------------
test("boundary instants: a record counts from its exact time", () => {
  assert.deepEqual(causes(ask(reg(incident({ effective_at: D(5), known_at: D(5) })), 20)), ["incident_after_review"]); assert.deepEqual(causes(ask(reg(incident({ effective_at: D(10), known_at: D(10) })), 10)), ["incident_after_review"]); assert.equal(ask(reg(incident({ effective_at: D(11), known_at: D(10) })), 10).state, "applies");
  assert.deepEqual(causes(ask(reg(change({ subject_id: "oracle", surface: "oracle", effective_at: D(5), known_at: D(5) })), 20)), ["assumption_changed"]); assert.equal(ask(reg(), 5).state, "applies"); assert.equal(ask(reg(), 1, 6).state, "not_yet_effective"); assert.equal(ask(reg(change({ id: "p", stage: "proposed", effective_at: D(7), known_at: D(7) })), 7).pending_changes.length, 1);
  const none = createRegister(); [dep({ effective_at: D(12), known_at: D(1) }), dep({ id: "oracle", depends_on: [] }), claim()].forEach((x) => none.add(x)); assert.ok(causes(ask(none, 11)).includes("deployment_unknown")); assert.ok(!causes(ask(none, 12)).includes("deployment_unknown"));
});
test("cancellation is judged per proposal, by date", () => {
  const c = change({ id: "c", stage: "cancelled", proposal_id: "P", effective_at: D(8), known_at: D(8) }), x = (o) => change({ id: "x", surface: "parameter", proposal_id: "P", ...o }), hit = (...rs) => causes(ask(reg(...rs), 20, 40)).includes("execution_after_cancellation");
  assert.equal(hit(c, x()), true); assert.equal(hit(c, x({ effective_at: D(8), known_at: D(8) })), true); assert.equal(hit(c, x({ proposal_id: "Q" })), false); assert.equal(hit(c, x({ effective_at: D(7), known_at: D(8) })), false); assert.equal(hit(c, x({ stage: "queued" })), false); assert.equal(hit(c, x({ effective_at: D(25), known_at: D(25) })), false); assert.equal(hit({ ...c, effective_at: D(25), known_at: D(25) }, x({ effective_at: D(26), known_at: D(26) })), false);
  assert.equal(hit(change({ id: "c", stage: "cancelled", effective_at: D(8), known_at: D(8) }), change({ id: "x", surface: "parameter" })), false, "no proposal id, no link"); assert.equal(hit({ ...c, effective_at: D(20), known_at: D(20) }, x({ effective_at: D(20), known_at: D(20) })), true);
});
test("pauses: only this deployment, up to the date asked, latest last; a pause does not verify or invalidate", () => {
  const p = (id, d, stage, o = {}) => change({ id, stage, surface: "parameter", effective_at: D(d), known_at: D(d), ...o }), r = reg(p("b", 9, "unpaused"), p("a", 7, "paused"), p("z", 12, "paused", { subject_id: "oracle" }));
  assert.deepEqual([6, 7, 8, 9, 13].map((d) => ask(r, d, 30).pause_state), ["not_recorded", "paused", "paused", "unpaused", "unpaused"]); assert.equal(ask(reg(p("a", 7, "paused", { confidence: "disputed" })), 9).pause_state, "disputed"); assert.equal(ask(r, 13).state, "applies"); assert.equal(ask(reg(change({ id: "o", subject_id: "oracle", surface: "parameter", stage: "proposed" })), 13).pause_state, "not_recorded");
});
test("records about other subjects change nothing, and same-named records of another kind are not mixed up", () => {
  assert.equal(ask(reg(change({ subject_id: "elsewhere" }), incident({ subject_ids: ["elsewhere"] }), incident({ id: "i2", confidence: "retracted" })), 20).state, "applies"); assert.deepEqual(causes(ask(reg(change({ confidence: "disputed", surface: "parameter" })), 20)), ["change_disputed"]);
  const r = reg(incident({ id: "zz", subject_ids: ["elsewhere"] })); assert.equal(evaluate(r, { claim_id: "zz", effectiveAt: D(20) }).state, "unknown_claim"); assert.equal(evaluate(r, { claim_id: "zz", effectiveAt: D(20) }).may_show_as_verified, false);
});
test("reasons are listed worst first", () => { const a = ask(reg(incident(), incident({ id: "d", confidence: "disputed" }), change(), claim({ revision: 2, known_at: D(6), findings: [{ id: "F2", status: "open" }, { id: "F1", status: "open" }] })), 20), at = a.reasons.map((x) => STATES.indexOf(x.state)); assert.deepEqual(at, [...at].sort((x, y) => x - y)); assert.equal(a.state, a.reasons[0].state); assert.deepEqual(a.reasons.filter((x) => x.finding).map((x) => x.finding), ["F1", "F2"]); });
test("timeline: other proposals and retracted steps are left out", () => { const p = (o) => change({ surface: "parameter", proposal_id: "P", ...o }); const t = timeline(reg(p({ id: "a", stage: "proposed", effective_at: D(6), known_at: D(6) }), p({ id: "b", proposal_id: "Q", effective_at: D(7), known_at: D(7) }), p({ id: "c", stage: "queued", confidence: "retracted" })), { proposal_id: "P", knownAt: D(20) }); assert.deepEqual(t, { proposed_at: D(6), queued_at: null, executed_at: null, cancelled_at: null }); });
test("register: malformed fields, equal known times, sorted times and history", () => {
  const bad = (x) => assert.throws(() => createRegister().add(x), RecordError); for (const x of [dep({ id: "" }), dep({ id: 5 }), dep({ revision: 0 }), dep({ revision: 1.5 }), dep({ evidence: [] }), dep({ evidence: [""] }), dep({ evidence: [5] }), dep({ evidence: "x" }), claim({ scope: "x" }), claim({ scope: null }), claim({}, { components: [""] }), claim({}, { components: [5] }), incident({ subject_ids: [] }), incident({ subject_ids: "pool" })]) bad(x);
  const r = createRegister(); r.add(dep()); r.add(dep({ revision: 2 })); assert.equal(r.asKnown(D(1))[0].revision, 2, "same instant, higher revision"); assert.throws(() => r.add(dep({ revision: 3, known_at: "2025-12-01T00:00:00Z" })), /revision_order/); r.add(dep({ id: "b", known_at: D(9) })); r.add(dep({ id: "c", known_at: D(4) })); assert.deepEqual(r.knownTimes(), [D(1), D(4), D(9)]); r.add(dep({ revision: 4, known_at: D(12) })); r.add(dep({ revision: 3, known_at: D(11) })); assert.deepEqual(r.history("pool").map((x) => x.revision), [1, 2, 3, 4]);
});
test("gap report: the day limit is inclusive, one day is allowed, and the item count is right", () => {
  const e = CHECKLIST[0].evidence[0], g = (d, asOf, maxAgeDays) => gapReport({ deployment_id: "pool", held: { [e]: d }, asOf, maxAgeDays }), of = (r) => r.gaps.find((x) => x.evidence === e)?.state ?? null;
  assert.equal(of(g(D(1), D(2), 1)), null); assert.equal(of(g(D(1), "2026-01-02T00:00:01Z", 1)), "stale"); assert.equal(of(g(D(2), D(2), 1)), null); assert.equal(of(g(D(3), D(2), 1)), "verified_after_as_of"); assert.equal(g(D(1), D(2), 1).checked, CHECKLIST.flatMap((c) => c.evidence).length); assert.throws(() => g(D(1), D(2), 0), /max_age_required/);
});
// ---- gaps found by the full mutation run -------------------------------------
test("retracted steps and steps of other subjects never count", () => {
  const p = (id, stage, o = {}) => change({ id, stage, surface: "parameter", effective_at: D(7), known_at: D(7), ...o }); assert.equal(ask(reg(p("a", "paused", { confidence: "retracted" })), 20).pause_state, "not_recorded"); assert.deepEqual(ask(reg(p("b", "proposed", { subject_id: "elsewhere" })), 20).pending_changes, []); assert.deepEqual(ask(reg(p("c", "proposed", { confidence: "retracted" })), 20).pending_changes, []);
});
test("the last pause wins in any order of recording", () => {
  const p = (id, d, stage) => change({ id, stage, surface: "parameter", effective_at: D(d), known_at: D(30) }), xs = [p("m", 8, "paused"), p("a", 9, "unpaused"), p("z", 10, "paused"), p("c", 11, "unpaused")]; for (const order of [xs, [...xs].reverse(), [xs[2], xs[0], xs[3], xs[1]]]) { assert.equal(ask(reg(...order), 20, 30).pause_state, "unpaused"); assert.equal(ask(reg(...order), 10, 30).pause_state, "paused"); }
});
test("reasons of one state are ordered by cause and record, not by arrival", () => { const xs = [incident({ id: "i2" }), incident({ id: "i1" }), incident({ id: "i3", effective_at: D(3), known_at: D(12) })]; const a = ask(reg(...xs), 20), b = ask(reg(...[...xs].reverse()), 20); assert.deepEqual(a.reasons, b.reasons); assert.deepEqual(a.reasons.map((x) => x.record_id), ["i1", "i2", "i3"]); });
test("exact instants of a code change", () => {
  assert.deepEqual(causes(ask(reg(change({ effective_at: D(1), known_at: D(6), new_code_hash: H("a") })), 20)), [], "a change in the moment of deployment is consistent, and its code was reviewed");
  const back = (d) => reg(change({ id: "x", effective_at: D(3), known_at: D(3) }), change({ id: "back", effective_at: D(d), known_at: D(d), new_code_hash: H("a") })); assert.deepEqual(causes(ask(back(5), 20)), [], "back at the moment of the review"); const late = ask(back(6), 20); assert.deepEqual(late.reasons.map((x) => [x.cause, x.record_id]), [["reverted_to_reviewed_code", "back"]]);
  assert.deepEqual(causes(ask(reg(change({ id: "x", effective_at: D(3), known_at: D(3) }), change({ id: "y", effective_at: D(4), known_at: D(4), new_code_hash: H("a") }), change({ id: "same", effective_at: D(12), known_at: D(12), new_code_hash: H("a") })), 20)), [], "the same code again is no change");
});
test("an assumption about the contract itself is not a dependency, and known old changes stay old", () => {
  assert.deepEqual([...dependencyClosure(reg().asKnown(D(20)), "pool", ["pool", "oracle"]).keys()], ["oracle"]); assert.deepEqual(causes(ask(reg(change({ id: "o1", subject_id: "oracle", surface: "oracle", effective_at: D(2), known_at: D(2) }), change({ id: "o2", subject_id: "oracle", surface: "oracle", effective_at: D(3), known_at: D(3) })), 20)), []);
});
test("a beacon behind a beacon is judged by its code", () => {
  const r = createRegister(); [dep({ proxy: "beacon", beacon_id: "b1", code_hash: null, depends_on: [] }), dep({ id: "b1", proxy: "beacon", beacon_id: "b2", code_hash: null, depends_on: [] }), dep({ id: "b2", depends_on: [] }), claim({ assumes: [] })].forEach((x) => r.add(x)); assert.equal(ask(r, 9).state, "applies"); r.add(change({ subject_id: "b2" })); assert.deepEqual(causes(ask(r, 20)), ["implementation_changed"]);
});
