//! Runs recorded ledger operations and prints each answer as a JSON line.
//! `tests/vectors.rs` runs the frozen file through the same code.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_replay::ledger::{Batch, Counts, Delivery, Ledger, Manifest, Want};
use serde_json::{Value, json};
use std::io::{BufRead, Write};

fn counts(c: Counts) -> Value {
    json!({"new": c.new, "revision": c.revision, "duplicate": c.duplicate, "late_revision": c.late_revision, "dead": c.dead})
}

/// Runs one recorded operation.
pub fn answer(l: &mut Ledger, op: &Value) -> dsi_replay::Result<Value> {
    let s = |k: &str| op[k].as_str().unwrap_or_default();
    Ok(match s("op") {
        "deliver" => {
            let items = op["items"].as_array().cloned().unwrap_or_default();
            let interrupt_after = op["interruptAfter"].as_u64().and_then(|n| usize::try_from(n).ok());
            let batch = Batch { attempt_id: s("attempt_id"), known_at: s("known_at"), items: &items, checkpoint: None, interrupt_after };
            match l.deliver(&batch)? {
                Delivery::Applied(c) => json!({"result": "applied", "counts": counts(c)}),
                Delivery::Partial(c) => json!({"result": "partial", "counts": counts(c)}),
                Delivery::Failed(c) => json!({"result": "failed", "counts": counts(c)}),
                Delivery::Replayed(c) => json!({"result": "replayed", "counts": counts(c)}),
                Delivery::AttemptIdReused => json!({"result": "refused", "reason": "attempt_id_reused"}),
            }
        }
        "retract" => json!({"result": if l.retract(&op["chain_ref"], s("known_at"))? { "applied" } else { "duplicate" }}),
        "restore" => json!({"result": if l.restore(&op["chain_ref"], s("known_at"))? { "applied" } else { "duplicate" }}),
        "read" => l.read(s("source_id"), s("partition"), s("subject_id"), s("asOf"))?.to_value(),
        "visible" => l.visible(s("asOf"))?.iter().map(|r| r.fact_digest.clone()).collect::<Vec<_>>().into(),
        "publish" => {
            let want = |v: &Value| match v.as_array() {
                Some(a) => Want::Subjects(a.iter().filter_map(|x| x.as_str().map(String::from)).collect()),
                None => Want::Count(v.as_u64().and_then(|n| usize::try_from(n).ok()).unwrap_or(0)),
            };
            let manifest: Option<Manifest> = op["manifest"]["partitions"].as_object().map(|m| m.iter().map(|(k, v)| (k.clone(), want(v))).collect());
            match l.publish(s("run_id"), s("known_at"), s("asOf"), manifest.as_ref())? {
                None => json!({"result": "duplicate"}),
                Some(p) => json!({"result": if p.is_empty() { "published" } else { "incomplete" }, "problems": p}),
            }
        }
        "cohort" => {
            let c = l.current_cohort(s("asOf"))?;
            let newer: Vec<Value> = c.newer_incomplete.iter().map(|(run_id, problems)| json!({"run_id": run_id, "problems": problems})).collect();
            let run = c.cohort.map(|r| json!({"run_id": r.run_id, "known_at": r.known_at, "as_of": r.as_of, "complete": r.complete(), "problems": r.problems, "members": r.members, "digest": r.digest}));
            json!({"cohort": run, "age_seconds": c.age_seconds, "retracted_members": c.retracted_members, "newer_incomplete": newer})
        }
        "digest" => {
            let (rows, dead, retractions) = l.counts();
            json!({"economic": l.economic_digest()?, "rows": rows, "dead": dead, "retractions": retractions})
        }
        _ => Value::Null,
    })
}

fn main() -> std::io::Result<()> {
    let (mut ledger, mut out) = (Ledger::new(600, &["ok"]), std::io::BufWriter::new(std::io::stdout().lock()));
    for line in std::io::stdin().lock().lines() {
        let op: Value = serde_json::from_str(&line?)?;
        if op["op"] == "new" {
            ledger = Ledger::new(600, &["ok"]);
        }
        let v = answer(&mut ledger, &op).unwrap_or_else(|e| json!({"error": e.code}));
        writeln!(out, "{}", dsi_replay::canonical::canonical(&v).unwrap_or_default())?;
    }
    Ok(())
}
