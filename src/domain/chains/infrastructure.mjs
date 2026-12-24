// Source-class comparison. It ranks nothing and admits nothing.
//
// Properties are structural: what a reader can verify for itself with each
// class, given the interfaces it exposes. Cost, quota, licence and restore
// time depend on a vendor quote or a measurement. They stay `unknown` until a
// dated input is supplied, and a total with an unknown part is unknown.
import * as R from "../replay/lib/rational.mjs";
import { instant } from "../replay/lib/evidence.mjs";

export const CRITERIA = Object.freeze(["archive_state", "self_verifiable", "log_completeness_proof", "reorg_visibility", "backfill", "independent_of_vendor", "operator_burden"]);
const c = (value, basis) => Object.freeze({ value, basis, evidence_class: "expert_judgment" });
export const SOURCE_CLASSES = Object.freeze({
  rpc_service: Object.freeze({
    archive_state: c("depends_on_plan", "Historical state is served only if the vendor runs archive nodes and the plan includes them."),
    self_verifiable: c("partial", "Header links can be checked. State needs a Merkle proof against a trusted header. A bare balance reply cannot be checked."),
    log_completeness_proof: c("no", "A log query can omit entries. Rebuilding the receipts root from all receipts of a block is the check."),
    reorg_visibility: c("yes_if_hash_pinned", "Visible when each read is pinned by block hash and parents are linked. A number-only read hides a reorg, and a load balancer can answer from different heads."),
    backfill: c("bounded_by_limits", "Block-range, response-size and rate limits apply."),
    independent_of_vendor: c("no", "Two brands can resell one upstream. Independence must be shown by declared upstream."),
    operator_burden: c("low", "No node to run."),
  }),
  indexer: Object.freeze({
    archive_state: c("derived_only", "Holds decoded rows, not protocol state."),
    self_verifiable: c("no", "Rows carry the indexer's own decoding and reorg handling. They need a separate canonical source."),
    log_completeness_proof: c("no", "Missing rows look the same as no activity."),
    reorg_visibility: c("depends_on_product", "Some rewrite rows after a reorg without a retraction record."),
    backfill: c("fast", "History is already materialised."),
    independent_of_vendor: c("no", "Schema and upstream belong to the vendor."),
    operator_burden: c("low", "No node to run."),
  }),
  full_node: Object.freeze({
    archive_state: c("recent_only", "Old state is pruned. Block and receipt history can also expire, depending on client and settings."),
    self_verifiable: c("yes", "The node validates blocks itself."),
    log_completeness_proof: c("yes_within_retention", "Receipts are validated against the header while retained."),
    reorg_visibility: c("yes", "The node follows fork choice directly."),
    backfill: c("from_retention_point", "Older state needs an archive node or a re-execution."),
    independent_of_vendor: c("yes", "Client diversity still matters: one client bug affects every node running it."),
    operator_burden: c("medium", "Upgrades, monitoring, disk growth."),
  }),
  archive_node: Object.freeze({
    archive_state: c("yes", "State at any retained height."),
    self_verifiable: c("yes", "Validated on import, unless it was started from an unverified snapshot."),
    log_completeness_proof: c("yes", "All receipts retained."),
    reorg_visibility: c("yes", "The node follows fork choice directly."),
    backfill: c("complete", "Local reads."),
    independent_of_vendor: c("yes", "As for a full node."),
    operator_burden: c("high", "Large storage and long resync. Restore time must be measured, not assumed."),
  }),
  hybrid: Object.freeze({
    archive_state: c("depends_on_plan", "An RPC archive for history, checked against own headers."),
    self_verifiable: c("yes_with_proofs", "An own full node supplies trusted headers. Vendor replies are checked by proof or receipts root."),
    log_completeness_proof: c("yes_with_receipts", "Vendor receipts are rebuilt against own header."),
    reorg_visibility: c("yes", "Own node follows fork choice."),
    backfill: c("bounded_by_limits", "Vendor limits apply to history."),
    independent_of_vendor: c("partial", "History availability still depends on a vendor."),
    operator_burden: c("medium", "One node plus a verification path."),
  }),
});

const COST_PARTS = Object.freeze(["compute", "storage", "egress", "requests", "operations"]);
/**
 * Monthly cost from dated inputs: { part: { amount: "123.45", currency, quoted_at, source_id } }.
 * One missing, expired or foreign-currency part makes the total unknown.
 */
export function monthlyCost(parts, { currency, as_of, max_quote_age_days }) {
  if (!Number.isSafeInteger(max_quote_age_days) || max_quote_age_days < 0) throw new TypeError("max_quote_age_required");
  const missing = [], used = [];
  for (const p of COST_PARTS) {
    const q = parts?.[p];
    if (!q || q.amount === null || q.amount === undefined) { missing.push(`${p}:unknown`); continue; }
    if (q.currency !== currency) { missing.push(`${p}:currency`); continue; }
    if (!q.source_id) { missing.push(`${p}:no_source`); continue; }
    const age = instant(as_of) - instant(q.quoted_at);
    if (age < 0) { missing.push(`${p}:future_quote`); continue; }
    if (age > max_quote_age_days * 86_400_000) { missing.push(`${p}:expired_quote`); continue; }
    const v = R.parse(q.amount);
    if (v.n < 0n) throw new RangeError("negative_cost");
    used.push(v);
  }
  return { currency, status: missing.length ? "unknown" : "calculated", total: missing.length ? null : R.toFixed(R.sum(used), 2, "halfUp"), known_subtotal: R.toFixed(R.sum(used), 2, "halfUp"), missing };
}
