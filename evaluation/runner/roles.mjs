// What each specialist role would have to show, and what exists today. A role
// without cases is listed as such, so that a gap cannot read as a pass.
import { readFileSync } from "node:fs";
import { compare } from "../../src/validation/kernel/canonical.mjs";
import { flawlessN } from "../../src/validation/kernel/stats.mjs";

const DEFS = JSON.parse(readFileSync(new URL("../../contracts/schemas/common.v1.schema.json", import.meta.url), "utf8")).$defs;
/** The model or tool roles of the shared contract. People are not qualified here. */
// Service roles belong to the control plane. They need no qualification, so they have no evidence gap.
const SERVICES = DEFS.service_role?.enum ?? [];
export const ROLES = Object.freeze(DEFS.role.enum.filter((r) => r !== "human-owner" && !SERVICES.includes(r)));
/** Task kinds that bear on a role. An empty list means this suite cannot test the role. */
export const ROLE_KINDS = Object.freeze({
  "lead-orchestrator": [], "principal-architect": [], "repository-analyst": ["comprehension"], "defi-researcher": ["protocol-research"], "protocol-specialist": ["protocol-research"], "contract-assurance-analyst": [],
  "quant-researcher": ["domain-calculation"], "financial-mathematician": ["domain-calculation"], "python-ml-engineer": [], "typescript-cloudflare-engineer": ["routine-bug", "multi-file-feature"], "blockchain-data-engineer": ["chain-reconstruction"],
  "test-simulation-engineer": [], "data-integrity-analyst": ["chain-reconstruction"], "security-reviewer": ["security"], "independent-code-reviewer": [], "documentation-evidence-editor": [],
});
/** target: the family pass rate a role should show at 95% confidence. */
export function rolePlan(slots, { target = 0.8 } = {}) {
  const need = flawlessN(target);
  return ROLES.map((role) => {
    const kinds = ROLE_KINDS[role] ?? [], mine = slots.filter((s) => kinds.includes(s.kind)), families = new Set(mine.map((s) => s.family)).size;
    return { role, kinds, cases: mine.length, families, families_needed: need, blind_families: new Set(mine.filter((s) => s.split === "heldout").map((s) => s.family)).size, evidence_gap: !kinds.length ? "no_cases_for_role" : families < need ? "too_few_families" : "no_blind_cases", status: "not_qualified" };
  }).sort((a, b) => compare(a.role, b.role));
}
