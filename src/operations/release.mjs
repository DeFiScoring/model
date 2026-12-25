// A release candidate bundle: everything a person needs to decide, bound to one exact revision.
// It is a proposal in a simulation. It authorizes nothing and it is not a qualification.
import { compare, digest } from "../lib/canonical.mjs";
import { problems } from "../contracts/index.mjs";
import { REQUIRED_ROLES } from "./reviews.mjs";

const DEPENDENCY = /(^|\/)(package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|requirements[^/]*\.txt|pyproject\.toml|poetry\.lock|foundry\.toml|go\.(mod|sum)|cargo\.(toml|lock))$/i;
const MIGRATION = /(^|\/)migrations?\/|\.sql$/i;
const SHARED = /^(contracts|policy|\.github)\//;
export const SIGNALS = Object.freeze(["error rate of the changed commands", "required checks on the base branch after the merge", "new ledger entries with an unknown outcome", "refused operations by reason"]);

/**
 * parts: { view, receipt, ci (gate result), verdict, dependency_notes, migration_plan, compatibility, limitations, rollback, candidate, supersedes }
 * The result depends only on `parts`, so another person can rebuild it and compare the digest.
 */
export function buildRelease({ view: v, receipt, ci, verdict, dependency_notes = [], migration_plan = null, compatibility = [], limitations = [], rollback = [], candidate = 1, supersedes = null }) {
  const files = v.files.map((f) => ({ path: f.path, change: f.digest === null ? "deleted" : "changed", digest: f.digest })).sort((a, b) => compare(a.path, b.path));
  const pick = (re) => files.filter((f) => re.test(f.path)).map((f) => f.path);
  const [dependencies, migrations, shared] = [pick(DEPENDENCY), pick(MIGRATION), pick(SHARED)];
  const blockers = new Set();
  if (problems("receipt", receipt).length || receipt.result !== "passed" || receipt.subject.digest !== v.patch_digest || receipt.base_sha !== v.base_sha) blockers.add("tests_not_proven");
  if (!ci?.accepted || ci.sha !== v.head) blockers.add("ci_not_accepted");
  if (verdict?.status !== "approved" || verdict.head !== v.head || verdict.patch_digest !== v.patch_digest) blockers.add("review_not_approved");
  if (!REQUIRED_ROLES.every((r) => verdict?.accepted?.some((a) => a.role === r))) blockers.add("review_role_missing");
  if (dependencies.some((p) => !dependency_notes.some((n) => n.path === p))) blockers.add("dependency_change_not_explained");
  if (migrations.length && !(migration_plan?.reversible === true && migration_plan.steps?.length)) blockers.add("migration_without_reversal");
  if (shared.length && !compatibility.length) blockers.add("shared_contract_without_compatibility_evidence");
  if (!limitations.length) blockers.add("limitations_not_stated");
  if (!rollback.length) blockers.add("rollback_not_stated");
  if (!files.length) blockers.add("nothing_changed");
  const content = {
    schema: "dsi.release-candidate.v1", workflow: v.id, version: { candidate, supersedes }, simulation: true, qualified: false, authorizes: "nothing",
    revision: { repo: v.repo, base: v.base_sha, head: v.head, branch: v.branch, pull: v.pull }, patch_digest: v.patch_digest,
    changed_files: files,
    tests: { receipt_digest: receipt ? digest(receipt) : null, result: receipt?.result ?? null, counts: receipt?.counts ?? null, verifier: receipt?.verifier?.id ?? null },
    ci: { checks: ci?.checks ?? [], reruns: v.reruns, inconsistent: ci?.mixed ?? [] },
    reviews: (verdict?.accepted ?? []).map(({ by, role, digest: d, expires_at }) => ({ by, role, decision_digest: d, expires_at })),
    dependency_changes: dependencies.map((p) => ({ path: p, note: dependency_notes.find((n) => n.path === p)?.note ?? null })),
    migration: migrations.length ? { files: migrations, plan: migration_plan } : { files: [], plan: null },
    shared_contracts: shared, compatibility,
    limitations: [...limitations, ...(ci?.mixed?.length ? [`Checks with both outcomes on this commit: ${ci.mixed.length}. A rerun passed, the cause is not known.`] : [])],
    rollback, observability: [...SIGNALS],
    human_approval: { required: true, role: "human-owner", for: ["release decision", "merge", "deployment"], given: [] },
    blockers: [...blockers].sort(compare),
  };
  return { ...content, ready: blockers.size === 0, release_digest: digest(content) };
}
/** For a person or tool that rebuilds the bundle from its parts. The ledger itself checks that a bundle fits its own digest. */
export const releaseMatches = (release, parts) => { try { return digest(release) === digest(buildRelease(parts)); } catch { return false; } };
