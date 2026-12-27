//! Cost of a calculation inside the program, without processes and authority:
//! `cargo run --release --example measure`. Every input is synthetic.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic, clippy::cast_precision_loss, clippy::cast_possible_truncation)]
use dsi_domain_tools::calculate::{Build, answer};
use dsi_domain_tools::catalog::find;
use dsi_replay::canonical::{canonical, digest};
use serde_json::{Value, json};
use std::time::{Duration, Instant};

fn call(method: &str, chain: Option<&str>, input: Value) -> Value {
    let m = find(method).unwrap();
    json!({
        "schema": "dsi.domain-call/1", "method": method, "method_version": m.version, "as_of": "2026-01-01T00:00:00Z", "chain_id": chain, "revision": "a".repeat(40),
        "numeraire": m.numeraire.then_some("SYNTH-USD"), "max_age_seconds": 3600,
        "evidence": [{ "id": "synthetic.one", "digest": "c".repeat(64), "basis": "observed", "chain_id": "eip155:1", "block": { "position": 100, "hash": "0xh100" },
            "finality": "final", "observed_at": "2025-12-31T23:59:00Z", "known_at": "2025-12-31T23:59:30Z" }],
        "input_digest": digest(&input).unwrap(), "input": input,
    })
}
fn swap(_: usize) -> Value {
    call(
        "liquidity.constant_product",
        None,
        json!({ "amount_in": "1000000000000000000", "reserve_in": "811131000000000213000", "reserve_out": "526459000000000000" }),
    )
}
/// Blocks with four balance changes each. Every tenth block is replaced once.
fn replay(blocks: usize) -> Value {
    let net = "eip155:1";
    let mut m = vec![];
    let mut parent = "g100".to_owned();
    for i in 0..blocks {
        let mut add = |hash: &str| {
            let items: Vec<Value> =
                (0..4).map(|k| json!({ "ordinal": k, "account": format!("a{}", (i * 7 + k) % 50), "delta": format!("{}", i + k) })).collect();
            m.push(json!({ "network": net, "op": "header", "hash": hash, "position": 101 + i, "parent": parent }));
            m.push(json!({ "network": net, "op": "logs", "block_hash": hash, "total": 4, "items": items }));
            m.push(json!({ "network": net, "op": "head", "hash": hash }));
        };
        if i % 10 == 9 {
            add(&format!("old{i}"));
        }
        let hash = format!("h{i}");
        add(&hash);
        parent = hash;
    }
    let start = json!({ "position": 100, "hash": "g100", "total_work": null });
    call(
        "chain.replay",
        Some(net),
        json!({ "start": start, "checkpoint": null, "max_rewind": 64, "messages": m, "through": "head", "return_checkpoint": false }),
    )
}
fn cascade(accounts: usize) -> Value {
    let one =
        |i: usize| json!({ "id": format!("a{i}"), "debt": format!("{}", 700 + i % 200), "collateral": { "x": { "quantity": "10", "threshold": "0.8" } } });
    let bids: Vec<Value> = (0..20).map(|k| json!({ "price": format!("{}", 100 - k), "size": format!("{}", accounts / 4 + 1) })).collect();
    let v = json!({ "assets": { "x": { "price": "100", "oracle": "o", "bids": bids } }, "oracles": { "o": "live" }, "accounts": (0..accounts).map(one).collect::<Vec<_>>(),
        "shock": { "prices": { "x": "0.1" }, "depth_lost": "0.5" }, "close_factor": "0.5", "bonus": "0.05", "liquidations_paused": false, "max_rounds": 8, "min_repay": "1" });
    call("stress.liquidation_cascade", None, v)
}
/// The same accounts, with everybody selling at any price.
fn forced(accounts: usize) -> Value {
    let one = |i: usize| json!({ "units": "10", "debt": format!("{}", 700 + i % 200), "threshold": "0.8", "bonus": "0.05", "close_factor": "0.5" });
    let bids: Vec<Value> = (0..20).map(|k| json!({ "price": format!("{}", 100 - k), "size": format!("{accounts}") })).collect();
    let v = json!({ "price": "100", "shock": "0.1", "oracle": "live", "positions": (0..accounts).map(one).collect::<Vec<_>>(), "bids": bids, "max_rounds": 8 });
    call("stress.forced_selling", None, v)
}
fn seizure(_: usize) -> Value {
    let v = json!({ "release": "aave-v3.4", "base_decimals": 8, "total_debt_base": "1500000000000", "health_factor_wad": "970000000000000000", "debt_to_cover": "15000000000",
        "collateral": { "balance": "10000000000000000000", "decimals": 18, "price": "200000000000", "bonus_bps": 10500, "protocol_fee_bps": 1000 },
        "debt": { "balance": "15000000000", "decimals": 6, "price": "100000000" } });
    call("lending.aave.seizure", Some("eip155:1"), v)
}
/// Fractions grow with every round, so 64 rounds are the slowest question.
fn recursive(rounds: usize) -> Value {
    let v =
        json!({ "equity": "1000000.123456", "borrow_fraction": "0.876543", "rounds": rounds, "conversion_loss": "0.003217", "liquidation_threshold": "0.93" });
    call("exposure.recursive_borrowing", None, v)
}
/// One asset of many, so every other one is looked at.
fn limit(legs: usize) -> Value {
    let one = |i: usize| json!({ "units": "1000000", "decimals": 6, "price": format!("{}.37", i + 1), "threshold_bps": 8000 });
    call("exposure.liquidation_price", None, json!({ "legs": (0..legs).map(one).collect::<Vec<_>>(), "debt_value": "99999999" }))
}
fn clearing(nodes: usize) -> Value {
    let name = |i: usize| format!("n{i}");
    let owes: Vec<Value> = (0..nodes)
        .flat_map(|i| (1..4).map(move |k| (i, (i + k) % nodes)))
        .map(|(i, j)| json!({ "id": format!("o{i}-{j}"), "from": name(i), "to": name(j), "amount": format!("{}", 5 + i % 9) }))
        .collect();
    let assets: serde_json::Map<String, Value> = (0..nodes).map(|i| (name(i), json!(format!("{}", i % 11)))).collect();
    call("stress.clearing", None, json!({ "nodes": (0..nodes).map(name).collect::<Vec<_>>(), "assets": assets, "owes": owes }))
}
fn look_through(holdings: usize) -> Value {
    let one = |i: usize| json!({ "holder": format!("h{}", i % 5), "asset": format!("t{}", i % 97), "value": format!("{}.5", i + 1), "backs": null });
    call("exposure.look_through", None, json!({ "holdings": (0..holdings).map(one).collect::<Vec<_>>(), "wraps": {} }))
}
/// Highest resident memory of this process so far, in KiB.
fn peak() -> u64 {
    let s = std::fs::read_to_string("/proc/self/status").unwrap();
    s.lines().find_map(|l| l.strip_prefix("VmHWM:")).and_then(|l| l.trim().trim_end_matches(" kB").parse().ok()).unwrap()
}

