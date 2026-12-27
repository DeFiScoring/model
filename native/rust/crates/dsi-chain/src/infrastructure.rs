//! Comparison of the kinds of source. It ranks nothing and admits nothing.
//!
//! Properties are structural: what a reader can verify for itself with each
//! kind, given the interfaces that it exposes. They are expert judgment. Cost,
//! quota, licence and restore time depend on a quote or a measurement. They
//! stay unknown until a dated input is supplied, and a total with an unknown
//! part is unknown.
use crate::{Error, Result};
use dsi_replay::evidence::instant;
use dsi_replay::rational::{Rat, Rounding};

/// One kind of source, with an answer and its basis for each criterion.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SourceClass {
    /// Its name.
    pub name: &'static str,
    /// Criterion, answer and basis.
    pub answers: [(&'static str, &'static str, &'static str); 7],
}
/// Every kind of source, against the same criteria.
pub const SOURCE_CLASSES: [SourceClass; 5] = [
    SourceClass {
        name: "rpc_service",
        answers: [
            ("archive_state", "depends_on_plan", "Historical state is served only if the vendor runs archive nodes and the plan includes them."),
            (
                "self_verifiable",
                "partial",
                "Header links can be checked. State needs a Merkle proof against a trusted header. A bare balance reply cannot be checked.",
            ),
            ("log_completeness_proof", "no", "A log query can omit entries. Rebuilding the receipts root from all receipts of a block is the check."),
            (
                "reorg_visibility",
                "yes_if_hash_pinned",
                "Visible when each read is pinned by block hash and parents are linked. A number-only read hides a reorg, and a load balancer can answer from different heads.",
            ),
            ("backfill", "bounded_by_limits", "Block-range, response-size and rate limits apply."),
            ("independent_of_vendor", "no", "Two brands can resell one upstream. Independence must be shown by declared upstream."),
            ("operator_burden", "low", "No node to run."),
        ],
    },
    SourceClass {
        name: "indexer",
        answers: [
            ("archive_state", "derived_only", "Holds decoded rows, not protocol state."),
            ("self_verifiable", "no", "Rows carry the indexer's own decoding and reorg handling. They need a separate canonical source."),
            ("log_completeness_proof", "no", "Missing rows look the same as no activity."),
            ("reorg_visibility", "depends_on_product", "Some rewrite rows after a reorg without a retraction record."),
            ("backfill", "fast", "History is already materialised."),
            ("independent_of_vendor", "no", "Schema and upstream belong to the vendor."),
            ("operator_burden", "low", "No node to run."),
        ],
    },
    SourceClass {
        name: "full_node",
        answers: [
            ("archive_state", "recent_only", "Old state is pruned. Block and receipt history can also expire, depending on client and settings."),
            ("self_verifiable", "yes", "The node validates blocks itself."),
            ("log_completeness_proof", "yes_within_retention", "Receipts are validated against the header while retained."),
            ("reorg_visibility", "yes", "The node follows fork choice directly."),
            ("backfill", "from_retention_point", "Older state needs an archive node or a re-execution."),
            ("independent_of_vendor", "yes", "Client diversity still matters: one client bug affects every node running it."),
            ("operator_burden", "medium", "Upgrades, monitoring, disk growth."),
        ],
    },
    SourceClass {
        name: "archive_node",
        answers: [
            ("archive_state", "yes", "State at any retained height."),
            ("self_verifiable", "yes", "Validated on import, unless it was started from an unverified snapshot."),
            ("log_completeness_proof", "yes", "All receipts retained."),
            ("reorg_visibility", "yes", "The node follows fork choice directly."),
            ("backfill", "complete", "Local reads."),
            ("independent_of_vendor", "yes", "As for a full node."),
            ("operator_burden", "high", "Large storage and long resync. Restore time must be measured, not assumed."),
        ],
    },
    SourceClass {
        name: "hybrid",
        answers: [
            ("archive_state", "depends_on_plan", "An RPC archive for history, checked against own headers."),
            ("self_verifiable", "yes_with_proofs", "An own full node supplies trusted headers. Vendor replies are checked by proof or receipts root."),
            ("log_completeness_proof", "yes_with_receipts", "Vendor receipts are rebuilt against own header."),
            ("reorg_visibility", "yes", "Own node follows fork choice."),
            ("backfill", "bounded_by_limits", "Vendor limits apply to history."),
            ("independent_of_vendor", "partial", "History availability still depends on a vendor."),
            ("operator_burden", "medium", "One node plus a verification path."),
        ],
    },
];

/// The parts of a monthly cost.
pub const COST_PARTS: [&str; 5] = ["compute", "storage", "egress", "requests", "operations"];

/// A dated price.
#[derive(Clone, Copy, Debug)]
pub struct Quote<'a> {
    /// The amount. `None` means that nobody knows it.
    pub amount: Option<&'a str>,
    /// Its currency.
    pub currency: &'a str,
    /// When it was quoted.
    pub quoted_at: &'a str,
    /// Where.
    pub source_id: &'a str,
}
/// A monthly cost.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Cost {
    /// The total with two decimal places, only when every part is known.
    pub total: Option<String>,
    /// What the known parts add up to.
    pub known_subtotal: String,
    /// Part and reason, for each part that cannot be used.
    pub missing: Vec<(&'static str, &'static str)>,
}
/// Adds up dated quotes, one for each of [`COST_PARTS`] in that order. One
/// missing, expired or foreign-currency part makes the total unknown.
///
/// # Errors
/// On a malformed time or amount, and on a negative one.
pub fn monthly_cost(parts: &[Option<Quote<'_>>; 5], currency: &str, as_of: &str, max_quote_age_days: u32) -> Result<Cost> {
    let now = instant(as_of)?;
    let (mut missing, mut sum) = (vec![], Rat::zero());
    for (part, q) in COST_PARTS.into_iter().zip(parts) {
        let Some((q, amount)) = q.and_then(|q| Some((q, q.amount?))) else {
            missing.push((part, "unknown"));
            continue;
        };
        let age = now - instant(q.quoted_at)?;
        let why = if q.currency != currency {
            "currency"
        } else if q.source_id.is_empty() {
            "no_source"
        } else if age < 0 {
            "future_quote"
        } else if age > i64::from(max_quote_age_days) * 86_400_000 {
            "expired_quote"
        } else {
            let amount = Rat::parse(amount)?;
            if amount.is_negative() {
                return Err(Error::refused("negative_cost"));
            }
            sum = &sum + &amount;
            continue;
        };
        missing.push((part, why));
    }
    let known_subtotal = sum.to_fixed(2, Rounding::HalfUp);
    Ok(Cost { total: missing.is_empty().then(|| known_subtotal.clone()), known_subtotal, missing })
}
