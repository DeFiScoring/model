//! Runs recorded tapes and prints each answer as a JSON line, to compare this
//! replay with another one. `tests/vectors.rs` runs the frozen file through the same code.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_chain::fleet::{Expected, Fleet, Saved};
use dsi_chain::replay::{Finality, Limits, Projection, Replay, Start, Through};
use serde_json::{Map, Value, json};
use std::io::{BufRead, Write};

const MANY: usize = 1 << 20;

fn projection(r: &Replay, through: Through) -> Value {
    let status = r.status().to_value();
    let Ok(Projection { complete, tip, balances, digest, .. }) = r.projection(through) else {
        return json!({"served": false, "status": status});
    };
    let balances: Map<String, Value> = balances.into_iter().map(|(a, b)| (a, b.to_string().into())).collect();
    json!({"served": true, "complete": complete, "status": status, "network": r.profile().id, "through": if through == Through::Head { "head" } else { "finalized" },
        "tip": {"position": tip.0, "hash": tip.1}, "balances": balances, "digest": digest})
}
fn support(s: std::result::Result<Finality, String>) -> Value {
    match s {
        Ok(f) => json!({"supported": true, "finality": if f == Finality::Finalized { "finalized" } else { "observed" }}),
        Err(why) => json!({"supported": false, "reason": why}),
    }
}
/// Everything that a reader can see.
pub fn view(r: &Replay, hashes: &[&str]) -> Value {
    let s = r.snapshot();
    let supports: Vec<Value> = hashes.iter().map(|h| support(r.supports(h).map_err(String::from))).collect();
    json!({"status": r.status().to_value(), "head": projection(r, Through::Head), "finalized": projection(r, Through::Finalized), "supports": supports,
        "snapshot": {"finalized": {"position": s.finalized.0, "hash": s.finalized.1}, "orphans": s.orphans, "incidents": s.incidents, "stats": s.stats, "tip": s.tip},
        "checkpoint": r.checkpoint().digest})
}

/// Runs one tape: every message, a restart at each cut, and the view at the end.
///
/// # Panics
/// When a restart from an own checkpoint fails.
pub fn run(tape: &Value) -> Value {
    let network = tape["network"].as_str().unwrap_or_default();
    let start = Start { position: 100, hash: "g100".into(), total_work: None };
    let rewind = tape["max_rewind"].as_u64().and_then(|n| usize::try_from(n).ok()).unwrap_or(0);
    let mut r = Replay::new(network, start, Limits { max_rewind: rewind, max_records: MANY }).expect("a supported network");
    let (mut codes, mut hashes) = (vec![], vec![]);
    let cuts: Vec<usize> = tape["cuts"].as_array().into_iter().flatten().filter_map(|c| usize::try_from(c.as_u64()?).ok()).collect();
    for (i, m) in tape["messages"].as_array().into_iter().flatten().enumerate() {
        if cuts.contains(&i) {
            let c = r.checkpoint();
            r = Replay::restore(&c.text, &c.digest, network, MANY).expect("our own checkpoint");
        }
        codes.push(r.apply_json(m).map_or_else(|e| Value::from(e.code), |()| Value::Null));
        hashes.extend(m["hash"].as_str().or(m["block_hash"].as_str()));
    }
    json!({"codes": codes, "view": view(&r, &hashes)})
}

/// Runs one tape of several networks.
///
/// # Panics
/// When a restart from an own checkpoint fails.
pub fn run_fleet(tape: &Value) -> Value {
    let nets: Vec<&str> = tape["networks"].as_array().into_iter().flatten().filter_map(Value::as_str).collect();
    let start = Start { position: 100, hash: "g100".into(), total_work: None };
    let mut f = Fleet::new(nets.iter().map(|n| ((*n).to_string(), start.clone(), Limits { max_rewind: 6, max_records: MANY }))).expect("supported networks");
    let (mut codes, mut asked) = (vec![], vec![]);
    for m in tape["messages"].as_array().into_iter().flatten() {
        codes.push(f.apply(m).map_or_else(|e| Value::from(e.code), |()| Value::Null));
        if let (Some(n), Some(h)) = (m["network"].as_str().filter(|n| nets.contains(n)), m["hash"].as_str().or(m["block_hash"].as_str())) {
            asked.push((n, h));
        }
    }
    let (saved, expected): (Saved, Expected) = f.checkpoint().expect("safe integers");
    let again = Fleet::restore(&saved, &expected, MANY).expect("our own checkpoint");
    let supports = |f: &Fleet| asked.iter().map(|(n, h)| support(f.supports(n, h).expect("in the fleet"))).collect::<Vec<_>>();
    assert_eq!((supports(&again), again.checkpoint()), (supports(&f), f.checkpoint()), "a restart changes nothing");
    let mut digests: Map<String, Value> = expected.networks.into_iter().map(|(k, v)| (k, v.into())).collect();
    digests.insert("origins".into(), expected.origins.into());
    json!({"codes": codes, "supports": supports(&f), "expected": digests})
}

fn main() -> std::io::Result<()> {
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().lines() {
        let tape: Value = serde_json::from_str(&line?)?;
        let v = if tape["networks"].is_array() { run_fleet(&tape) } else { run(&tape) };
        writeln!(out, "{}", dsi_replay::canonical::canonical(&v).unwrap_or_default())?;
    }
    Ok(())
}
