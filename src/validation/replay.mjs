// Frozen replay of one model version. The manifest pins everything a result
// depends on; replay() refuses when any pinned artifact is absent or different,
// and otherwise yields a sealed report whose digest is a function of the
// manifest and artifacts alone. It has no clock, network or registry access.
import { compare as order, digest, isDigest, seal, sealed, sha256Hex, utcMs } from "./kernel/canonical.mjs";
import { fieldRuleProblems, reconstruct } from "./point-in-time.mjs";
import { modelFields, modelProblems } from "./table-model.mjs";
import { compareAll, metricRuleProblems } from "./compare.mjs";

const MANIFEST_KEYS = ["schema", "model", "artifacts", "cohort_rule", "as_of", "known_by", "fields", "metrics", "rounding", "overrides", "assumptions", "digest"];

export const buildManifest = (body) => seal({ schema: "dsi.replay-manifest/1", ...body });

export function manifestProblems(m) {
  if (!m || typeof m !== "object") return ["manifest_missing"];
  const p = MANIFEST_KEYS.filter((k) => !(k in m)).map((k) => `manifest_field_missing:${k}`);
  for (const k of Object.keys(m)) if (!MANIFEST_KEYS.includes(k)) p.push(`manifest_field_unknown:${k}`);
  if (p.length) return p;
  if (m.schema !== "dsi.replay-manifest/1") p.push("manifest_schema");
  if (!sealed(m)) p.push("manifest_digest_mismatch");
  if (!m.model?.id || !isDigest(m.model.code_digest) || !isDigest(m.model.params_digest)) p.push("model_not_pinned");
  if (utcMs(m.model?.effective_from) === null || (m.model.effective_to !== null && utcMs(m.model.effective_to) === null)) p.push("model_interval_invalid");
  for (const k of ["observations", "cohort"]) if (!isDigest(m.artifacts?.[k])) p.push(`artifact_not_pinned:${k}`);
  const a = utcMs(m.as_of), k = utcMs(m.known_by);
  if (a === null || k === null) p.push("cutoff_invalid");
  else {
    if (k < a) p.push("known_by_before_as_of");
    // A version cannot have produced a result outside its own interval.
    if (utcMs(m.model?.effective_from) > a || (m.model?.effective_to && utcMs(m.model.effective_to) <= a)) p.push("model_version_not_in_force");
  }
  if (!Object.keys(m.fields ?? {}).length || Object.values(m.fields).some((f) => !f?.unit)) p.push("units_undeclared"); else p.push(...fieldRuleProblems(m.fields));
  p.push(...metricRuleProblems(m.metrics));
  if (!m.rounding) p.push("rounding_undeclared");
  if (!Array.isArray(m.overrides) || m.overrides.some((o) => !o?.entity || !o.metric || !o.reason || !o.authority || !("value" in o))) p.push("override_unexplained"); else p.push(...m.overrides.filter((o) => !Object.hasOwn(m.metrics ?? {}, o.metric)).map((o) => `override_for_unknown_metric:${o.metric}`));
  if (!Array.isArray(m.assumptions) || !m.assumptions.length) p.push("assumptions_undeclared");
  return p;
}

const RATED = ["rated", "scored"], UNRATED = ["withheld", "unscored"];
/** A score and grade exist exactly when the state says so. */
const resultValid = (r) => (r?.score === null) === (r?.grade === null) && (r.score === null ? UNRATED : RATED).includes(r.state);

/**
 * artifacts: { code, model, observations, cohort }. `code` is the source text
 * that `run` was loaded from; its bytes must match the pin, but a function
 * cannot prove where it came from, so loading it from that text is the caller's
 * duty. run(model, entity) is the system under test and reference(model, entity)
 * the independent calculation.
 */
