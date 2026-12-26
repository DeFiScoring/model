// Conclusions and the governance packet. A packet informs an independent
// validator (website issue 527). It carries no promotion, approval or lifecycle
// action, and nothing in this package can write to a model registry.
import { digest, seal, sealed, utcMs } from "./kernel/canonical.mjs";
import { q } from "./kernel/rational.mjs";
import { observationDigest } from "./point-in-time.mjs";

const own = (o, k) => (o && typeof k === "string" && Object.hasOwn(o, k) ? o[k] : undefined);
const result = (r, c) => own(own(r.replay.results, c.entity), c.metric);
/** The only things a replay can support, each with the check that decides it. */
const CLAIMS = Object.freeze({
  reproduced: (r) => r.replay.status === "reproduced",
  value_equals: (r, c) => { const v = result(r, c); return v !== undefined && v !== null && c.value !== undefined && (v === c.value || (() => { try { return q(v).eq(c.value); } catch { return false; } })()); },
  withheld: (r, c) => own(r.replay.results, c.entity)?.state === "withheld",
  mutants_detected: (r) => r.mutation?.ok === true,
  stable_within_limits: (r) => r.stability?.status === "within_limits",
});
const CLAIM_KEYS = { reproduced: [], value_equals: ["entity", "metric", "value"], withheld: ["entity"], mutants_detected: [], stable_within_limits: [] };

/** A supporting report counts only when it is whole, is about this model and did some work. */
const REPORTS = {
  mutation: ["dsi.mutation-report/1", (r) => r.subject, (r) => r.cases > 0 && r.mutants > 0],
  sensitivity: ["dsi.sensitivity-report/1", (r) => r.subject, (r) => r.cases > 0 && r.trials > 0],
  stability: ["dsi.version-stability/1", (r) => r.to, (r) => r.entities > 0],
  walkForward: ["dsi.walk-forward/1", (r) => r.subject, (r) => r.overall?.rows > 0 && r.predictors?.includes("candidate")],
};
function reportFinding(name, r, manifest) {
  const [schema, subject, worked] = REPORTS[name];
  if (r === null) return `not_run:${name}`;
  if (!sealed(r) || r.schema !== schema) return `report_invalid:${name}`;
  if (["blocked", "no_usable_fold"].includes(r.status)) return `${name}:${r.status}`;
  if (subject(r)?.model !== manifest?.model?.id || subject(r)?.params_digest !== manifest?.model?.params_digest) return `report_for_other_model:${name}`;
  return worked(r) ? null : `report_empty:${name}`;
}

/** Every used input must exist in the supplied observations, with the same digest, value and cutoffs. */
export function provenanceProblems(report, observations, manifest) {
  const by = new Map(observations.map((o) => [o.id, o])), p = [];
  if (!report.provenance || !Object.keys(report.provenance).length) return ["provenance_missing"];
  for (const [entity, fields] of Object.entries(report.provenance)) for (const [field, ref] of Object.entries(fields)) {
    const o = by.get(ref.observation);
    if (!o) p.push(`unknown_observation:${entity}.${field}`);
    else if (observationDigest(o) !== ref.digest) p.push(`observation_changed:${entity}.${field}`);
    else if (o.entity !== entity || o.field !== field) p.push(`observation_for_other_subject:${entity}.${field}`);
    else if (utcMs(o.known_at) > utcMs(manifest.known_by) || utcMs(o.as_of) > utcMs(manifest.as_of)) p.push(`future_information:${entity}.${field}`);
  }
  return p;
}

/** Entities that were observed but are neither rated nor explained by the cohort's dates. Leaving out failures flatters a model. */
const outsideCohort = (report, observations) => [...new Set(observations.map((o) => o.entity))].filter((e) => !Object.hasOwn(report.results ?? {}, e) && !(report.not_eligible ?? []).includes(e)).sort().map((e) => `observed_entity_not_in_cohort:${e}`);

/** The study's results as they are, good or bad. Whether a poor one blocks is the policy owner's decision. */
function outcomes(w) {
  const m = w.overall.metrics, c = m?.candidate;
  return { overall: w.overall, windows: w.windows, unusable_folds: w.folds.filter((f) => !f.usable).length, unlabelled_rows: w.folds.reduce((a, f) => a + f.unlabelled, 0), candidate_not_better_than: c ? Object.keys(m).filter((k) => k !== "candidate" && !q(c.brier).lt(m[k].brier)) : null };
}

