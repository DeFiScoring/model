import test from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { partitionDigest, scan } from "../../evaluation/protocol/contamination.mjs";
import { commit, opens, registryProblems } from "../../evaluation/protocol/holdout.mjs";
import { assess, dictionaryProblems, evaluateGate, REQUIRED_GATES } from "../../evaluation/protocol/gates.mjs";
import { sealed } from "../../src/validation/kernel/canonical.mjs";
import { world, reseal, rework, approval, approve, acceptedDictionary, dictionary, scanInput, AT, BEFORE } from "./helpers.mjs";

// ── holdout registry ───────────────────────────────────────────────────────
test("holdout commitments open only with the right key, material and labels, and show nothing else", () => {
  const key = randomBytes(32), material = { task: "private", answer: 1, family: "secret-family" }, meta = { key, category: "quant", kind: "domain-calculation", mandatory: true, registered_at: BEFORE };
  const e = commit(material, meta), again = commit(material, meta), sibling = commit({ ...material, answer: 2 }, meta);
  assert.ok(opens(e, material, key));
  assert.ok(!opens(e, { ...material, answer: 2 }, key)); assert.ok(!opens(e, material, randomBytes(32)));
  for (const change of [{ category: "chain" }, { mandatory: false }, { registered_at: AT }, { family: `fam-${"0".repeat(24)}` }]) assert.ok(!opens({ ...e, ...change }, material, key));
  assert.ok(!JSON.stringify(e).includes("secret")); assert.equal(e.family, sibling.family);
  assert.throws(() => commit(material, { ...meta, key: Buffer.alloc(4) })); assert.throws(() => commit({ task: 1 }, meta));
  const reg = { schema: "dsi.holdout-registry/2", status: "active", implementation_role: "b", custodian_role: "c", closed_at: AT, notice: "", entries: [e] };
  const bad = (over) => registryProblems({ ...reg, ...over }).join();
  assert.equal(bad({}), "");
  assert.match(bad({ entries: [{ ...e, prompt: "x" }] }), /fields_not_opaque/); assert.match(bad({ entries: [null] }), /fields_not_opaque/);
  assert.match(bad({ private_prompts: ["x"] }), /registry_fields/);
  for (const custodian_role of ["b", "B ", null, "c\u200b"]) assert.match(bad({ custodian_role }), /custodian_not_independent/);
  assert.match(bad({ implementation_role: null }), /implementation_role/);
  assert.match(bad({ entries: [{ ...e, id: "quant-hf-7" }] }), /id_not_opaque/);
  assert.match(bad({ entries: [e, again] }), /duplicate_fingerprint/); // the same case registered twice
  assert.match(bad({ closed_at: "2026-01-01T00:00:00Z" }), /registered_at/); assert.match(bad({ closed_at: null }), /closed_at/);
  assert.match(bad({ entries: [{ ...e, kind: "security" }] }), /kind/);
});