export function replay(manifest, artifacts, { run, reference }) {
  const blocked = manifestProblems(manifest), done = (extra) => seal({ schema: "dsi.replay-report/1", manifest_digest: manifest?.digest ?? null, model: manifest?.model?.id ?? null, status: extra.blocked?.length ? "blocked" : "reproduced", blocked: [], ...extra });
  if (blocked.length) return done({ blocked });
  for (const [k, want] of [["observations", manifest.artifacts.observations], ["cohort", manifest.artifacts.cohort], ["model", manifest.model.params_digest]]) {
    if (artifacts?.[k] === undefined) blocked.push(`artifact_missing:${k}`);
    else if (digest(artifacts[k]) !== want) blocked.push(`artifact_changed:${k}`);
  }
  if (typeof artifacts?.code !== "string") blocked.push("artifact_missing:code"); else if (sha256Hex(artifacts.code) !== manifest.model.code_digest) blocked.push("artifact_changed:code");
  if (artifacts?.model) {
    if (artifacts.model.id !== manifest.model.id) blocked.push("artifact_for_other_model");
    if (artifacts.model.rounding !== manifest.rounding) blocked.push("rounding_differs_from_model");
    if (artifacts.model.pillars) {
      const bad = modelProblems(artifacts.model); blocked.push(...bad.map((x) => `model_invalid:${x}`));
      if (!bad.length) blocked.push(...[...new Set(modelFields(artifacts.model))].filter((f) => !Object.hasOwn(manifest.fields, f)).map((f) => `model_field_undeclared:${f}`));
    }
  }
  if (typeof run !== "function" || typeof reference !== "function") blocked.push("reference_missing");
  else if (run === reference) blocked.push("reference_not_independent");
  if (blocked.length) return done({ blocked });

  const snap = reconstruct({ ...artifacts, fields: manifest.fields, as_of: manifest.as_of, known_by: manifest.known_by });
  if (!snap.ok) return done({ blocked: snap.problems.map((x) => `observation:${x}`) });
  const names = Object.keys(snap.entities);
  if (!names.length) return done({ blocked: ["empty_cohort"] });
  const results = {}, references = {}, wrongModel = [];
  for (const e of names) {
    const frozen = () => structuredClone({ inputs: snap.entities[e].inputs, gaps: snap.entities[e].gaps });
    results[e] = run(structuredClone(artifacts.model), frozen()); references[e] = reference(structuredClone(artifacts.model), frozen());
    if (results[e]?.model !== manifest.model.id) wrongModel.push(`result_from_other_model:${e}`);
    if (references[e]?.model !== manifest.model.id) wrongModel.push(`reference_from_other_model:${e}`);
    if (!resultValid(results[e])) wrongModel.push(`result_invalid:${e}`);
  }
  const { compared, mismatches } = compareAll(manifest.metrics, results, references);
  // A value that both sides give but no rule covers must be equal. A difference nobody declared would stay invisible.
  const loose = names.flatMap((e) => Object.keys(results[e] ?? {}).filter((k) => !Object.hasOwn(manifest.metrics, k) && Object.hasOwn(references[e] ?? {}, k) && digestOrNull(results[e][k]) !== digestOrNull(references[e][k])).map((k) => `undeclared_difference:${e}:${k}`));
  const unreferenced = [...new Set(names.flatMap((e) => [[results, references], [references, results]].flatMap(([a, b]) => Object.keys(a[e] ?? {}).filter((k) => !Object.hasOwn(manifest.metrics, k) && !Object.hasOwn(b[e] ?? {}, k)))))].sort(order);
  // Overrides are shown beside the calculated value. They never replace it, and never hide a mismatch.
  const overrides = manifest.overrides.map((o) => ({ ...o, calculated: results[o.entity]?.[o.metric] ?? null }));
  blocked.push(...wrongModel, ...loose, ...mismatches.map((m) => `mismatch:${m.entity}:${m.metric}:${m.why}`), ...overrides.filter((o) => !Object.hasOwn(results, o.entity)).map((o) => `override_for_unknown_entity:${o.entity}`));
  return done({
    blocked: blocked.sort(order), counts: { entities: names.length, compared, mismatches: mismatches.length, withheld: names.filter((e) => (results[e]?.score ?? null) === null).length, with_unchecked: names.filter((e) => results[e]?.unchecked?.length).length, with_gaps: names.filter((e) => Object.keys(snap.entities[e].gaps).length).length },
    results, provenance: Object.fromEntries(names.map((e) => [e, snap.entities[e].provenance])), gaps: Object.fromEntries(names.filter((e) => Object.keys(snap.entities[e].gaps).length).map((e) => [e, snap.entities[e].gaps])),
    hindsight: hindsight(manifest, artifacts, snap), unreferenced,
    not_eligible: artifacts.cohort.members.map((m) => m.entity).filter((e) => !names.includes(e)).sort(order), mismatches, overrides, assumptions: manifest.assumptions,
  });
}

/** What the result for as_of owes to information that arrived later: members, inputs and gaps that differ from a rebuild with only what was known on the day. */
function hindsight(manifest, artifacts, snap) {
  if (utcMs(manifest.known_by) <= utcMs(manifest.as_of)) return [];
  const then = reconstruct({ ...artifacts, fields: manifest.fields, as_of: manifest.as_of, known_by: manifest.as_of }); if (!then.ok) return ["not_rebuilt"];
  const out = [];
  for (const e of [...new Set([...Object.keys(snap.entities), ...Object.keys(then.entities)])].sort(order)) {
    const a = snap.entities[e], b = then.entities[e]; if (!a || !b) { out.push(`member:${e}`); continue; }
    for (const f of Object.keys(manifest.fields).sort(order)) if (["inputs", "gaps", "provenance"].some((k) => digestOrNull(a[k]?.[f]) !== digestOrNull(b[k]?.[f]))) out.push(`${e}.${f}`);
  }
  return out;
}

/** What changed between two manifests, so an altered assumption is visible. */
export function manifestDiff(a, b, path = "") {
  if (digestOrNull(a) === digestOrNull(b)) return [];
  if (a && b && typeof a === "object" && typeof b === "object" && Array.isArray(a) === Array.isArray(b)) return [...new Set([...Object.keys(a), ...Object.keys(b)])].sort(order).filter((k) => path || k !== "digest").flatMap((k) => manifestDiff(a[k], b[k], path ? `${path}.${k}` : k));
  return [path];
}
const digestOrNull = (v) => (v === undefined ? null : digest(v));
