// Defensive review checklist and research-gap report. Reading published
// records only: no item asks for a call to a live contract.
import { deepFreeze } from "../replay/lib/canonical.mjs";
import { instant } from "../replay/lib/evidence.mjs";

const VERIFIED = "2026-12-24";
const gh = (repo, commit, path) => ({ repository: `https://github.com/${repo}`, commit, path, last_verified: VERIFIED });
export const SOURCES = deepFreeze({
  erc1967: gh("ethereum/ERCs", "c91d4e82c705ef353a7447069d7c850ea080ac2a", "ERCS/erc-1967.md"),
  erc2535: gh("ethereum/ERCs", "c91d4e82c705ef353a7447069d7c850ea080ac2a", "ERCS/erc-2535.md"),
  solidity_metadata: gh("ethereum/solidity", "8827887b0501bd3dbc870a8d6cb8f7cae8c1dd63", "docs/metadata.rst"),
  oz_timelock: gh("OpenZeppelin/openzeppelin-contracts", "c64a1edb67b6e3f4a15cca8909c9482ad33a02b0", "contracts/governance/TimelockController.sol"),
  oz_access: gh("OpenZeppelin/openzeppelin-contracts", "c64a1edb67b6e3f4a15cca8909c9482ad33a02b0", "contracts/access/AccessControl.sol"),
  oz_init: gh("OpenZeppelin/openzeppelin-contracts", "c64a1edb67b6e3f4a15cca8909c9482ad33a02b0", "contracts/proxy/utils/Initializable.sol"),
});
const item = (id, area, question, evidence, why, sources = []) => ({ id, area, question, evidence, why, sources });
export const CHECKLIST = deepFreeze([
  item("scope.source", "scope", "Which source revision and components did the review cover?", ["report", "source_revision"], "A review without a revision cannot be matched to deployed code."),
  item("scope.build", "scope", "Which compiler version and settings reproduce the deployed code?", ["compiler_settings", "reproducible_build"], "The default bytecode carries a metadata hash, so a filename or whitespace change alters it. A byte difference needs classification before it is called a code change.", ["solidity_metadata"]),
  item("scope.findings", "scope", "Is each finding closed, and did the reviewer check the fix?", ["report", "remediation_review"], "A fix that no reviewer checked is a new, unreviewed change."),
  item("proxy.pattern", "upgrade", "How does the contract resolve its code?", ["deployment_record"], "A beacon keeps the logic address for many proxies in one place. Its upgrade changes every attached proxy and leaves the proxy's own slot unchanged.", ["erc1967"]),
  item("proxy.facets", "upgrade", "For a diamond, was every facet reviewed?", ["deployment_record", "report"], "Facets share the diamond's storage but are deployed separately. This model holds one code hash per deployment, so a diamond stays unresolved.", ["erc2535"]),
  item("proxy.initializer", "upgrade", "Is the implementation contract itself locked against initialization?", ["source_revision"], "An uninitialized proxy or implementation can be taken over.", ["oz_init"]),
  item("control.upgrade", "access_control", "Who can change the code, and after what delay?", ["control_record"], "The admin slot may be empty or custom, so a missing admin event is not evidence of immutability.", ["erc1967"]),
  item("control.roles", "access_control", "Who administers the role administrators?", ["control_record"], "The default admin role administers itself and every role without its own admin.", ["oz_access"]),
  item("control.timelock", "governance", "Is there an extra timelock admin, and can anyone execute?", ["control_record"], "An optional admin can bypass the delay for role changes. Granting the executor role to the zero address opens execution to everyone.", ["oz_timelock"]),
  item("governance.dates", "governance", "Are proposal, queue, execution and pause dates recorded separately?", ["change_history"], "Only execution changes what is in force."),
  item("oracle.source", "oracle", "Which feeds are used, how old may a price be, and what happens after that?", ["oracle_configuration"], "Two feeds with one upstream are one source."),
  item("bridge.trust", "bridge", "Who can mint or release the bridged asset, and under what check?", ["bridge_configuration"], "The bridge is an assumption of every contract that accepts the asset."),
  item("liquidity.exit", "liquidity", "What market depth does liquidation rely on?", ["liquidity_record"], "Eligibility for liquidation does not mean a liquidator can execute at the oracle price."),
  item("incident.history", "incident", "Which incidents are published, when did they happen, and which are disputed?", ["incident_record"], "A disclosure date is not an occurrence date."),
]);

/** Checklist items with missing, stale or never verified evidence. `held`: { evidence type: last verified time }. */
export function gapReport({ deployment_id, held, asOf, maxAgeDays }) {
  if (!Number.isSafeInteger(maxAgeDays) || maxAgeDays < 1) throw new TypeError("max_age_required");
  const gaps = [];
  for (const c of CHECKLIST) for (const e of c.evidence) {
    const at = Object.hasOwn(held, e) ? held[e] : undefined;
    const state = at === undefined ? "missing" : at === null ? "never_verified" : instant(at) > instant(asOf) ? "verified_after_as_of" : instant(asOf) - instant(at) > maxAgeDays * 86_400_000 ? "stale" : null;
    if (state) gaps.push({ item: c.id, area: c.area, evidence: e, state, last_verified: at ?? null, question: c.question, citations: c.sources.map((s) => SOURCES[s]) });
  }
  return deepFreeze({ schema: "dsi-assurance-gaps/1", deployment_id, as_of: asOf, checked: CHECKLIST.reduce((a, c) => a + c.evidence.length, 0), gaps, note: "An empty list means that evidence is on file. It does not mean that the protocol is safe." });
}
