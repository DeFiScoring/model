//! Measures account reconstruction and market arithmetic.
//!
//! `lending_load generate SNAPSHOTS [SEED]` writes synthetic snapshots of 100
//! accounts with 5 legs, one for each line. `lending_load run` reads them.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a developer tool may fail loudly
use dsi_finance::comet::{self, Asset, Base, Borrower, INDEX_SCALE};
use dsi_finance::u256::{RAY, WAD};
use dsi_finance::{U256, position::reconstruct};
use dsi_replay::prng::Prng;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::io::{BufRead, stdin};
use std::time::Instant;

fn generate(snapshots: u64, seed: u64) {
    let mut r = Prng::new(seed);
    for _ in 0..snapshots {
        let accounts: Vec<Value> = (0..100)
            .map(|a| {
                let legs: Vec<Value> = (0..5)
                    .map(|i| {
                        let (balance, index, price) = (r.int(1, 1 << 50).unwrap(), r.int(0, 1 << 50).unwrap(), r.int(1, 1 << 40).unwrap());
                        let index = RAY.plus(U256::from(index.unsigned_abs()).times(U256::new(1_000_000_000_000)).unwrap()).unwrap().to_string();
                        let price = json!({"status": "observed", "value": price.to_string(), "observed_at": "2025-12-31T23:59:00Z", "known_at": "2025-12-31T23:59:00Z"});
                        let mut leg = json!({"leg_id": format!("l{i}"), "asset": format!("a{i}"), "side": if i < 3 { "collateral" } else { "debt" }, "scaled_balance": balance.to_string(), "index_ray": index, "decimals": 6, "price": price});
                        if i < 3 {
                            leg["liquidation_threshold_bps"] = 8001.into();
                            leg["ltv_bps"] = 7500.into();
                            leg["enabled_as_collateral"] = true.into();
                        }
                        leg
                    })
                    .collect();
                json!({"account_id": format!("acct-{a:03}"), "legs": legs})
            })
            .collect();
        println!(
            "{}",
            json!({"schema": "dsi-lending-snapshot/1", "as_of": "2026-01-01T00:00:00Z", "base_currency": {"symbol": "S", "decimals": 8}, "max_price_age_seconds": 3600, "accounts": accounts})
        );
    }
}
fn percentiles(mut ns: Vec<u128>) -> Value {
    ns.sort_unstable();
    let at = |p: usize| ns[(ns.len() * p / 100).min(ns.len() - 1)] as f64 / 1000.0;
    json!({"p50_us": at(50), "p95_us": at(95)})
}
fn peak_kb() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    status.lines().find(|l| l.starts_with("VmHWM"))?.split_whitespace().nth(1)?.parse().ok()
}
fn run() {
    let (mut times, mut refusals, mut accounts, mut all) = (vec![], vec![], 0, Sha256::new());
    for line in stdin().lock().lines() {
        let mut s: Value = serde_json::from_str(&line.unwrap()).unwrap();
        let t = Instant::now();
        let out = reconstruct(&s, "aave-v3.7").unwrap().to_value();
        times.push(t.elapsed().as_nanos());
        accounts += out["accounts"].as_array().unwrap().len();
        all.update(dsi_replay::canonical::canonical(&out).unwrap());
        s["accounts"][99]["legs"][4]["index_ray"] = "1".into(); // the last value of all is wrong
        let t = Instant::now();
        assert_eq!(reconstruct(&s, "aave-v3.7").unwrap_err().code, "index_below_one");
        refusals.push(t.elapsed().as_nanos());
    }
    let seconds = times.iter().sum::<u128>() as f64 / 1e9;
    let asset = |i: u64| Asset {
        balance: U256::from(i * 1_000_000_007),
        price: Some(U256::from(100_000_000 + i)),
        scale: WAD,
        borrow_factor: U256::new(800_000_000_000_000_000),
        liquidate_factor: U256::new(850_000_000_000_000_000),
        liquidation_factor: U256::new(930_000_000_000_000_000),
    };
    let base = Base { price: U256::new(100_000_000), scale: U256::new(1_000_000) };
    let borrowers: Vec<Borrower> = (1..=1000)
        .map(|i| Borrower { principal: U256::from(i * 977), borrow_index: INDEX_SCALE, base, assets: (0..5).map(|k| asset(i + k)).collect() })
        .collect();
    let t = Instant::now();
    let liquidatable = (0..200).flat_map(|_| &borrowers).filter(|b| comet::account(b).unwrap().liquidatable).count();
    let comet_rate = 200_000.0 / t.elapsed().as_secs_f64();
    println!(
        "{}",
        json!({"accounts": accounts, "accounts_per_second": (accounts as f64 / seconds).round(), "snapshot_of_100": percentiles(times), "refusal_at_the_last_leg": percentiles(refusals),
            "comet_accounts_per_second": comet_rate.round(), "comet_liquidatable": liquidatable, "peak_kb": peak_kb(), "results_digest": all.finalize().iter().map(|b| format!("{b:02x}")).collect::<String>()})
    );
}
fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, or: u64| args.get(i).map_or(or, |s| s.parse().expect("a number"));
    match args.first().map(String::as_str) {
        Some("generate") => generate(number(1, 200), number(2, 1)),
        Some("run") => run(),
        _ => panic!("generate SNAPSHOTS [SEED] | run"),
    }
}
