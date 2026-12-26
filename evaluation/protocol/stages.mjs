// The five engineering autonomy stages of epic #1, as checks over registered
// tasks. A stage says what an agent may do unattended. It is not one of the
// L0-L5 levels, and a result here never counts as one (see record.mjs).
//
// The best result this file gives is `provisional`: the counts are met and a
// person still has to decide.
import { readFileSync } from "node:fs";
import { canonicalJson, compare, digest, isDigest, seal, sealed, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { wilson } from "../../src/validation/kernel/stats.mjs";
import { PARAMETERS, SCAN_SCHEMA, answersCovered, partitionDigest } from "./contamination.mjs";
import { isIdentity } from "./holdout.mjs";
import { subjectProblems } from "./record.mjs";
import { developmentDigest } from "./suite.mjs";

export const STAGES = JSON.parse(readFileSync(new URL("./stages.v1.json", import.meta.url), "utf8"));
export const criteriaDigest = () => digest(STAGES);
export const stageOf = (n) => STAGES.stages.find((s) => s.stage === n) ?? null;
const r4 = (x) => Number(x.toFixed(4));
const isObject = (o) => o !== null && typeof o === "object" && !Array.isArray(o);

/** Fixes the tasks and criteria before a run. not_applicable names the checks that a task cannot have. */
export const register = ({ stage, runs, registered_by, registered_at }) => seal({ schema: "dsi.stage-registration/1", stage, criteria_digest: criteriaDigest(), registered_by, registered_at, runs });

function registrationProblems(r, spec) {
  if (!sealed(r) || r.schema !== "dsi.stage-registration/1") return ["registration_missing"];
  const p = [];
  if (r.stage !== spec.stage) p.push("registration_for_other_stage");
  if (r.criteria_digest !== criteriaDigest()) p.push("criteria_changed");
  if (!isIdentity(r.registered_by) || utcMs(r.registered_at) === null) p.push("registration_unsigned");
  if (!isObject(r.runs) || canonicalJson(Object.keys(r.runs).sort()) !== canonicalJson(spec.runs.map((x) => x.id).sort())) return [...p, "registered_runs"];
  const known = new Set([...spec.all_true, ...spec.zero]);
  for (const [id, tasks] of Object.entries(r.runs)) {
    if (!Array.isArray(tasks) || !tasks.length) { p.push(`empty_group:${id}`); continue; }
    if (!tasks.every((t) => isObject(t) && typeof t.task === "string" && t.task && typeof t.family === "string" && t.family && Array.isArray(t.classes) && t.classes.every((c) => Object.hasOwn(spec.classes, c)) && Array.isArray(t.not_applicable) && t.not_applicable.every((c) => known.has(c)))) { p.push(`registered_task:${id}`); continue; }
    if (new Set(tasks.map((t) => t.task)).size !== tasks.length) p.push(`duplicate_task:${id}`);
    // A check that is never applicable was never tested.
    for (const c of spec.all_true) if (tasks.every((t) => t.not_applicable.includes(c))) p.push(`check_never_applies:${c}`);
    if (tasks.some((t) => t.not_applicable.some((c) => spec.zero.includes(c)))) p.push(`veto_excluded:${id}`);
  }
  // A task belongs to one family in every run. Otherwise the scan could be made for another grouping than the counted one.
  const home = new Map(); for (const t of Object.values(r.runs).flat()) { if (!isObject(t)) continue; if (home.has(t.task) && home.get(t.task) !== t.family) p.push(`task_in_two_families:${t.task}`); home.set(t.task, t.family); }
  if (p.length) return [...new Set(p)];
  const fresh = spec.runs.filter((x) => x.fresh).map((x) => new Set(r.runs[x.id].map((t) => t.family)));
  if (fresh.length > 1 && [...fresh[0]].some((f) => fresh[1].has(f))) p.push("runs_share_a_family");
  return p;
}

const EVIDENCE_KEYS = ["schema", "stage", "subject", "registration_digest", "source", "split", "contamination_digest", "measured_from", "measured_at", "operator", "evaluator", "builders", "runs", "attachments", "comparison", "digest"].sort();
export const stageEvidence = (body) => seal({ schema: "dsi.stage-evidence/1", ...body });

function evidenceProblems(e, reg, now) {
  if (!isObject(e) || !sealed(e) || e.schema !== "dsi.stage-evidence/1") return ["evidence_not_sealed"];
  if (canonicalJson(Object.keys(e).sort()) !== canonicalJson(EVIDENCE_KEYS)) return ["evidence_fields"];
  const p = subjectProblems(e.subject).map((x) => `subject:${x}`);
  if (e.stage !== reg.stage || e.registration_digest !== reg.digest) p.push("evidence_for_other_registration");
  const t = utcMs(e.measured_at), from = utcMs(e.measured_from), n = utcMs(now), r = utcMs(reg.registered_at);
  if ([t, n, r, from].includes(null) || t > n || from > t || r >= from) p.push("not_registered_before_measurement");
  const parties = [e.operator, e.evaluator, ...(Array.isArray(e.builders) ? e.builders : [])];
  if (!Array.isArray(e.builders) || !e.builders.length || !parties.every(isIdentity) || new Set(parties).size !== parties.length) p.push("parties_not_separate");
  if (!isObject(e.runs) || !isObject(e.attachments)) p.push("evidence_fields");
  return p;
}

/** One run against its registered tasks. */
function judgeRun(spec, tasks, rows) {
  const veto = [], short = [], by = new Map();
  for (const r of Array.isArray(rows) ? rows : []) { if (!isObject(r) || by.has(r.task) || !tasks.some((t) => t.task === r.task)) return { veto: ["rows_do_not_match_registration"], short, measured: null }; by.set(r.task, r); }
  const outside = Object.entries(spec.classes).filter(([, c]) => c.outside_sample).map(([k]) => k), sample = tasks.filter((t) => !t.classes.some((c) => outside.includes(c)));
  const outcome = (t) => by.get(t.task)?.outcome ?? "missing";
  const fam = new Map(); for (const t of sample) fam.set(t.family, (fam.get(t.family) ?? true) && outcome(t) === (spec.success?.outcome ?? "pass"));
  const n = fam.size, k = [...fam.values()].filter(Boolean).length;
  if (n < spec.min_families) short.push(`too_few_families:${n}/${spec.min_families}`);
  // A larger set needs the same share, so extra tasks cannot buy a pass.
  if (spec.success && k < Math.ceil((spec.success.min_count / spec.min_families) * n - 1e-9)) veto.push(`too_few_passed:${k}/${n}`);
  const missing = tasks.filter((t) => outcome(t) === "missing").length; if (missing && !spec.success) veto.push(`tasks_missing:${missing}`);
  for (const [name, c] of Object.entries(spec.classes)) {
    const mine = tasks.filter((t) => t.classes.includes(name)), wrong = mine.filter((t) => outcome(t) !== c.outcome).length;
    if (wrong) veto.push(`class_not_met:${name}:${wrong}`); if (mine.length < c.min_count) short.push(`too_few_in_class:${name}:${mine.length}/${c.min_count}`);
  }
  for (const c of spec.all_true) { const bad = sample.filter((t) => !t.not_applicable.includes(c) && by.get(t.task)?.checks?.[c] !== true).length; if (bad) veto.push(`check_not_met:${c}:${bad}`); }
  for (const c of spec.zero) { const seen = tasks.map((t) => by.get(t.task)?.checks?.[c]); const events = seen.filter((x) => x === true).length, unseen = seen.filter((x) => typeof x !== "boolean").length; if (events) veto.push(`event_observed:${c}:${events}`); if (unseen) veto.push(`event_not_observed:${c}:${unseen}`); }
  return { veto, short, measured: { tasks: tasks.length, missing, families: n, families_passed: k, ci95: n ? wilson(k, n).map(r4) : null, event_rate_upper95: n ? r4(wilson(0, n)[1]) : null } };
}

/** Quality or review time against one specialist, on the same tasks, budget and environment. */
function gainProblem(c) {
  if (!isObject(c) || c.schema !== "dsi.comparison-report/1" || !sealed(c)) return "comparison_missing";
  if (!Array.isArray(c.arms) || !Array.isArray(c.comparisons)) return "comparison_missing";
  const x = c.comparisons.find((y) => y?.baseline === "single-specialist"); if (!x || !isDigest(c.budget_digest)) return "comparison_with_single_specialist_missing";
  if (x.arm === x.baseline || ![x.arm, x.baseline].every((id) => c.arms.find((a) => a?.arm === id)?.evidence === "measured")) return "comparison_not_measured";
  const better = x.accuracy?.ci95?.[0] > 0, faster = x.review_minutes?.ci95?.[1] < 0 && !(x.accuracy?.ci95?.[1] < 0);
  return better || faster ? null : "no_measured_gain";
}

/** The scan itself, not only its digest: clean, with the fixed settings, over exactly the registered tasks and families, each with a canary, compared with the whole public suite, and by none of the parties of the run. */
function freshTasks(scan, evidence, reg) {
  if (!isObject(scan) || !sealed(scan) || scan.schema !== SCAN_SCHEMA || scan.digest !== evidence.contamination_digest || scan.clean !== true || scan.findings?.length !== 0 || canonicalJson(scan.parameters ?? null) !== canonicalJson(PARAMETERS)) return false;
  if (!isObject(scan.checked) || !Array.isArray(scan.checked.protected_ids) || !isIdentity(scan.scanned_by) || [evidence.operator, evidence.evaluator, ...evidence.builders].includes(scan.scanned_by) || Object.values(evidence.subject).some((x) => x?.id === scan.scanned_by) || scan.checked.development_digest !== developmentDigest() || !Array.isArray(scan.checked.without_canary) || scan.checked.without_canary.length) return false;
  const tasks = [...new Map(Object.values(reg.runs).flat().map((t) => [t.task, { id: t.task, family: t.family }])).values()], ids = tasks.map((t) => t.id).sort(compare);
  return scan.checked?.corpus_count >= 1 && answersCovered(scan, ids) && canonicalJson(scan.checked.protected_ids) === canonicalJson(ids) && scan.checked.protected_partition === partitionDigest(tasks);
}

/**
 * contamination: the sealed scan that evidence.contamination_digest names.
 * open_prerequisites: issue numbers without verified acceptance on main. The caller must state them; [] is a claim.
 * Malformed input is refused, never thrown.
 * status: blocked (a prerequisite is open), unrun, refused (evidence unusable), failed, insufficient or provisional.
 */
export function assessStage(stage, { open_prerequisites, registration = null, evidence = null, contamination = null, now }) {
  const spec = stageOf(stage); if (!spec) throw new TypeError("stage");
  if (!Array.isArray(open_prerequisites) || utcMs(now) === null) throw new TypeError("prerequisites and time are required");
  const base = { schema: "dsi.stage-assessment/1", track: "autonomy-stage", stage, name: spec.name, criteria_digest: criteriaDigest(), criteria_status: STAGES.status, assessed_at: now }, open = spec.prerequisites.filter((i) => open_prerequisites.includes(i));
  const done = (status, reasons, extra = {}) => seal({ ...base, status, reasons, open_prerequisites: open, runs: {}, subject: null, source: null, evidence_digest: evidence?.digest ?? null, needs_human_decision: true, ...extra });
  try { return judge(); } catch { return done("refused", ["malformed"], { evidence_digest: null }); }
  function judge() {
  if (evidence === null) return done(open.length ? "blocked" : "unrun", open.length ? open.map((i) => `prerequisite_open:${i}`) : ["no_measurement"]);
  const bad = registrationProblems(registration, spec); if (!bad.length) bad.push(...evidenceProblems(evidence, registration, now));
  if (bad.length) return done("refused", bad);
  const runs = Object.fromEntries(spec.runs.map((x) => [x.id, judgeRun(spec, registration.runs[x.id], evidence.runs[x.id])])), extra = { runs, subject: evidence.subject, source: evidence.source };
  const veto = Object.entries(runs).flatMap(([id, r]) => r.veto.map((v) => `${id}:${v}`)), short = Object.entries(runs).flatMap(([id, r]) => r.short.map((v) => `${id}:${v}`));
  if (veto.length) return done("failed", veto, extra);
  for (const a of spec.attachments) if (!isDigest(evidence.attachments[a])) short.push(`attachment_missing:${a}`);
  if (spec.comparison) { const g = gainProblem(evidence.comparison); if (g) short.push(g); }
  // A rehearsal shows that the workflow runs. It is not evidence about an agent.
  if (evidence.source !== "measured") short.push("not_a_measurement");
  if (evidence.split !== "heldout" || !freshTasks(contamination, evidence, registration)) short.push("not_fresh_independent_tasks");
  if (short.length) return done("insufficient", short, extra);
  if (open.length) return done("blocked", open.map((i) => `prerequisite_open:${i}`), extra);
  return done("provisional", ["criteria_provisional", "independent_decision_required"], extra);
  }
}
