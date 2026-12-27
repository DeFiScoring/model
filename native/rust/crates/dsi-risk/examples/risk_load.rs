//! Measures the risk calculations.
//!
//! `risk_load generate JOBS [SEED] [ACCOUNTS]` writes synthetic jobs
//! `["kind", input]`, one for each line. `risk_load run` reads them.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a developer tool may fail loudly
#[path = "../tests/common/mod.rs"]
mod common;
use dsi_replay::prng::Prng;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::io::{BufRead, stdin};
use std::time::Instant;

fn cascade(r: &mut Prng, accounts: i64) -> Value {
    let mut int = |a, b| r.int(a, b).unwrap();
    let assets: Map<_, _> = ["X", "Y"]
        .iter()
        .map(|k| {
            let bids: Vec<_> = (0..12).map(|i| json!({"price": (100 - 2 * i).to_string(), "size": int(accounts, 4 * accounts).to_string()})).collect();
            ((*k).to_owned(), json!({"price": "100", "oracle": "o", "bids": bids}))
        })
        .collect();
    let borrowers: Vec<_> = (0..accounts)
        .map(|i| {
            let held = |q: i64| json!({"quantity": q.to_string(), "threshold": "0.8"});
            let (x, y) = (int(1, 20), int(0, 20));
            json!({"id": format!("a{i:04}"), "collateral": {"X": held(x), "Y": held(y)}, "debt": ((x + y) * int(40, 78)).to_string()})
        })
        .collect();
    json!({"assets": assets, "oracles": {"o": "live"}, "accounts": borrowers, "shock": {"prices": {"X": format!("0.{}", int(10, 40)), "Y": format!("0.{}", int(10, 40))}, "depth_lost": "0.5"},
        "close_factor": "0.5", "bonus": "0.05", "liquidations_paused": false, "max_rounds": 60, "min_repay": "5"})
}
fn clearing(r: &mut Prng, nodes: i64) -> Value {
    let names: Vec<_> = (0..nodes).map(|i| format!("n{i:02}")).collect();
    let assets: Map<_, _> = names.iter().map(|k| (k.clone(), json!(r.int(0, 30).unwrap().to_string()))).collect();
    let owes: Vec<_> = (0..nodes * 3)
        .map(|i| {
            let from = r.int(0, nodes - 1).unwrap();
            let to = (from + r.int(1, nodes - 1).unwrap()) % nodes;
            json!({"id": format!("o{i}"), "from": format!("n{from:02}"), "to": format!("n{to:02}"), "amount": r.int(1, 40).unwrap().to_string()})
        })
        .collect();
    json!({"nodes": names, "assets": assets, "owes": owes})
}
fn generate(jobs: i64, seed: u64, accounts: i64) {
    let mut r = Prng::new(seed);
    for i in 0..jobs {
        let losses: Vec<_> = (0..500).map(|_| format!("{}/1000", r.int(0, 300).unwrap())).collect();
        let points: Vec<_> = (0..365).map(|d| json!({"t": common::day(d), "price": r.int(80, 120).unwrap().to_string()})).collect();
        for job in [
            json!(["cascade", cascade(&mut r, accounts)]),
            json!(["clearing", clearing(&mut r, 12)]),
            json!(["tail", {"losses": losses, "level": "0.95", "min": 5, "confidence": 0.95}]),
            json!(["volatility", {"points": points, "step": 86_400, "min": 10}]),
            json!(["vault", {"vault": {"assets": "1000003", "supply": "999331", "offset": 3}, "x": (i + 1).to_string(), "delta": "-7"}]),
        ] {
            println!("{job}");
        }
    }
}
fn percentiles(ns: &mut [u128]) -> Value {
    ns.sort_unstable();
    let at = |p: usize| ns[(ns.len() * p / 100).min(ns.len() - 1)] as f64 / 1000.0;
    json!({"jobs": ns.len(), "per_second": (ns.len() as f64 * 1e9 / ns.iter().sum::<u128>() as f64).round(), "p50_us": at(50), "p95_us": at(95)})
}
fn run() {
    let (mut times, mut all) = (BTreeMap::<String, Vec<u128>>::new(), Sha256::new());
    for line in stdin().lock().lines() {
        let (kind, mut input): (String, Value) = serde_json::from_str(&line.unwrap()).unwrap();
        let t = Instant::now();
        let answer = common::run(&kind, &input).unwrap();
        times.entry(kind.clone()).or_default().push(t.elapsed().as_nanos());
        all.update(dsi_replay::canonical::canonical(&answer).unwrap());
        if kind == "cascade" {
            input["accounts"].as_array_mut().unwrap().last_mut().unwrap()["debt"] = json!("-1"); // the last value of all is wrong
            let t = Instant::now();
            assert!(common::run(&kind, &input).is_err());
            times.entry("cascade_refused_at_the_last_account".into()).or_default().push(t.elapsed().as_nanos());
        }
    }
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    let peak = status.lines().find(|l| l.starts_with("VmHWM")).and_then(|l| l.split_whitespace().nth(1)).and_then(|x| x.parse::<u64>().ok());
    let times: BTreeMap<_, _> = times.iter_mut().map(|(k, v)| (k, percentiles(v))).collect();
    println!("{}", json!({"times": times, "peak_kb": peak, "results_digest": all.finalize().iter().map(|b| format!("{b:02x}")).collect::<String>()}));
}
fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, or: i64| args.get(i).map_or(or, |s| s.parse().expect("a number"));
    match args.first().map(String::as_str) {
        Some("generate") => generate(number(1, 200), number(2, 1).unsigned_abs(), number(3, 20)),
        Some("run") => run(),
        _ => panic!("generate JOBS [SEED] [ACCOUNTS] | run"),
    }
}
