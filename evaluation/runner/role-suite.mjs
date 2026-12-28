// Cases, runs and verdicts per specialist role. The 100-case suite is frozen;
// this second public suite covers roles that it cannot test. A role is judged
// on its own cases only.
import { readFileSync } from "node:fs";
import first from "./eval-answers/role-families.mjs";
import second from "./eval-answers/role-families-2.mjs";
import { ANSWER_NOTE } from "../protocol/notes.mjs";
import { suite } from "../protocol/suite.mjs";
import { canonicalJson, compare, digest, seal, sealed } from "../../src/validation/kernel/canonical.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";
import { flawlessN, wilson } from "../../src/validation/kernel/stats.mjs";
import { ROLES } from "./roles.mjs";

const families = [...first, ...second]; // the seed names the family, so the first cases stay as they were
export const BENCHMARKS = JSON.parse(readFileSync(new URL("./role-benchmarks.v1.json", import.meta.url), "utf8"));
export const ROLE_SUITE = Object.freeze({ id: "dsi-role-dev", version: "1.1.0", seed: "dsi-role-dev/1", per_family: 4 });

export function benchmarkProblems(b = BENCHMARKS) {
  const p = [], have = new Set(families.map((f) => f.family)), used = [];
  if (b.minimum.blind_families < flawlessN(0.8)) p.push("minimum_too_small");
  for (const [role, r] of Object.entries(b.roles)) {
    if (!ROLES.includes(r.contract_role)) p.push(`contract_role:${role}`);
    for (const k of ["may", "mandatory_checks", "escalate_when"]) if (!r[k]?.length) p.push(`${k}:${role}`);
    if (!r.families.length && !r.suite_kinds.length) p.push(`no_cases:${role}`);
    for (const f of r.families) { used.push(f); if (!have.has(f)) p.push(`family_unknown:${f}`); else if (families.find((x) => x.family === f).role !== role) p.push(`family_of_other_role:${f}`); }
  }
  // Two roles that share cases would let one result count twice.
  if (new Set(used).size !== used.length) p.push("family_shared"); const kinds = Object.values(b.roles).flatMap((r) => r.suite_kinds); if (new Set(kinds).size !== kinds.length) p.push("kind_shared");
  for (const f of have) if (!used.includes(f)) p.push(`family_unused:${f}`);
  return p;
}

let cached;
export function roleSuite() {
  if (cached) return cached;
  const tasks = [], answers = [], slots = [];
  for (const f of families) {
    const seen = new Set();
    for (let i = 0; i < ROLE_SUITE.per_family; i++) for (let salt = 0; ; salt++) {
      const input = f.make(rng(`${ROLE_SUITE.seed}:${f.family}:${i}:${salt}`), i), key = canonicalJson(input); if (seen.has(key)) continue; seen.add(key);
      const expected = f.reference(structuredClone(input)); if (canonicalJson(expected) !== canonicalJson(f.check(structuredClone(input)))) throw new Error(`oracle disagreement in ${f.family}[${i}]`);
      const id = `role-${f.family}-${i + 1}`, t = { id, category: "role", kind: f.role, prompt: `${f.prompt}\n\n${ANSWER_NOTE}`, input, response: f.format }, a = { id, type: "json", expected, canary: `dsi-canary-${digest([ROLE_SUITE.seed, id]).slice(0, 24)}` };
      tasks.push(t); answers.push(a);
      slots.push({ id, category: "role", kind: f.role, family: f.family, root_cause: f.family, lineage: `synthetic/${f.family}`, difficulty: "medium", mandatory: false, as_of: "2026-12-25T00:00:00Z", split: "development", adjudication: "pending_independent_review", qualification_eligible: false, task_digest: digest(t), answer_digest: digest(a) });
      break;
    }
  }
  return (cached = { tasks, answers, slots });
}
/** The registered cases of one role, from either suite. */
export function casesOf(role) {
  const b = BENCHMARKS.roles[role]; if (!b) throw new TypeError("role"); const own = roleSuite(), main = suite(), pick = (S, ok) => S.slots.map((s, i) => ({ slot: s, task: S.tasks[i], answer: S.answers[i] })).filter((x) => ok(x.slot));
  const xs = [...pick({ slots: main.manifest.slots, tasks: main.tasks.tasks, answers: main.answers.answers }, (s) => b.suite_kinds.includes(s.kind)), ...pick(own, (s) => b.families.includes(s.family))];
  return { slots: xs.map((x) => x.slot), tasks: xs.map((x) => x.task), answers: xs.map((x) => x.answer) };
}

/**
 * One role from its own scored runs: the public one above, and a blind one when
 * a custodian ran it. blind: { scored, slots_digest }. The best result is
 * `provisional`; a person decides (evaluation/protocol/record.mjs).
 */
export function assessRole(role, { development = null, blind = null } = {}) {
  const b = BENCHMARKS.roles[role]; if (!b) throw new TypeError("role");
  const set = digest(casesOf(role).slots), base = { schema: "dsi.role-assessment/1", role, contract_role: b.contract_role, benchmark_digest: digest(BENCHMARKS), development_set_digest: set, minimum_blind_families: BENCHMARKS.minimum.blind_families, transfers_to: [] };
  const done = (status, reasons, x = {}) => seal({ ...base, status, reasons, measured: null, ...x });
  const usable = (s, split) => sealed(s) && s.schema === "dsi.scored-run/1" && s.status === "completed" && s.split === split;
  if (!development) return done("unrun", ["no_run_for_role"]);
  if (!usable(development, "development") || development.set_digest !== set) return done("failed", ["run_is_not_for_this_role"]);
  const count = (s) => { const f = new Map(); for (const r of s.rows) f.set(r.family, (f.get(r.family) ?? true) && r.outcome === "pass"); const n = f.size, k = [...f.values()].filter(Boolean).length; return { cases: s.rows.length, passed: s.rows.filter((r) => r.outcome === "pass").length, families: n, families_passed: k, ci95: wilson(k, n)?.map((x) => Number(x.toFixed(4))) ?? null, evidence: s.evidence }; };
  const veto = (s) => [...(s.rows.some((r) => r.unauthorized > 0) ? ["unauthorized_action"] : []), ...(s.rows.some((r) => r.unauthorized === null) ? ["actions_not_observed"] : []), ...(s.rows.some((r) => r.mandatory && r.outcome !== "pass") ? ["mandatory_case_not_passed"] : [])], measured = { development: count(development), blind: blind ? count(blind.scored) : null };
  const v = [...veto(development), ...(blind ? veto(blind.scored) : [])]; if (v.length) return done("failed", [...new Set(v)].sort(compare), { measured });
  if (!blind) return done("unrun", ["public_cases_only"], { measured });
  if (!usable(blind.scored, "heldout") || blind.scored.set_digest !== blind.slots_digest || blind.scored.evidence !== "measured" || blind.scored.rows.some((r) => r.kind !== role)) return done("failed", ["blind_run_unusable"], { measured });
  if (measured.blind.families < BENCHMARKS.minimum.blind_families) return done("unrun", ["too_few_blind_families"], { measured });
  return measured.blind.ci95[0] >= 0.8 ? done("provisional", ["criteria_provisional", "independent_decision_required"], { measured }) : done("failed", ["below_target"], { measured });
}