/** Input that cannot be read gives a blocked packet, not an exception. */
export function governancePacket(input) {
  try { return packet(input); } catch { return seal({ schema: "dsi.governance-packet/1", model: null, manifest_digest: null, replay_digest: null, evidence_digests: {}, recommendation: "blocked", findings: ["input_malformed"], disclosures: null, conclusions: [], author_role: null, validator: null, authority: "none", lifecycle_action: null, statement: "Nothing was assessed." }); }
}
function packet({ manifest, replay, observations, mutation = null, sensitivity = null, stability = null, walkForward = null, conclusions = [], author_role }) {
  const findings = [];
  if (!sealed(manifest)) findings.push("manifest_digest_mismatch");
  if (!sealed(replay) || replay.schema !== "dsi.replay-report/1") findings.push("replay_digest_mismatch");
  else {
    if (digest(observations) !== manifest.artifacts?.observations) findings.push("other_observations");
    if (replay.manifest_digest !== manifest.digest) findings.push("replay_for_other_manifest");
    findings.push(...replay.blocked.map((b) => `replay:${b}`));
    if (replay.status === "reproduced") findings.push(...provenanceProblems(replay, observations, manifest), ...(Array.isArray(replay.hindsight) ? replay.hindsight.map((x) => `known_after_as_of:${x}`) : ["hindsight_not_checked"]), ...outsideCohort(replay, observations));
  }
  const reports = { mutation, sensitivity, stability, walkForward }, good = {};
  for (const [name, r] of Object.entries(reports)) { const f = reportFinding(name, r, manifest); if (f) findings.push(f); else good[name] = r; }
  if (good.mutation && !mutation.ok) findings.push(...mutation.unexplained.map((m) => `undetected_mutant:${m}`), ...mutation.stale_exemptions.map((m) => `stale_exemption:${m}`), "mutation:not_ok");
  if (good.stability && stability.status !== "within_limits") findings.push(`stability:${stability.status}`);
  if (good.sensitivity?.monotonicity_violations.length) findings.push(`monotonicity_violations:${sensitivity.monotonicity_violations.length}`);
  if (good.walkForward && (walkForward.status !== "completed" || walkForward.overall.status !== "measured")) findings.push(`walkForward:${walkForward.overall.status}`);
  // Both must describe one population. A study without the failed entities would otherwise look complete.
  if (good.walkForward && walkForward.cohort_digest !== manifest.artifacts?.cohort) findings.push("walkForward:other_cohort");
  // Gaps are allowed, but the validator sees them; a replay that rated nobody shows nothing.
  const n = replay?.counts, disclosures = n ? { as_of: manifest.as_of, known_by: manifest.known_by, tolerances: Object.entries(manifest.metrics).filter(([, r]) => r.kind === "ratio").map(([metric, r]) => ({ metric, unit: r.unit, abs: r.abs, rel: r.rel })), not_eligible: replay.not_eligible ?? [], unreferenced: replay.unreferenced ?? [], entities: n.entities, withheld: n.withheld, with_gaps: n.with_gaps, with_unchecked_adjustments: n.with_unchecked, overrides: replay.overrides.length, sampled_cases: good.mutation?.cases ?? null, walk_forward: good.walkForward ? outcomes(good.walkForward) : null } : null;
  if (n && n.withheld === n.entities) findings.push("no_entity_rated");
  // Only known fields are kept: free text beside a true claim would borrow its support.
  const evidence = { replay: replay ?? {}, mutation: good.mutation, stability: good.stability }, checked = conclusions.map((c) => {
    const keys = own(CLAIM_KEYS, c?.claim), exact = keys !== undefined && Object.keys(c).filter((k) => k !== "claim").sort().join() === [...keys].sort().join();
    return exact ? { ...c, supported: CLAIMS[c.claim](evidence, c) === true } : { claim: keys === undefined ? "unknown_claim" : c.claim, supported: false }; // the text of an unknown claim could hold anything
  });
  findings.push(...checked.filter((c) => !c.supported).map((c) => `unsupported_conclusion:${c.claim}`));
  if (!author_role) findings.push("author_role_missing");
  return seal({
    schema: "dsi.governance-packet/1", model: manifest?.model?.id ?? null, manifest_digest: manifest?.digest ?? null, replay_digest: replay?.digest ?? null,
    evidence_digests: { mutation: mutation?.digest ?? null, sensitivity: sensitivity?.digest ?? null, stability: stability?.digest ?? null, walk_forward: walkForward?.digest ?? null },
    recommendation: findings.length ? "blocked" : "ready_for_independent_validator", findings, disclosures, conclusions: checked, author_role: author_role ?? null,
    validator: null, authority: "none", lifecycle_action: null,
    statement: "Technical evidence for an independent validator. Not a validation, approval, promotion or statement about real-world outcomes.",
  });
}
