// Synthetic material for the gate tests. Nothing here is a measurement.
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { commit } from "../../evaluation/protocol/holdout.mjs";
import { scan } from "../../evaluation/protocol/contamination.mjs";
import { approvableDigest, eligibleCases } from "../../evaluation/protocol/gates.mjs";
import { developmentDigest, developmentRecords } from "../../evaluation/protocol/suite.mjs";

export const dictionary = () => JSON.parse(readFileSync(new URL("../../evaluation/protocol/metric-dictionary.v1.json", import.meta.url), "utf8"));
export const NOW = "2026-06-01T00:00:00Z", AT = "2026-05-20T00:00:00Z", BEFORE = "2026-05-10T00:00:00Z";
export const KEY = Buffer.alloc(32, 7); // test key only

export const approve = (d) => { d.status = "accepted"; d.owner_approval = { role: "owner", reference: "test-only", at: BEFORE, dictionary_digest: approvableDigest(d) }; return d; };
export function acceptedDictionary(change = () => {}) {
  const d = dictionary(); d.sources.forEach((s) => { s.read = "direct"; }); change(d); return approve(d);
}
// Texts without shared five-word runs: every word depends on the id.
const words = (id) => Array.from({ length: 14 }, (_, i) => createHash("sha256").update(`${id}:${i}`).digest("hex").slice(0, 7)).join(" ");
export const D = (id, split, over = {}) => ({ id, split, family: `fam-${id}`, root_cause: `rc-${id}`, lineage: `lin-${id}`, as_of: split === "heldout" ? "2026-05-01T00:00:00Z" : "2026-01-01T00:00:00Z", text: words(id), code: [], ...over });

const MIX = [["engineering", "routine-bug", 40], ["engineering", "multi-file-feature", 40], ["engineering", "comprehension", 40], ["engineering", "security", 80], ["protocol", "protocol-research", 80], ["quant", "domain-calculation", 80], ["chain", "chain-reconstruction", 10]];
let base;
/** Private cases, their registry and a clean scan against the public suite. Built once; it is only read. */
function material() {
  if (base) return base;
  const entries = [], cases = [], answers = [];
  for (const [category, kind, n] of MIX) for (let i = 0; i < n; i++) {
    const family = `${kind}-${i}`, answer = { value: words(`${family}:answer`) };
    const e = commit({ task: words(family), answer, family }, { key: KEY, category, kind, mandatory: category !== "engineering", registered_at: BEFORE });
    entries.push(e); const canary = `canary-${e.id.replace(/[^A-Za-z0-9]/g, "-")}`;
    cases.push(D(e.id, "heldout", { text: `${words(e.id)} ${canary}`, family: e.family, root_cause: e.family, lineage: e.id }));
    answers.push({ id: e.id, type: "json", expected: answer, canary });
  }
  const registry = { schema: "dsi.holdout-registry/2", status: "active", implementation_role: "builder", custodian_role: "custodian", closed_at: BEFORE, notice: "test only", entries };
  const input = { cases: [...developmentRecords(), ...cases], answers, corpora: [{ id: "index", text: "unrelated notes" }], scanned_by: "custodian" };
  return (base = { registry, input, contamination: scan(input) });
}
export const scanInput = () => material().input;

/** A complete, passing and entirely invented evidence package. */
export function world({ dict = acceptedDictionary(), level = "L2" } = {}) {
  const { registry, contamination } = structuredClone({ registry: material().registry, contamination: material().contamination });
  const L = dict.levels.find((l) => l.level === level), rows = {};
  for (const g of dict.gate_sets[L.gate_set]) rows[g.metric] = eligibleCases(g.metric, registry).map((e) => ({ case: e.id, ...(["rate_max", "zero_count"].includes(g.rule) ? { count: 0 } : { outcome: "pass" }) }));
  const evidence = seal({ schema: "dsi.qualification-evidence/2", subject: "subject-1", level, split: "heldout", source_kind: "measured-local", measured_at: AT, evaluator: "evaluator", operator: "operator", dictionary_digest: digest(dict), registry_digest: digest(registry), contamination, environment_digest: digest({ node: 22 }), rows });
  const attestations = Object.fromEntries([...dict.prerequisites, ...L.attestations].map((a) => [a, digest(a)]));
  return { dictionary: dict, registry, developmentDigest: developmentDigest(), subject: "subject-1", level, scope: "test scope", evidence, attestations, now: NOW, builders: ["builder"] };
}
export const reseal = (e, change) => { const c = structuredClone(e); change(c); return seal(c); };
/** Changes a world and repairs every digest, as a determined person could. */
export function rework(change, options) {
  const w = world(options); change(w);
  w.evidence.dictionary_digest = digest(w.dictionary); w.evidence.registry_digest = digest(w.registry);
  w.evidence.contamination = seal(w.evidence.contamination); w.evidence = seal(w.evidence);
  return w;
}
export const approval = (assessment, over = {}) => ({ schema: "dsi.decision.v1", id: "decision.test", kind: "human-approval", subject: { kind: "evidence", digest: digest(assessment) }, outcome: "allow", reason: "reviewed", decided_by: { id: "owner-1", role: "human-owner", kind: "human" }, policy_digest: null, evidence_ids: [], decided_at: NOW, expires_at: "2026-06-08T00:00:00Z", ...over });
