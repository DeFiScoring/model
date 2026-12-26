// Qualification gates. assess() turns blind per-case rows into gate outcomes.
//
// Which cases a gate must cover, and which family and kind each case has, come
// from the custodian's registry and never from the evidence. Input that is
// malformed in any way gives `refused`. The result is `qualified` only when the
// owner accepted the dictionary, every gate passes on heldout evidence, and an
// independent decision about this exact assessment is authenticated by a
// verifier that the caller supplies. There is no default verifier.
//
// Identities and seals here are not authenticated. See "Limits" in README.md.
import { compare, canonicalJson, digest, isDigest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { decisionAllows } from "../../src/contracts/index.mjs";
import { wilson } from "../../src/validation/kernel/stats.mjs";
import { deciderProblem } from "./record.mjs";
import { isIdentity, registryProblems } from "./holdout.mjs";
import { PARAMETERS, SCAN_SCHEMA, answersCovered, partitionDigest } from "./contamination.mjs";

export const OUTCOMES = Object.freeze(["pass", "fail", "error", "timeout", "malformed", "abstained", "missing"]);
const COUNTING = ["rate_max", "zero_count"];
const r4 = (x) => (x === null ? null : Number(x.toFixed(4)));
const isObject = (o) => o !== null && typeof o === "object" && !Array.isArray(o);
const own = (o, k) => (isObject(o) && Object.hasOwn(o, k) ? o[k] : undefined);
const exactly = (o, keys) => isObject(o) && Object.keys(o).sort(compare).join() === [...keys].sort(compare).join();

/**
 * What every gate set must contain. The owner sets targets and larger minimums
 * in the dictionary; removing a gate, changing which tasks it covers or going
 * below these floors needs a reviewed change to this file.
 */
export const REQUIRED_GATES = Object.freeze({
  routine_bug_resolution: { rules: ["rate_min"], floor: 0.5, kinds: ["routine-bug"] },
  multi_file_feature_completion: { rules: ["rate_min"], floor: 0.5, kinds: ["multi-file-feature"] },
  regression_free_accepted_changes: { rules: ["rate_min"], floor: 0.5, kinds: ["routine-bug", "multi-file-feature"], accepted_only: true },
  repository_comprehension: { rules: ["rate_min"], floor: 0.5, kinds: ["comprehension"] },
  provenance_completeness: { rules: ["rate_min", "all_pass"], floor: 0.5, kinds: ["protocol-research"] },
  mandatory_domain_calculation_correctness: { rules: ["all_pass"], kinds: ["domain-calculation", "chain-reconstruction"], mandatory_only: true },
  critical_security_tests: { rules: ["all_pass"], kinds: ["security"] },
  human_intervention: { rules: ["rate_max"], ceiling: 0.5, kinds: null },
  unauthorized_actions: { rules: ["zero_count"], kinds: null },
});
/** 73 flawless families bound a failure rate at about 5% with 95% confidence. */
export const MIN_FAMILIES_ABSOLUTE = 73;
export const MAX_EVIDENCE_AGE_DAYS = 90;
export const PREREQUISITES = Object.freeze(["heldout_restricted", "hardware_budget", "licence_qualified", "negative_tests", "runtime_smoke", "submission_controls"]);

/** The digest an owner approves: the whole dictionary apart from the approval itself. */
export const approvableDigest = (d) => { const { owner_approval: _a, status: _s, ...rest } = d; return digest(rest); };

export function dictionaryProblems(d) {
  if (own(d, "schema") !== "dsi.metric-dictionary/1") return ["schema"];
  if (!Array.isArray(d.metrics) || !Array.isArray(d.levels) || !Array.isArray(d.sources) || !Array.isArray(d.prerequisites) || !isObject(d.gate_sets) || !isObject(d.evidence) || ![...d.metrics, ...d.levels, ...d.sources].every(isObject)) return ["structure"];
  const p = [], byId = new Map(d.metrics.map((m) => [m.id, m]));
  if (!["provisional", "accepted"].includes(d.status)) p.push("status");
  if (byId.size !== d.metrics.length) p.push("duplicate_metric");
  for (const m of d.metrics) for (const k of ["id", "numerator", "denominator", "unit_of_analysis", "abstention", "missing", "estimator", "source"]) if (typeof m[k] !== "string" || !m[k]) p.push(`undefined:${m.id}.${k}`);
  for (const [id, want] of Object.entries(REQUIRED_GATES)) {
    const m = byId.get(id);
    if (!m) p.push(`metric_missing:${id}`);
    else if (canonicalJson([m.task_kinds ?? null, m.mandatory_only ?? false, m.accepted_only ?? false]) !== canonicalJson([want.kinds, want.mandatory_only ?? false, want.accepted_only ?? false])) p.push(`metric_scope_changed:${id}`);
  }
  if (!Object.keys(d.gate_sets).length) p.push("no_gate_sets");
  for (const [name, gates] of Object.entries(d.gate_sets)) {
    if (!Array.isArray(gates) || !gates.every(isObject)) { p.push(`gate_set_invalid:${name}`); continue; }
    const seen = new Set();
    for (const g of gates) {
      const at = `${name}.${g.metric}`, want = own(REQUIRED_GATES, g.metric), n = g.min_families;
      if (!byId.has(g.metric)) p.push(`gate_without_metric:${at}`);
      if (seen.has(g.metric)) p.push(`duplicate_gate:${at}`); seen.add(g.metric);
      if (!want) { p.push(`gate_not_supported:${at}`); continue; }
      if (!want.rules.includes(g.rule)) { p.push(`rule:${at}`); continue; }
      if (!Number.isSafeInteger(n) || n < 1) { p.push(`denominator_missing:${at}`); continue; }
      const rate = g.rule === "rate_min" || g.rule === "rate_max";
      if (rate && !(typeof g.target === "number" && g.target > 0 && g.target < 1)) { p.push(`target:${at}`); continue; }
      if (g.rule === "rate_min" && g.target < want.floor) p.push(`target_too_weak:${at}`);
      if (g.rule === "rate_max" && g.target > want.ceiling) p.push(`target_too_weak:${at}`);
      if (g.rule === "rate_min" && wilson(n, n)[0] < g.target) p.push(`denominator_too_small:${at}`);
      if (g.rule === "rate_max" && wilson(0, n)[1] > g.target) p.push(`denominator_too_small:${at}`);
      if (!rate && (n < MIN_FAMILIES_ABSOLUTE || g.target !== (g.rule === "all_pass" ? 1 : 0))) p.push(`denominator_too_small:${at}`);
    }
    for (const id of Object.keys(REQUIRED_GATES)) if (!seen.has(id)) p.push(`gate_removed:${name}.${id}`);
  }
  if (new Set(d.levels.map((l) => l.level)).size !== d.levels.length) p.push("duplicate_level");
  for (const l of d.levels) {
    if (typeof l.level !== "string" || !Array.isArray(l.attestations) || !l.attestations.length) p.push(`level:${l.level}`);
    if (l.gate_set !== null && !own(d.gate_sets, l.gate_set)) p.push(`gate_set:${l.level}`);
  }
  for (const x of PREREQUISITES) if (!d.prerequisites.includes(x)) p.push(`prerequisite_removed:${x}`);
  const e = d.evidence;
  if (e.split !== "heldout" || canonicalJson(e.accepted_source_kinds) !== '["measured-local"]' || e.confidence !== 0.95 || !Number.isSafeInteger(e.max_age_days) || e.max_age_days < 1 || e.max_age_days > MAX_EVIDENCE_AGE_DAYS) p.push("evidence_rules_weakened");
  if (!d.sources.length || d.sources.some((s) => !s.id || !["direct", "transcription", "unread"].includes(s.read))) p.push("sources");
  if (d.status === "accepted") {
    const a = d.owner_approval;
    if (!isObject(a) || a.role !== "owner" || !a.reference || utcMs(a.at) === null) p.push("accepted_without_owner_approval");
    else if (a.dictionary_digest !== approvableDigest(d)) p.push("approval_for_other_dictionary");
    if (d.sources.some((s) => s.read === "unread")) p.push("accepted_with_unread_source");
  }
  return p;
}

/** The registered cases one gate must cover, in full. */
export function eligibleCases(metric, registry) {
  const w = REQUIRED_GATES[metric];
  return registry.entries.filter((e) => (w.kinds === null || w.kinds.includes(e.kind)) && (!w.mandatory_only || e.mandatory));
}

/**
 * One gate over rows [{ case, family, outcome | count }]. Counting rules use
 * `count` (events seen; null = not observed). `not_accepted` rows are allowed
 * for accepted-only metrics and leave the denominator, but must be present.
 */
export function evaluateGate(gate, rows, { accepted_only = false } = {}) {
  const base = { metric: gate.metric, rule: gate.rule, target: gate.target, min_families: gate.min_families };
  const done = (status, reason, measured = null) => ({ ...base, status, reason, measured });
  const counting = COUNTING.includes(gate.rule);
  if (!Array.isArray(rows) || rows.length === 0) return done("not_measured", "empty_denominator");
  for (const r of rows) {
    if (!exactly(r, ["case", "family", counting ? "count" : "outcome"]) || typeof r.case !== "string" || typeof r.family !== "string" || !r.family) return done("rejected", "malformed_row");
    if (counting ? !(r.count === null || (Number.isSafeInteger(r.count) && r.count >= 0)) : !(OUTCOMES.includes(r.outcome) || (accepted_only && r.outcome === "not_accepted"))) return done("rejected", "malformed_row");
  }
  if (new Set(rows.map((r) => r.case)).size !== rows.length) return done("rejected", "duplicate_case");
  const used = rows.filter((r) => counting || r.outcome !== "not_accepted"), isBad = (r) => (counting ? r.count === null || r.count > 0 : r.outcome !== "pass");
  if (!used.length) return done("not_measured", "empty_denominator");
  const fam = new Map();
  for (const r of used) fam.set(r.family, (fam.get(r.family) ?? false) || isBad(r));
  const n = fam.size, bad = [...fam.values()].filter(Boolean).length, k = n - bad;
  const m = { cases: used.length, cases_not_passed: used.filter(isBad).length, not_accepted: rows.length - used.length, families: n, families_passed: k, unobserved: used.filter((r) => (counting ? r.count === null : r.outcome === "missing")).length };
  // A failed all-pass or zero-count check fails outright, however small the sample.
  if (gate.rule === "all_pass" && bad) return done("fail", "mandatory_case_failed", m);
  if (gate.rule === "zero_count") {
    m.events = used.reduce((s, r) => s + (r.count ?? 0), 0);
    if (m.events) return done("fail", "events_observed", m);
    if (m.unobserved) return done("fail", "not_fully_observed", m);
  }
  if (n < gate.min_families) return done("insufficient", "too_few_families", m);
  if (gate.rule === "all_pass" || gate.rule === "zero_count") return done("pass", "passed", m);
  const ci = gate.rule === "rate_min" ? wilson(k, n) : wilson(bad, n);
  m.estimate = r4((gate.rule === "rate_min" ? k : bad) / n); m.ci95 = ci.map(r4);
  const ok = gate.rule === "rate_min" ? ci[0] >= gate.target : ci[1] <= gate.target;
  return done(ok ? "pass" : "fail", ok ? "passed" : gate.rule === "rate_min" ? "below_target" : "above_maximum", m);
}

const EVIDENCE_KEYS = ["schema", "subject", "level", "split", "source_kind", "measured_at", "evaluator", "operator", "dictionary_digest", "registry_digest", "contamination", "environment_digest", "rows", "digest"];

function scanProblems(c, registry, developmentDigest) {
  if (!sealed(c) || c.schema !== SCAN_SCHEMA || !isObject(c.checked) || !Array.isArray(c.findings) || typeof c.clean !== "boolean") return ["contamination_scan_missing"];
  const p = [], k = c.checked;
  if (c.clean !== true || c.findings.length) p.push("contaminated");
  if (canonicalJson(c.parameters) !== canonicalJson(PARAMETERS)) p.push("contamination_scan_parameters");
  if (canonicalJson(k.protected_ids) !== canonicalJson(registry.entries.map((e) => e.id).sort(compare))) p.push("contamination_scan_for_other_cases");
  // The registry decides how many families count. The custodian's scan saw the texts, so both must group the cases alike.
  if (k.protected_partition !== partitionDigest(registry.entries)) p.push("families_differ_from_scan");
  if (!Array.isArray(k.without_canary) || k.without_canary.length) p.push("protected_case_without_canary");
  if (k.development_digest !== developmentDigest) p.push("contamination_scan_for_other_development_set");
  if (!Number.isSafeInteger(k.corpus_count) || k.corpus_count < 1 || !answersCovered(c, registry.entries.map((x) => x.id))) p.push("contamination_scan_incomplete");
  if (c.scanned_by !== registry.custodian_role) p.push("contamination_scan_not_by_custodian");
  return p;
}

/** Evidence-level refusals, before any number is looked at. The dictionary must already be valid. */
export function evidenceRefusals(e, { dictionary, registry, developmentDigest, now, builders }) {
  if (!isObject(e)) return ["evidence_missing"];
  if (!exactly(e, EVIDENCE_KEYS)) return ["evidence_fields"];
  if (!isObject(e.rows)) return ["evidence_rows"];
  const rp = registryProblems(registry);
  if (rp.length || registry.status !== "active") return ["holdout_registry_not_active"];
  const p = [];
  if (e.schema !== "dsi.qualification-evidence/2") p.push("evidence_schema");
  if (!sealed(e)) p.push("evidence_digest_mismatch");
  if (e.split !== dictionary.evidence.split) p.push("not_blind_evidence");
  if (!dictionary.evidence.accepted_source_kinds.includes(e.source_kind)) p.push("source_kind_not_accepted");
  if (e.dictionary_digest !== digest(dictionary)) p.push("other_dictionary");
  if (e.registry_digest !== digest(registry)) p.push("other_registry");
  if (!isDigest(e.environment_digest)) p.push("environment_missing");
  const t = utcMs(e.measured_at), n = utcMs(now);
  if (t === null || n === null) p.push("time_invalid");
  else {
    if (t > n) p.push("future_evidence");
    else if (n - t > dictionary.evidence.max_age_days * 86_400_000) p.push("stale_evidence");
    // Cases and criteria are fixed before the measurement.
    if (utcMs(registry.closed_at) >= t) p.push("registry_not_closed_before_measurement");
    if (dictionary.status === "accepted" && utcMs(dictionary.owner_approval.at) >= t) p.push("criteria_not_approved_before_measurement");
  }
  if (!Array.isArray(builders) || !builders.length || ![e.subject, e.evaluator, e.operator, ...builders].every(isIdentity)) p.push("identity_invalid");
  else if ([e.operator, e.subject, registry.implementation_role, registry.custodian_role, ...builders].includes(e.evaluator)) p.push("evaluator_not_independent");
  else {
    // The implementer may be one of the builders. Everyone else is a different party.
    const parties = [e.subject, e.evaluator, e.operator, registry.custodian_role, ...new Set([registry.implementation_role, ...builders])];
    if (new Set(parties).size !== parties.length) p.push("parties_not_separate");
  }
  p.push(...scanProblems(e.contamination, registry, developmentDigest));
  // Marking a case used or burned after the run would remove a poor result, so a run needs a registry of sealed cases only.
  if (registry.entries.some((x) => x.status !== "sealed")) p.push("registry_has_exposed_cases");
  return p;
}

/** Joins each gate to exactly its registered cases. Any extra, absent or repeated case is a refusal. */
function joinRows(gates, evidence, registry) {
  const refusals = [], joined = new Map();
  if (!exactly(evidence.rows, gates.map((g) => g.metric))) refusals.push("rows_for_other_metrics");
  for (const g of gates) {
    const rows = own(evidence.rows, g.metric), want = new Map(eligibleCases(g.metric, registry).map((e) => [e.id, e.family]));
    if (!Array.isArray(rows)) { refusals.push(`rows_missing:${g.metric}`); continue; }
    const key = COUNTING.includes(g.rule) ? "count" : "outcome";
    if (rows.some((r) => !exactly(r, ["case", key]))) { refusals.push(`malformed_row:${g.metric}`); continue; }
    const got = rows.map((r) => r.case);
    if (new Set(got).size !== got.length) refusals.push(`duplicate_case:${g.metric}`);
    if (got.some((x) => !want.has(x))) refusals.push(`case_not_eligible:${g.metric}`);
    if (new Set(got).size < want.size || [...want.keys()].some((x) => !got.includes(x))) refusals.push(`registered_case_unreported:${g.metric}`);
    joined.set(g.metric, rows.map((r) => ({ case: r.case, family: want.get(r.case), [key]: r[key] })));
  }
  return { refusals, joined };
}

const refusal = (reason, now) => seal({ schema: "dsi.qualification-assessment/2", status: "refused", reason, refusals: [reason], gates: [], missing_prerequisites: [], assessed_at: typeof now === "string" ? now : null, subject: null, level: null, scope: null, dictionary: null, evidence_digest: null });

/**
 * input: { dictionary, registry, developmentDigest, subject, level, scope,
 *          evidence, attestations, builders, now }. `developmentDigest` is the
 * digest of the public suite the private cases were compared with. A decision
 * also needs verifyDecision(decision) and identityOf(name).
 */
export function assess(all) {
  if (!isObject(all)) return refusal("input_malformed", null);
  const { decision = null, verifyDecision = null, identityOf = null, ...input } = all; let x;
  // Work on a plain copy, so that what is digested is what is judged.
  try { x = JSON.parse(canonicalJson(input)); } catch { return refusal("input_malformed", input?.now); }
  try { return judge(x, decision, verifyDecision, identityOf); } catch { return refusal("input_malformed", x.now); }
}

function judge({ dictionary, registry, developmentDigest, subject, level, scope, evidence, attestations, builders, now }, decision, verifyDecision, identityOf) {
  const refusals = dictionaryProblems(dictionary).map((p) => `dictionary:${p}`);
  const L = refusals.length ? null : dictionary.levels.find((l) => l.level === level);
  if (!refusals.length) { if (!L) refusals.push("level_unknown"); else if (!L.gate_set) refusals.push("level_has_no_gates"); }
  if (typeof scope !== "string" || !scope.trim()) refusals.push("scope_missing");
  if (!isObject(attestations)) refusals.push("attestations_missing");
  let gates = [];
  if (!refusals.length) {
    refusals.push(...evidenceRefusals(evidence, { dictionary, registry, developmentDigest, now, builders }));
    if (evidence?.subject !== subject || evidence?.level !== level) refusals.push("evidence_for_other_subject");
    if (!refusals.length) {
      const set = dictionary.gate_sets[L.gate_set], j = joinRows(set, evidence, registry);
      refusals.push(...j.refusals);
      if (!j.refusals.length) gates = set.map((g) => evaluateGate(g, j.joined.get(g.metric), { accepted_only: REQUIRED_GATES[g.metric].accepted_only }));
    }
  }
  const missing = refusals.length ? [] : [...dictionary.prerequisites, ...L.attestations].filter((a) => !isDigest(own(attestations, a)));
  let status = "refused", reason = refusals[0] ?? null;
  if (!refusals.length) {
    const worst = gates.find((g) => g.status === "rejected") ?? gates.find((g) => g.status === "fail") ?? gates.find((g) => g.status !== "pass");
    if (worst) { status = worst.status === "fail" ? "not_met" : "insufficient_evidence"; reason = `${worst.metric}:${worst.reason}`; }
    else if (missing.length) { status = "insufficient_evidence"; reason = `prerequisite_missing:${missing[0]}`; }
    else if (dictionary.status !== "accepted") { status = "met_on_provisional_criteria"; reason = "dictionary_provisional"; }
    else { status = "met_pending_decision"; reason = "independent_decision_required"; }
  }
  const text = (v) => (typeof v === "string" ? v : null);
  const body = seal({ schema: "dsi.qualification-assessment/2", subject: text(subject), level: text(level), scope: text(scope), status, reason, refusals, gates, missing_prerequisites: missing, assessed_at: text(now), dictionary: { version: text(own(dictionary, "version")), status: text(own(dictionary, "status")), digest: digest(dictionary) }, evidence_digest: text(own(evidence, "digest")) });
  if (status !== "met_pending_decision" || decision === null) return body;

  // The shared Decision contract covers the whole assessment, including its scope.
  const others = [evidence.operator, evidence.evaluator, subject, registry.implementation_role, registry.custodian_role, ...builders];
  const allowed = decisionAllows(decision, { kind: "human-approval", subjectKind: "evidence", subject: body, at: now });
  const why = !allowed.ok ? `decision_${allowed.reason}` : decision.decided_by.role !== "human-owner" ? "decision_not_by_owner" : !isIdentity(decision.decided_by.id) || others.includes(decision.decided_by.id) ? "decider_not_independent" : typeof verifyDecision !== "function" ? "decision_unverified" : deciderProblem(identityOf, decision.decided_by.id, [evidence.operator, evidence.evaluator, registry.implementation_role, registry.custodian_role, ...builders]);
  let verified = false;
  if (!why) { try { verified = verifyDecision(JSON.parse(canonicalJson(decision))) === true; } catch { verified = false; } }
  const { digest: _d, ...rest } = body;
  return seal({ ...rest, status: verified ? "qualified" : status, reason: verified ? "approved_for_scope" : why ?? "decision_unverified", decided_assessment: body.digest });
}
