//! Measures one register. `generate CLAIMS [SEED]` writes records, one on each
//! line, and `run` adds them and asks about every claim. `graph SUBJECTS` asks
//! about one claim with that many dependencies, for the answer and for the
//! projection.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic, clippy::cast_precision_loss)] // a measurement
#[path = "../tests/common/mod.rs"]
mod common;
use common::*;
use dsi_replay::prng::Prng;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::io::{BufRead, stdin};
use std::time::Instant;

/// Four contracts, one claim, six changes and one incident for each claim.
fn generate(claims: i64, seed: u64) {
    let mut r = Prng::new(seed);
    for i in 0..claims {
        let id = |k: &str| format!("{k}{i}");
        for (k, on) in [
            ("pool", vec![id("oracle"), id("bridge")]),
            ("oracle", vec![]),
            ("bridge", vec![id("signer")]),
            ("signer", vec![format!("signer{}", r.int(0, claims - 1).unwrap())]),
        ] {
            println!("{}", dep(json!({"id": id(k), "depends_on": on})));
        }
        println!("{}", claim(json!({"id": id("audit"), "deployment_id": id("pool"), "assumes": [{"subject_id": id("oracle"), "surface": "oracle"}]})));
        for j in 0..6 {
            let who = id(r.pick(&["pool", "oracle", "bridge", "signer"]));
            let row = json!({"id": format!("c{i}.{j}"), "subject_id": who, "surface": *r.pick(&["parameter", "admin", "oracle"]), "stage": *r.pick(&["proposed", "queued", "paused", "executed"]), "proposal_id": format!("p{i}.{j}")});
            println!("{}", at(change(row), r.int(2, 40).unwrap()));
        }
        println!("{}", at(incident(json!({"id": id("inc"), "subject_ids": [id("signer")]})), r.int(2, 60).unwrap()));
    }
}
fn percentiles(ns: &mut [u128]) -> Value {
    ns.sort_unstable();
    let at = |p: usize| ns[(ns.len() * p / 100).min(ns.len() - 1)] as f64 / 1000.0;
    json!({"calls": ns.len(), "per_second": (ns.len() as f64 * 1e9 / ns.iter().sum::<u128>() as f64).round(), "p50_us": at(50), "p95_us": at(95)})
}
fn timed<T>(ns: &mut Vec<u128>, f: impl FnOnce() -> T) -> T {
    let t = Instant::now();
    let out = f();
    ns.push(t.elapsed().as_nanos());
    out
}
fn run() {
    let records: Vec<Value> = stdin().lock().lines().map(|l| serde_json::from_str(&l.unwrap()).unwrap()).collect();
    let (mut adds, mut refusals, mut views, mut asks, mut all) = (vec![], vec![], vec![], vec![], Sha256::new());
    let mut r = dsi_assurance::records::Register::new();
    for x in &records {
        let bad = with(x.clone(), json!({"evidence": []}));
        assert!(timed(&mut refusals, || r.add(&bad)).is_err());
        all.update(timed(&mut adds, || r.add(x)).unwrap());
    }
    for n in [20, 45] {
        let view = timed(&mut views, || r.view(&day(n)).unwrap());
        for x in records.iter().filter(|x| x["kind"] == "claim") {
            let a = timed(&mut asks, || view.evaluate(x["id"].as_str().unwrap(), &day(n)).unwrap());
            all.update(dsi_replay::canonical::canonical(&out(&a)).unwrap());
        }
    }
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    let peak = status.lines().find(|l| l.starts_with("VmHWM")).and_then(|l| l.split_whitespace().nth(1)).and_then(|x| x.parse::<u64>().ok());
    let digest = all.finalize().iter().map(|b| format!("{b:02x}")).collect::<String>();
    println!(
        "{}",
        json!({"add": percentiles(&mut adds), "refuse": percentiles(&mut refusals), "view": percentiles(&mut views), "evaluate": percentiles(&mut asks), "peak_kb": peak, "results_digest": digest})
    );
}
/// Each subject relies on the next two, and every tenth one has a change that the claim does not mention.
fn graph(n: i64) {
    let id = |i: i64| if i == 0 { "pool".to_owned() } else { format!("s{i}") };
    let mut records = vec![claim(json!({"assumes": []}))];
    for i in 0..=n {
        let on: Vec<_> = [2 * i + 1, 2 * i + 2].into_iter().filter(|x| *x <= n).map(id).collect();
        records.push(scenarios::whole(json!({"id": id(i), "depends_on": on})));
        if i % 10 == 5 {
            records.push(with(setting(&format!("c{i}"), "executed", 10), json!({"subject_id": id(i)})));
        }
    }
    let r = register(&records);
    let (when, gone) = (day(20), dsi_assurance::completeness::Withdrawal { source: "synthetic:doc".into(), known_at: day(19) });
    let (mut asks, mut projections) = (vec![], vec![]);
    let view = r.view(&when).unwrap();
    for _ in 0..200 {
        let a = timed(&mut asks, || view.evaluate("audit", &when).unwrap());
        let p = timed(&mut projections, || view.project("audit", scenarios::CHAIN, &when, std::slice::from_ref(&gone)).unwrap());
        assert_eq!((a.reasons.len(), p.withdrawn_evidence.len()), (records.len() - 2 - usize::try_from(n).unwrap(), records.len()));
    }
    println!("{}", json!({"subjects": n, "records": records.len(), "evaluate": percentiles(&mut asks), "project": percentiles(&mut projections)}));
}
fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, or: i64| args.get(i).map_or(or, |s| s.parse().expect("a number"));
    match args.first().map(String::as_str) {
        Some("generate") => generate(number(1, 1000), number(2, 1).unsigned_abs()),
        Some("run") => run(),
        Some("graph") => graph(number(1, 1000)),
        _ => panic!("generate CLAIMS [SEED] | run | graph SUBJECTS"),
    }
}
