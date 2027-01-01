//! Decides whether a pinned file of the website may be imported or adapted. Reading it for analysis is never gated here.
use dsi_contracts::contract::{Ask, decision_refusal};
use dsi_contracts::error::fail;
use dsi_contracts::{Kind, Result, Value, digest};
use serde_json::json;

/// The exact object that a person approves. Another file, path or licence result has another digest.
#[must_use]
pub fn review_subject(path: &str, sha256: &str, licence: &str) -> Value {
    json!({ "schema": "dsi.compat-review-subject.v1", "path": path, "sha256": sha256, "licence": licence })
}

/// The verdict for one path. `drifted` lists the paths that differ at the revision in use. Without this list nobody
/// compared the revisions, so nothing is allowed.
///
/// # Errors
/// `usage` when the lock or review manifest has an unsupported schema.
pub fn import_gate(lock: &Value, reviews: &Value, path: &str, at: &str, drifted: Option<&[&str]>) -> Result<Value> {
    if lock["schema"] != "dsi.compat-lock.v1" || !lock["artifacts"].is_object() {
        return fail(Kind::Usage, "bad_lock");
    }
    let Some(rows) = reviews["reviews"].as_array().filter(|_| reviews["schema"] == "dsi.compat-reviews.v1") else {
        return fail(Kind::Usage, "bad_reviews");
    };
    let refuse = |reason: &str| Ok(json!({ "path": path, "allowed": false, "reason": reason }));
    let Some(row) = lock["artifacts"].get(path) else { return refuse("not_in_lock") };
    let presence = row["presence"].as_str().unwrap_or("unreadable");
    if presence != "present" {
        return refuse(&format!("artifact_{presence}"));
    }
    if drifted.is_some_and(|d| d.contains(&path)) {
        return refuse("upstream_drift");
    }
    let rows: Vec<_> = rows.iter().filter(|r| r["path"] == path).collect();
    let mut reason = if rows.is_empty() { "review_missing" } else { "review_is_for_other_bytes" };
    let Some(sha256) = row["sha256"].as_str() else { return refuse("artifact_unreadable") };
    for r in rows.into_iter().filter(|r| r["sha256"] == sha256) {
        if r["licence"] != "cleared" {
            reason = "licence_not_cleared";
            continue;
        }
        let subject = review_subject(path, sha256, "cleared");
        match decision_refusal(&r["decision"], &Ask { kind: "human-approval", subject_kind: "contract", subject: &subject, at }) {
            None if drifted.is_none() => return refuse("drift_not_checked"),
            None => return Ok(json!({ "path": path, "allowed": true, "reason": "approved", "review_digest": digest(r)? })),
            Some(why) => reason = why,
        }
    }
    refuse(reason)
}
