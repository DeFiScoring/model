//! Offline comparison of source classes against the same criteria.
//! The monthly total stays unknown because no quote or measured bill is supplied.
use dsi_chain::infrastructure::{SOURCE_CLASSES, monthly_cost};
use dsi_replay::canonical::{canonical, digest};
use serde_json::{Value, json};

fn main() -> dsi_chain::Result<()> {
    let as_of = "2026-12-29T00:00:00Z";
    let cost = monthly_cost(&[None; 5], "USD", as_of, 30)?;
    let compare = |class: &dsi_chain::infrastructure::SourceClass| {
        let criteria = class.answers.map(|(criterion, answer, basis)| (criterion, json!({"answer": answer, "basis": basis})));
        let missing = [
            ("egress", "Workload response bytes, included transfer and dated price"),
            ("restore", "Timed recovery using a pinned checkpoint and backfill range"),
            ("terms", "Dated permission for archive retention and use of returned evidence"),
        ];
        json!({
            "class": class.name,
            "structural": Value::Object(criteria.into_iter().map(|(key, value)| (key.to_string(), value)).collect()),
            "unmeasured": Value::Object(missing.into_iter().map(|(key, required)| (key.to_string(), json!({"value": null, "requires": required}))).collect()),
            "monthly_cost": {"currency": "USD", "total": cost.total, "missing": cost.missing},
        })
    };
    let comparison = json!({"as_of": as_of, "scope": "offline_evm_source_class_research", "options": SOURCE_CLASSES.iter().map(compare).collect::<Vec<_>>()});
    println!("{}", canonical(&json!({"digest": digest(&comparison)?, "comparison": comparison}))?);
    Ok(())
}
