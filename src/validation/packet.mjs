// Conclusions and the governance packet. A packet informs an independent
// validator (website issue 527). It carries no promotion, approval or lifecycle
// action, and nothing in this package can write to a model registry.
import { digest, seal, sealed } from "./kernel/canonical.mjs";
import { q } from "./kernel/rational.mjs";
import { observationDigest } from "./point-in-time.mjs";

/** The only things a replay can support, each with the check that decides it. */
const CLAIMS = Object.freeze({
  reproduced: (r) => r.replay.status === "reproduced",
  value_equals: (r, c) => { const v = r.replay.results?.[c.entity]?.[c.metric]; return v !== undefined && v !== null && c.value !== undefined && (v === c.value || (() => { try { return q(v).eq(c.value); } catch { return false; } })()); },
  withheld: (r, c) => r.replay.results?.[c.entity]?.state === "withheld",
  mutants_detected: (r) => r.mutation?.ok === true,
  stable_within_limits: (r) => r.stability?.status === "within_limits",
});

/** Every used input must exist in the supplied observations, with the same digest, value and cutoffs. */
export function provenanceProblems(report, observations, manifest) {
  const by = new Map(observations.map((o) => [o.id, o])), p = [];
  if (!report.provenance || !Object.keys(report.provenance).length) return ["provenance_missing"];
  for (const [entity, fields] of Object.entries(report.provenance)) for (const [field, ref] of Object.entries(fields)) {
    const o = by.get(ref.observation);
    if (!o) p.push(`unknown_observation:${entity}.${field}`);
    else if (observationDigest(o) !== ref.digest) p.push(`observation_changed:${entity}.${field}`);
    else if (o.entity !== entity || o.field !== field) p.push(`observation_for_other_subject:${entity}.${field}`);
    else if (o.known_at > manifest.known_by || o.as_of > manifest.as_of) p.push(`future_information:${entity}.${field}`);
  }
  return p;
}

export function governancePacket({ manifest, replay, observations, mutation = null, sensitivity = null, stability = null, walkForward = null, conclusions = [], author_role }) {
  const findings = [];
  if (!sealed(manifest)) findings.push("manifest_digest_mismatch");
  if (!sealed(replay) || replay.schema !== "dsi.replay-report/1") findings.push("replay_digest_mismatch");
  else {
    if (replay.manifest_digest !== manifest.digest) findings.push("replay_for_other_manifest");
    findings.push(...replay.blocked.map((b) => `replay:${b}`));
    if (replay.status === "reproduced") findings.push(...provenanceProblems(replay, observations, manifest));
  }
  for (const [name, v] of Object.entries({ mutation, sensitivity, stability, walkForward })) if (v === null) findings.push(`not_run:${name}`);
  if (mutation && !mutation.ok) findings.push(...(mutation.mutants ? mutation.unexplained.map((m) => `undetected_mutant:${m}`) : ["no_mutants"]), ...mutation.stale_exemptions.map((m) => `stale_exemption:${m}`));
  if (stability && (!sealed(stability) || stability.status !== "within_limits")) findings.push(`stability:${stability.status}`);
  if (sensitivity?.monotonicity_violations.length) findings.push(`monotonicity_violations:${sensitivity.monotonicity_violations.length}`);
  if (walkForward && (!sealed(walkForward) || walkForward.status !== "completed")) findings.push(`walk_forward:${walkForward.status}`);
  if (walkForward?.overall && walkForward.overall.status !== "measured") findings.push(`walk_forward:${walkForward.overall.status}`);
  const evidence = { replay, mutation, stability }, checked = conclusions.map((c) => ({ ...c, supported: Object.hasOwn(CLAIMS, c.claim) && CLAIMS[c.claim](evidence, c) === true }));
  findings.push(...checked.filter((c) => !c.supported).map((c) => `unsupported_conclusion:${c.claim}`));
  if (!author_role) findings.push("author_role_missing");
  return seal({
    schema: "dsi.governance-packet/1", model: manifest?.model?.id ?? null, manifest_digest: manifest?.digest ?? null, replay_digest: replay?.digest ?? null,
    evidence_digests: { mutation: mutation && digest(mutation), sensitivity: sensitivity && digest(sensitivity), stability: stability?.digest ?? null, walk_forward: walkForward?.digest ?? null },
    recommendation: findings.length ? "blocked" : "ready_for_independent_validator", findings, conclusions: checked, author_role: author_role ?? null,
    validator: null, authority: "none", lifecycle_action: null,
    statement: "Technical evidence for an independent validator. Not a validation, approval, promotion or statement about real-world outcomes.",
  });
}