type Make = fn(usize) -> Value;
fn main() {
    let build = Build { version: "0".into(), digest: "0".repeat(64) };
    println!("method | size | input bytes | runs | median us | p99 us | runs/s | peak KiB");
    let cases: [(&str, Make, usize); 9] = [
        ("liquidity.constant_product", swap, 1),
        ("exposure.look_through", look_through, 1000),
        ("stress.liquidation_cascade", cascade, 200),
        ("stress.forced_selling", forced, 200),
        ("lending.aave.seizure", seizure, 1),
        ("exposure.liquidation_price", limit, 200),
        ("exposure.recursive_borrowing", recursive, 32),
        ("stress.clearing", clearing, 40),
        ("chain.replay", replay, 1000),
    ];
    for (name, make, n) in cases {
        for size in [n, 2 * n] {
            let v = make(size);
            let state = answer(&v, &build).unwrap_or_else(|e| panic!("{name}: {}", e.code)).state;
            let (mut times, until) = (vec![], Instant::now() + Duration::from_secs(2));
            while Instant::now() < until || times.len() < 5 {
                let t = Instant::now();
                std::hint::black_box(answer(&v, &build).unwrap());
                times.push(t.elapsed().as_nanos() as u64);
            }
            times.sort_unstable();
            let (mid, high) = (times[times.len() / 2] as f64 / 1e3, times[times.len() * 99 / 100] as f64 / 1e3);
            let total = times.iter().sum::<u64>() as f64 / 1e9;
            let bytes = canonical(&v).unwrap().len();
            println!("{name} ({state}) | {size} | {bytes} | {} | {mid:.1} | {high:.1} | {:.0} | {}", times.len(), times.len() as f64 / total, peak());
        }
    }
}
