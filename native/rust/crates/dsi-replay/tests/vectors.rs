//! Frozen answers of the replaced JavaScript modules, from
//! `migration/domain/chain/vectors/`. See the README there for their origin.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_replay::canonical::{canonical, digest};
use dsi_replay::ledger::Ledger;
use dsi_replay::prng::Prng;
use num_bigint::BigInt;
use serde_json::{Value, json};

#[path = "../examples/ledger_trace.rs"]
#[allow(dead_code)]
mod trace;

fn file(name: &str) -> String {
    let path = format!("{}/../../../../migration/domain/chain/vectors/{name}", env!("CARGO_MANIFEST_DIR"));
    std::fs::read_to_string(&path).expect("the vector file is part of the repository")
}

#[test]
fn the_ledger_answers_every_frozen_operation_as_before() {
    let (mut ledger, mut n) = (Ledger::new(600, &["ok"]), 0);
    for (i, line) in file("ledger.v1.jsonl").lines().enumerate() {
        let v: Value = serde_json::from_str(line).unwrap();
        if v["op"]["op"] == "new" {
            ledger = Ledger::new(600, &["ok"]);
            continue;
        }
        let got = trace::answer(&mut ledger, &v["op"]).unwrap_or_else(|e| json!({"error": e.code}));
        assert_eq!(canonical(&got), canonical(&v["want"]), "line {}", i + 1);
        n += 1;
    }
    assert_eq!(n, 450, "every operation ran");
}

#[test]
fn a_seed_gives_the_same_numbers_as_before() {
    let v: Value = serde_json::from_str(&file("primitives.v1.json")).unwrap();
    let seeds = v["seeds"].as_array().unwrap();
    assert_eq!(seeds.len(), 5);
    for s in seeds {
        let mut r = Prng::new(s["seed"].as_u64().unwrap());
        let mut ten: Vec<i32> = (0..10).collect();
        let ints: Vec<i64> = (0..8).map(|_| r.int(-1000, 1000).unwrap()).collect();
        let picks: Vec<&str> = (0..6).map(|_| *r.pick(&["a", "b", "c"])).collect();
        r.shuffle(&mut ten);
        let chances: Vec<bool> = (0..8).map(|_| r.chance(0.3)).collect();
        let uniform: Vec<f64> = (0..4).map(|_| r.uniform()).collect();
        assert_eq!((json!(ints), json!(picks), json!(ten)), (s["ints"].clone(), s["picks"].clone(), s["shuffled"].clone()));
        assert_eq!((json!(chances), json!(uniform)), (s["chances"].clone(), s["uniform"].clone()));
        for want in s["normal"].as_array().unwrap() {
            // Only logarithm and cosine can differ between libraries, by the last bits.
            let (got, want) = (r.normal(), want.as_f64().unwrap());
            assert!((got - want).abs() <= 1e-15 * want.abs().max(1.0), "{got} {want}");
        }
        let (low, high) = (-BigInt::from(3).pow(100), BigInt::from(2).pow(130));
        let wide: Vec<String> = (0..6).map(|_| r.big(&low, &high).unwrap().to_string()).collect();
        assert_eq!(json!(wide), s["wide"]);
    }
}

#[test]
fn canonical_bytes_are_unchanged() {
    let v: Value = serde_json::from_str(&file("primitives.v1.json")).unwrap();
    let docs = v["canonical"].as_array().unwrap();
    assert_eq!(docs.len(), 6);
    for d in docs {
        assert_eq!(canonical(&d["value"]).unwrap(), d["text"].as_str().unwrap());
        assert_eq!(digest(&d["value"]).unwrap(), d["digest"].as_str().unwrap());
    }
}
