//! Human approvals in the first format, `dsi.signed-decision.v1`: a shared
//! `dsi.decision.v1` of kind `human-approval` with the epoch of the authority
//! and an Ed25519 signature. Without a valid signature it approves nothing.
use crate::principals::{Kind as Who, Principals};
use crate::shapes::{as_count, has_exact_keys, valid};
use crate::signing::{Signer, SigningKey, VerifyingKey, base64, signature_valid};
use dsi_contracts::canonical;
use dsi_contracts::error::DsiError;
use dsi_contracts::time::utc_millis;
use serde_json::{Value, json};

fn payload(decision: &Value, epoch: i64) -> Result<Vec<u8>, DsiError> {
    Ok(format!("dsi.signed-decision.v1\n{}", canonical(&json!({ "decision": decision, "epoch": epoch }))?).into_bytes())
}

/// For the person's own tool and for tests. No agent process holds this key.
pub fn sign_decision(decision: Value, epoch: i64, key: &SigningKey) -> Result<Value, DsiError> {
    let signature = base64(&key.sign(&payload(&decision, epoch)?).to_bytes());
    Ok(json!({ "schema": "dsi.signed-decision.v1", "decision": decision, "epoch": epoch, "signature": signature }))
}

/// A well-formed envelope around a valid shared decision. Says nothing about the signature.
pub fn is_signed_decision(a: &Value) -> bool {
    has_exact_keys(a, &["schema", "decision", "epoch", "signature"])
        && a["schema"] == "dsi.signed-decision.v1"
        && as_count(&a["epoch"]).is_some()
        && a["signature"].is_string()
        && valid("decision", &a["decision"])
}

/// True when `key` signed exactly this decision for this epoch.
pub fn decision_signature_valid(a: &Value, key: &VerifyingKey) -> bool {
    let (Some(epoch), Some(sig)) = (as_count(&a["epoch"]), a["signature"].as_str()) else {
        return false;
    };
    payload(&a["decision"], epoch).is_ok_and(|p| signature_valid(&p, sig, key))
}

/// What the signature has to be about. `actor` is None for the authority's own operations.
#[derive(Clone, Copy, Debug)]
pub struct Expected<'a> {
    /// Who acts.
    pub actor: Option<&'a str>,
    /// The operation to approve.
    pub operation: &'a str,
    /// The kind of the subject.
    pub subject_kind: &'a str,
    /// The digest that binds the approval to the request.
    pub binding: &'a str,
}
#[derive(Clone, Copy, Debug)]
/// The state of the authority at the moment of the check.
pub struct At<'a> {
    /// The epoch of the authority.
    pub epoch: i64,
    /// Milliseconds since 1970.
    pub now: i64,
    /// The longest lifetime of an approval.
    pub max_age_ms: i64,
    /// The digest of the capability policy in force.
    pub policy_digest: &'a str,
}

/// None when `a` approves `expected`, otherwise a denial code. Single use is the caller's transaction.
pub fn approval_problem(a: &Value, principals: &Principals, expected: Expected, at: At) -> Option<&'static str> {
    if a.is_null() {
        return Some("approval_required");
    }
    if !is_signed_decision(a) {
        return Some("approval_malformed");
    }
    let d = &a["decision"];
    let by = d["decided_by"]["id"].as_str().unwrap_or_default();
    let who = match principals.get(by) {
        Some(p) if p.kind == Who::Human && d["decided_by"]["role"] == "human-owner" && p.approves.iter().any(|o| o == expected.operation) => p,
        _ => return Some("approver_not_authorized"),
    };
    if expected.actor.is_some_and(|actor| principals.names(by).iter().any(|n| n == actor) || principals.names(actor).iter().any(|n| n == by)) {
        return Some("approver_is_actor");
    }
    if !who.public_key.as_ref().is_some_and(|k| decision_signature_valid(a, k)) {
        return Some("approval_signature");
    }
    if d["kind"] != "human-approval"
        || d["outcome"] != "allow"
        || d["subject"]["kind"] != expected.subject_kind
        || d["subject"]["digest"] != expected.binding
        || d["policy_digest"] != at.policy_digest
    {
        return Some("approval_mismatch");
    }
    if as_count(&a["epoch"]) != Some(at.epoch) {
        return Some("approval_stale_epoch");
    }
    let (Some(from), Some(to)) = (d["decided_at"].as_str().and_then(utc_millis), d["expires_at"].as_str().and_then(utc_millis)) else {
        return Some("approval_malformed");
    };
    if to <= from || to - from > at.max_age_ms {
        return Some("approval_lifetime");
    }
    if at.now < from {
        return Some("approval_not_yet_valid");
    }
    (at.now >= to).then_some("approval_expired")
}