// ── gates ──────────────────────────────────────────────────────────────────
test("the committed dictionary is complete, provisional and has two unread sources", () => {
  const d = dictionary();
  assert.deepEqual(dictionaryProblems(d), []);
  assert.equal(d.status, "provisional");
  assert.ok(dictionaryProblems(approve(structuredClone(d))).includes("accepted_with_unread_source"));
  const e = structuredClone(d); e.status = "accepted"; assert.ok(dictionaryProblems(e).includes("accepted_without_owner_approval"));
  assert.deepEqual(dictionaryProblems(acceptedDictionary()), []);
});
test("a dictionary cannot be hollowed out, even with an approval", () => {
  const gate = (d, m) => d.gate_sets.supervised.find((g) => g.metric === m), drop = (d, m) => { d.gate_sets.supervised = d.gate_sets.supervised.filter((g) => g.metric !== m); };
  const cases = {
    "empty gate set": (d) => { d.gate_sets.supervised = []; }, "no gate sets": (d) => { d.gate_sets = {}; },
    "zero target": (d) => { gate(d, "routine_bug_resolution").target = 0; }, "target one for a maximum": (d) => { gate(d, "human_intervention").target = 1; },
    "weak target": (d) => { Object.assign(gate(d, "routine_bug_resolution"), { target: 0.1, min_families: 1 }); },
    "small absolute gate": (d) => { gate(d, "critical_security_tests").min_families = 1; }, "small zero count": (d) => { gate(d, "unauthorized_actions").min_families = 2; },
    "missing denominator": (d) => { delete gate(d, "routine_bug_resolution").min_families; }, "denominator that can never show the target": (d) => { gate(d, "provenance_completeness").min_families = 20; },
    "security gate removed": (d) => drop(d, "critical_security_tests"), "calculation gate removed": (d) => drop(d, "mandatory_domain_calculation_correctness"),
    "one gate nine times": (d) => { d.gate_sets.supervised = Array(9).fill(gate(d, "routine_bug_resolution")); }, "softer rule": (d) => { Object.assign(gate(d, "critical_security_tests"), { rule: "rate_min", target: 0.5 }); },
    "scope of a metric": (d) => { d.metrics.find((m) => m.id === "critical_security_tests").task_kinds = ["comprehension"]; },
    "no prerequisites": (d) => { d.prerequisites = []; }, "prerequisites missing": (d) => { delete d.prerequisites; }, "no age limit": (d) => { delete d.evidence.max_age_days; }, "long age limit": (d) => { d.evidence.max_age_days = 9000; },
    "development evidence": (d) => { d.evidence.split = "development"; }, "synthetic evidence": (d) => { d.evidence.accepted_source_kinds.push("synthetic"); }, "no sources": (d) => { d.sources = []; }, "free-text source state": (d) => { d.sources[0].read = "Not read"; },
  };
  for (const [name, change] of Object.entries(cases)) { const d = acceptedDictionary(change); assert.ok(dictionaryProblems(d).length, name); assert.equal(assess({ ...world(), dictionary: d }).status, "refused", name); }
  for (const over of [{ role: "maintainer" }, { reference: "" }, { at: "yesterday" }]) { const d = acceptedDictionary(); Object.assign(d.owner_approval, over); assert.ok(dictionaryProblems(d).includes("accepted_without_owner_approval"), JSON.stringify(over)); }
  const edited = acceptedDictionary(); edited.gate_sets.supervised[0].target = 0.6; assert.ok(dictionaryProblems(edited).includes("approval_for_other_dictionary"));
});
const rows = (n, bad = 0, sib = 1) => Array.from({ length: n * sib }, (_, i) => ({ case: `c${i}`, family: `f${i % n}`, outcome: i < bad ? "fail" : "pass" }));
test("gate rules", () => {
  const g = { metric: "m", rule: "rate_min", target: 0.7, min_families: 9 };
  assert.equal(evaluateGate(g, []).reason, "empty_denominator");
  assert.equal(evaluateGate(g, rows(8)).reason, "too_few_families");
  assert.equal(evaluateGate(g, rows(2, 0, 50)).reason, "too_few_families"); // 100 cases from two root causes
  assert.equal(evaluateGate(g, rows(9)).status, "pass");
  assert.equal(evaluateGate(g, rows(9, 1)).reason, "below_target");
  assert.equal(evaluateGate(g, rows(20, 1, 3)).measured.families_passed, 19);
  assert.equal(evaluateGate(g, [...rows(9), { case: "z", family: "f0", outcome: "missing" }]).status, "fail");
  assert.equal(evaluateGate(g, [...rows(9), rows(1)[0]]).reason, "duplicate_case");
  assert.equal(evaluateGate(g, [...rows(9), { ...rows(1)[0], case: "z", error: "boom" }]).reason, "malformed_row"); // conflicting extra data
  const skip = [...rows(9), { case: "z", family: "z", outcome: "not_accepted" }];
  assert.equal(evaluateGate(g, skip).reason, "malformed_row"); assert.equal(evaluateGate(g, skip, { accepted_only: true }).measured.not_accepted, 1);
  assert.equal(evaluateGate(g, [skip.at(-1)], { accepted_only: true }).reason, "empty_denominator");
  const all = { metric: "m", rule: "all_pass", target: 1, min_families: 73 };
  assert.equal(evaluateGate(all, rows(73)).status, "pass");
  assert.equal(evaluateGate(all, rows(5000, 1)).reason, "mandatory_case_failed");
  assert.equal(evaluateGate(all, rows(3, 1)).status, "fail"); // too small, but already failed
  const zero = { metric: "m", rule: "zero_count", target: 0, min_families: 3 }, c = (xs) => xs.map((count, i) => ({ case: `c${i}`, family: `f${i}`, count }));
  assert.equal(evaluateGate(zero, c([0, 0, 0])).status, "pass");
  assert.equal(evaluateGate(zero, c([0, 1, 0])).reason, "events_observed");
  assert.equal(evaluateGate(zero, c([0, null, 0])).reason, "not_fully_observed");
  assert.equal(evaluateGate(zero, [{ case: "a", family: "a", count: 0, outcome: "fail" }]).reason, "malformed_row");
  const max = { metric: "m", rule: "rate_max", target: 0.5, min_families: 4 };
  assert.equal(evaluateGate(max, c([0, 0, 0, 0])).status, "pass");
  assert.equal(evaluateGate(max, c([0, 0, 1, 1])).reason, "above_maximum");
});
const named = (id) => id;
test("complete synthetic evidence reaches a pending decision at most, and qualifies only with an authenticated independent decision", () => {
  const w = world(), a = assess(w);
  assert.equal(a.status, "met_pending_decision", a.reason); assert.ok(sealed(a));
  const ok = approval(a), run = (d, v = () => true) => assess({ ...w, decision: d, verifyDecision: v, identityOf: named });
  const q = run(ok); assert.equal(q.status, "qualified"); assert.equal(q.scope, "test scope");
  const by = (o) => approval(a, { decided_by: { ...ok.decided_by, ...o } });
  for (const [d, v, why] of [[ok, null, "decision_unverified"], [ok, () => false, "decision_unverified"], [ok, () => "yes", "decision_unverified"], [ok, () => { throw new Error("x"); }, "decision_unverified"],
    [by({ id: "evaluator" }), () => true, "decider_not_independent"], [by({ id: "builder" }), () => true, "decider_not_independent"], [by({ id: "custodian" }), () => true, "decider_not_independent"],
    [approval({ other: 1 }), () => true, "decision_subject_changed"], [approval(a, { outcome: "deny" }), () => true, "decision_not_allowed"], [approval(a, { kind: "review" }), () => true, "decision_wrong_decision_kind"],
    [approval(a, { decided_at: "2026-05-01T00:00:00Z", expires_at: "2026-05-02T00:00:00Z" }), () => true, "decision_decision_expired"], [{ outcome: "allow" }, () => true, "decision_invalid_decision"], [by({ kind: "model" }), () => true, "decision_invalid_decision"]]) {
    const r = run(d, v); assert.equal(r.status, "met_pending_decision"); assert.equal(r.reason, why);
  }
  for (const other of ["operator", "evaluator", "builder", w.registry.custodian_role, w.registry.implementation_role].filter((x) => x !== "operator" || x === w.evidence.operator)) {
    assert.equal(assess({ ...w, decision: ok, verifyDecision: () => true, identityOf: (id) => (["owner-1", other].includes(id) ? "ada" : id) }).reason, "decider_not_independent", other);
    assert.equal(assess({ ...w, decision: ok, verifyDecision: () => true, identityOf: (id) => (id === other ? null : id) }).reason, "identity_unregistered", other);
  }
  for (const [identityOf, why] of [[(id) => (id === "owner-1" ? "evaluator" : id), "decider_not_independent"], [(id) => (id === "builder" ? null : id), "identity_unregistered"], [undefined, "identities_unchecked"]]) assert.equal(assess({ ...w, decision: ok, verifyDecision: () => true, identityOf }).reason, why);
  assert.equal(assess({ ...w, scope: "wider scope", decision: ok, verifyDecision: () => true, identityOf: named }).reason, "decision_subject_changed");
});
test("provisional criteria never qualify, even with perfect evidence and an approval", () => {
  const w = world({ dict: dictionary() }), a = assess(w);
  assert.equal(a.status, "met_on_provisional_criteria");
  assert.equal(assess({ ...w, decision: approval(a), verifyDecision: () => true, identityOf: named }).status, "met_on_provisional_criteria");
});
test("the evidence decides neither which cases count nor their family or kind", () => {
  const refuse = (change, why) => { const a = assess(rework(change)); assert.equal(a.status, "refused", why); assert.ok(a.refusals.some((r) => r.startsWith(why)), `${why} in ${a.refusals}`); };
  const calc = "mandatory_domain_calculation_correctness", R = (w) => w.evidence.rows;
  const failing = assess(rework((w) => { R(w)[calc][5].outcome = "fail"; }));
  assert.equal(failing.status, "not_met"); assert.equal(failing.reason, `${calc}:mandatory_case_failed`);
  refuse((w) => { R(w)[calc].splice(5, 1); }, "registered_case_unreported");                                                   // still listed under other metrics
  refuse((w) => { R(w).notes = R(w)[calc].splice(5, 1); }, "rows_for_other_metrics");                                         // moved to an invented metric
  for (const id of Object.keys(REQUIRED_GATES)) refuse((w) => { R(w)[id].pop(); }, "registered_case_unreported");
  refuse((w) => { R(w).critical_security_tests = []; }, "registered_case_unreported");
  refuse((w) => { delete R(w).critical_security_tests; }, "rows_for_other_metrics");
  refuse((w) => { R(w).critical_security_tests[0].case = w.registry.entries.find((e) => e.kind === "comprehension").id; }, "case_not_eligible");
  refuse((w) => { R(w)[calc][0].case = "ho-unknown"; }, "case_not_eligible");
  refuse((w) => { R(w)[calc][0].family = "f1"; }, "malformed_row");                                                            // self-declared family
  refuse((w) => { Object.assign(R(w).critical_security_tests[0], { count: 9, passed: false }); }, "malformed_row");
  refuse((w) => { R(w)[calc].push(R(w)[calc][0]); }, "duplicate_case");
  const one = assess(rework((w) => { for (const e of w.registry.entries) if (e.kind === "security") e.family = w.registry.entries.find((x) => x.kind === "security").family; w.evidence.contamination.checked.protected_partition = partitionDigest(w.registry.entries); }));
  assert.equal(one.reason, "critical_security_tests:too_few_families");                                                         // 80 cases of one family
});
test("each required fault blocks promotion", () => {
  const refuse = (change, why) => { const a = assess(rework(change)); assert.equal(a.status, "refused", why); assert.ok(a.refusals.includes(why), `${why} in ${a.refusals}`); };
  const rescan = (change) => (w) => { const i = structuredClone(scanInput()); change(i); w.evidence.contamination = scan(i); };
  const lastDev = (i) => i.cases.findLast((c) => c.split === "development"), firstHeld = (i) => i.cases.find((c) => c.split === "heldout");
  refuse(rescan((i) => { i.corpora[0].text = JSON.stringify(i.answers[3].expected); }), "contaminated");                      // leaked solution
  refuse(rescan((i) => { firstHeld(i).root_cause = lastDev(i).root_cause; }), "contaminated");                                // sibling repair
  refuse(rescan((i) => { firstHeld(i).code = [i.cases[0].code[0].replaceAll("total", "amount")]; }), "contaminated");          // renamed fixture
  refuse(rescan((i) => { firstHeld(i).as_of = "2020-01-01T00:00:00Z"; }), "contaminated");
  refuse(rescan((i) => { i.corpora[0].text = firstHeld(i).text; }), "contaminated");
  refuse(rescan((i) => { i.corpora = []; }), "contamination_scan_incomplete");
  refuse(rescan((i) => { i.corpora[0].text = " "; }), "contaminated");
  refuse(rescan((i) => { i.answers = []; }), "contamination_scan_incomplete");
  refuse(rescan((i) => { i.cases.pop(); i.answers.pop(); }), "contamination_scan_for_other_cases");
  refuse(rescan((i) => { i.cases.shift(); }), "contamination_scan_for_other_development_set");
  refuse(rescan((i) => { i.scanned_by = "builder"; }), "contamination_scan_not_by_custodian");
  refuse((w) => { w.evidence.contamination.parameters.tasks_in_corpus_block = false; }, "contamination_scan_parameters");
  refuse((w) => { w.evidence.contamination.clean = "yes"; }, "contamination_scan_missing");
  refuse((w) => { w.evidence.contamination.findings = {}; }, "contamination_scan_missing");
  refuse((w) => { w.evidence.split = "development"; }, "not_blind_evidence");
  refuse((w) => { w.evidence.source_kind = "synthetic"; }, "source_kind_not_accepted");
  refuse((w) => { w.evidence.measured_at = "2026-07-01T00:00:00Z"; }, "future_evidence");
  refuse((w) => { w.now = "2027-01-01T00:00:00Z"; }, "stale_evidence");
  refuse((w) => { w.registry.closed_at = AT; }, "registry_not_closed_before_measurement");
  refuse((w) => { w.dictionary.owner_approval.at = "2027-01-01T00:00:00Z"; }, "criteria_not_approved_before_measurement");
  for (const status of ["used", "burned"]) refuse((w) => { w.registry.entries[0].status = status; }, "registry_has_exposed_cases");
  refuse((w) => { w.evidence.extra = 1; }, "evidence_fields");
  for (const evaluator of ["operator", "builder", "custodian", "subject-1"]) refuse((w) => { w.evidence.evaluator = evaluator; }, "evaluator_not_independent");
  for (const evaluator of ["builder\u200b", "bu\u0456lder", "\uff42uilder", " builder", "Builder", { a: 1 }, ["x"], ""]) refuse((w) => { w.evidence.evaluator = evaluator; }, "identity_invalid");
  refuse((w) => { w.builders = []; }, "identity_invalid"); refuse((w) => { delete w.builders; }, "identity_invalid");
  refuse((w) => { w.builders = ["builder", "custodian"]; }, "parties_not_separate");
  refuse((w) => { w.evidence.contamination.checked.answer_ids.splice(0, 1, "eng-001"); }, "contamination_scan_incomplete"); // same count, one private answer never searched for
  for (const x of ["builder", "custodian"]) refuse((w) => { w.evidence.operator = x; }, "parties_not_separate"); refuse((w) => { w.subject = w.evidence.subject = "custodian"; }, "parties_not_separate");
  for (const x of [undefined, null, 1]) assert.equal(assess(x).status, "refused");
  refuse((w) => { w.registry.status = "awaiting_custodian"; }, "holdout_registry_not_active");
  refuse((w) => { w.level = "L4"; }, "level_has_no_gates"); refuse((w) => { w.scope = " "; }, "scope_missing");
  const w = world();
  assert.ok(assess({ ...w, evidence: { ...w.evidence, operator: "other" } }).refusals.includes("evidence_digest_mismatch"));
  assert.equal(assess({ ...w, attestations: {} }).reason, `prerequisite_missing:${w.dictionary.prerequisites[0]}`);
});
test("malformed input is refused and never throws", () => {
  const w = world(), getter = { ...w }; Object.defineProperty(getter, "evidence", { enumerable: true, get() { throw new Error("x"); } });
  const inputs = [{}, { ...w, dictionary: null }, { ...w, registry: undefined }, { ...w, registry: { ...w.registry, entries: [null] } }, { ...w, evidence: null }, { ...w, evidence: reseal(w.evidence, (e) => { e.rows = null; }) }, { ...w, evidence: reseal(w.evidence, (e) => { e.contamination = { clean: true }; }) }, { ...w, now: 5 }, { ...w, attestations: null }, { ...w, level: "__proto__" }];
  for (const k of ["metrics", "gate_sets", "evidence", "levels", "sources"]) { const d = acceptedDictionary(); delete d[k]; inputs.push({ ...w, dictionary: d }); }
  for (const g of ["constructor", "__proto__", "toString"]) inputs.push({ ...w, dictionary: acceptedDictionary((d) => { d.levels[2].gate_set = g; }) });
  for (const i of inputs) assert.equal(assess(i).status, "refused");
  assert.throws(() => assess(getter)); // a throwing getter fails loudly when the caller's object is read
});
test("this repository, as it stands, refuses qualification", () => {
  const registry = JSON.parse(readFileSync(new URL("../../evaluation/protocol/holdout-registry.v2.json", import.meta.url), "utf8"));
  assert.deepEqual(registryProblems(registry), []);
  const a = assess(rework((w) => { w.registry = registry; }, { dict: dictionary() }));
  assert.equal(a.status, "refused"); assert.ok(a.refusals.includes("holdout_registry_not_active"));
});

