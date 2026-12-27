//! Frozen answers. `lending-golden` was worked out by hand, `markets` comes
//! from the independent Python reference, and `lending` from the replaced
//! JavaScript. See `migration/domain/finance/README.md`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use dsi_finance::position::reconstruct;
use dsi_replay::canonical::canonical;
use serde_json::{Value, json};
use std::panic::catch_unwind;

fn read(name: &str) -> String {
    std::fs::read_to_string(format!("{}/../../../../migration/domain/finance/vectors/{name}", env!("CARGO_MANIFEST_DIR")))
        .expect("the vector file is part of the repository")
}
fn all(name: &str) -> usize {
    let text = read(name);
    for (i, line) in text.lines().enumerate() {
        let v: Value = serde_json::from_str(line).unwrap();
        let kind = v["kind"].as_str().unwrap();
        assert_eq!(canonical(&common::run(kind, &v["input"])), canonical(&v["want"]), "line {} {kind}", i + 1);
    }
    text.lines().count()
}
#[test]
fn the_independent_reference_agrees_on_market_arithmetic() {
    assert_eq!(all("markets.v1.jsonl"), 200);
}
#[test]
fn the_replaced_code_agrees_on_every_lending_module() {
    assert!(all("lending.v1.jsonl") > 250);
}

const RELEASES: [&str; 2] = ["aave-v3.4", "aave-v3.5"];
fn golden() -> Vec<Value> {
    let v: Value = serde_json::from_str(&read("lending-golden.v1.json")).unwrap();
    v["cases"].as_array().unwrap().clone()
}
fn check(c: &Value, release: &str) {
    let out = reconstruct(&c["snapshot"], release).unwrap().to_value();
    let accounts = out["accounts"].as_array().unwrap();
    assert_eq!(accounts.len(), c["expect"].as_object().unwrap().len());
    for a in accounts {
        let e = &c["expect"][a["account_id"].as_str().unwrap()];
        assert_eq!((&a["health_state"], &a["debt_ratio_state"]), (&e["health_state"], &e["debt_ratio_state"]));
        for (k, v) in e["exact"].as_object().unwrap() {
            assert_eq!(&a["exact"][k], v, "{k}");
        }
        if !e["fixed"].is_null() {
            assert_eq!(a["fixed"], e["fixed"][release]);
        }
        if !e["fixed_state"].is_null() {
            assert_eq!(a["fixed_state"], e["fixed_state"][release]);
        }
        if !e["bounds"].is_null() {
            assert_eq!(a["bounds"], e["bounds"]);
        }
        let each = |k: &str| Value::from(a["unpriced"].as_array().unwrap().iter().map(|u| u[k].clone()).collect::<Vec<_>>());
        if !e["unpriced"].is_null() {
            assert_eq!(each("leg_id"), e["unpriced"]);
        }
        if !e["unpriced_reasons"].is_null() {
            assert_eq!(each("reason"), e["unpriced_reasons"]);
        }
        let eligible = &e["liquidation_eligible"];
        assert_eq!(&a["liquidation_eligible"], if eligible.is_object() { &eligible[release] } else { eligible });
    }
    for (k, v) in c["portfolio"].as_object().into_iter().flatten() {
        assert_eq!(&out["portfolio"][k], v, "{k}");
    }
    assert_eq!(out["portfolio"]["pooled_health_factor"], Value::Null);
}
#[test]
fn every_hand_case_holds_under_both_roundings() {
    let cases = golden();
    assert_eq!(cases.len(), 18);
    for c in &cases {
        for release in RELEASES {
            check(c, release);
        }
    }
}
#[test]
fn a_change_of_any_one_expected_number_makes_the_checker_fail() {
    let mut tried = 0;
    let quiet = std::panic::take_hook();
    std::panic::set_hook(Box::new(|_| {}));
    let mut passed = vec![];
    for c in golden() {
        for release in RELEASES {
            for (id, e) in c["expect"].as_object().unwrap() {
                for path in [format!("/expect/{id}/exact"), format!("/expect/{id}/fixed/{release}")] {
                    for k in c.pointer(&path).and_then(Value::as_object).into_iter().flatten().map(|x| x.0) {
                        let mut bad = c.clone();
                        let slot = &mut bad.pointer_mut(&path).unwrap()[k];
                        *slot = if *slot == json!("1") { json!("2") } else { json!("1") };
                        if catch_unwind(|| check(&bad, release)).is_ok() {
                            passed.push(format!("{} {release} {path}/{k} {}", c["case_id"], e["health_state"]));
                        }
                        tried += 1;
                    }
                }
            }
        }
    }
    std::panic::set_hook(quiet);
    assert_eq!(passed, Vec::<String>::new());
    assert!(tried > 100, "{tried} fields");
}