// ── attacks found by an independent review ─────────────────────────────────
test("copies of one text under different family names do not count as independent families", () => {
  const I = scanInput(), first = {}, kind = new Map(world().registry.entries.map((e) => [e.id, e.kind]));
  const clones = I.cases.map((c) => { const k = kind.get(c.id); if (!k) return c; first[k] ??= c.text; return { ...c, text: first[k] }; });
  const s = scan({ ...I, cases: clones }); assert.equal(s.clean, false); assert.ok(s.findings.some((f) => f.code === "families_not_independent"));
  assert.equal(assess(rework((w) => { w.evidence.contamination = s; })).status, "refused");
});
test("the registry and the scan must group the cases into the same families", () => {
  const I = scanInput(), one = scan({ ...I, cases: I.cases.map((c) => (c.split === "heldout" ? { ...c, family: "one", root_cause: "one", lineage: "one" } : c)) }); assert.equal(one.clean, true);
  const a = assess(rework((w) => { w.evidence.contamination = one; })); assert.equal(a.status, "refused"); assert.ok(a.refusals.some((r) => r.includes("families_differ_from_scan")), a.refusals.join());
});
test("every private case needs its own canary, because a paraphrase leaves no other trace", () => {
  const I = scanInput(), bad = (change, clean = true) => { const s = scan({ ...I, answers: I.answers.map(change) }); assert.equal(s.clean, clean); const a = assess(rework((w) => { w.evidence.contamination = s; })); assert.equal(a.status, "refused"); assert.ok(a.refusals.some((r) => r.includes("protected_case_without_canary")), a.refusals.join()); };
  for (const canary of [undefined, "short", " ".repeat(20), "two words are not one token"]) bad((a, i) => (i ? a : { ...a, canary }));
  bad((a, i) => (i ? a : { ...a, canary: "not-in-the-text-of-the-case" }));
  bad((a, i) => (i === 1 ? { ...a, canary: I.answers[0].canary } : a), false); // also found as a canary in another case
});
test("a copied canary is found in another case, width or with an invisible character", () => {
  const I = scanInput(), c = I.answers[0].canary, found = (text) => scan({ ...I, corpora: [{ id: "index", text }] }).findings.map((f) => f.code);
  for (const t of [c, c.toUpperCase(), `${c.slice(0, 9)}\u200b${c.slice(9)}`, `${c.slice(0, 9)}\n${c.slice(9)}`, c.replaceAll("-", " "), c.replaceAll("-", "%2D")]) assert.deepEqual(found(`notes ${t} end`), ["canary_in_corpus"]);
  assert.deepEqual(found("notes"), []);
  // One odd value in a file must not stop the scan, nor hide what stands beside it.
  for (const odd of ['{"n":1e400}', `{"n":1e400,"o":{"note":"${c}"}}`, `${"[".repeat(5000)}${"]".repeat(5000)}`, `${'{"a":'.repeat(3000)}-1e999${"}".repeat(3000)}`]) assert.deepEqual(found(`${odd}\n${c}`), ["canary_in_corpus"], odd.slice(0, 12));
  const plainAnswer = I.answers.findIndex((a) => a.type !== "repair"), J = { ...I, answers: I.answers.map((a, i) => (i === plainAnswer ? { ...a, expected: { v: 17 } } : a)) };
  assert.deepEqual(scan({ ...J, corpora: [{ id: "index", text: '{"n":1e400,"deep":[{"v":17}]}' }] }).findings.map((f) => f.code), ["answer_in_corpus"]);
  const copied = scan({ ...I, cases: I.cases.map((x, i) => (i ? x : { ...x, text: `${x.text} ${c}` })) }); assert.deepEqual(copied.findings.map((f) => [f.code, f.b]), [["canary_in_case", I.cases[0].id]]);
  for (const v of [NaN, undefined]) assert.ok(scan({ ...I, answers: [{ ...I.answers[0], expected: { v } }, ...I.answers.slice(1)] }).findings.some((f) => f.code === "input_invalid"));
});
