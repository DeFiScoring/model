//! The frozen answers of the independent Python oracle (#125): seed 1, the first 700 cases.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
#[path = "oracle/mod.rs"]
mod adapter;

use dsi_replay::rational::Rat;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const VECTORS: &str = include_str!("../../../../../migration/domain/finance/vectors/oracle.v1.jsonl");

fn rat(v: &Value) -> Rat {
    Rat::parse(v.as_str().unwrap()).unwrap()
}
/// An upper end may be too high, and never too low. The rest of a shortfall is equal.
fn check_shortfall(id: &str, want: &Value, got: &Value) {
    if want.is_null() {
        assert_eq!(got["value"], Value::Null, "{id}: a cascade that did not settle has no number");
        return;
    }
    assert_eq!((&got["lower"], &got["left_out"]), (&want["lower"], &want["left_out"]), "{id}");
    assert!(rat(&got["upper"]) >= rat(&want["worst_case"]), "{id}");
    assert_eq!(got["value"].is_null(), got["lower"] != got["upper"], "{id}");
}

#[test]
fn the_engines_agree_with_the_independent_oracle() {
    let (mut agreed, mut unsupported) = (BTreeMap::new(), 0);
    for line in VECTORS.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let (case, mut want) = (&row["case"], row["expected"].clone());
        let id = case["id"].as_str().unwrap();
        let mut got = adapter::answer(case).unwrap();
        if got.get("unsupported").is_some() {
            unsupported += 1;
            continue;
        }
        let mut got = got["output"].take();
        assert_eq!(got["status"], want["status"], "{id}: {got}");
        if want["status"] == "ok" {
            if let Some(range) = want["value"].as_object_mut().unwrap().remove("shortfall") {
                check_shortfall(id, &range, &got["value"].as_object_mut().unwrap().remove("shortfall").unwrap());
            }
            assert_eq!(got["value"], want["value"], "{id}");
        }
        *agreed.entry(case["family"].as_str().unwrap().to_string()).or_insert(0) += 1;
    }
    assert_eq!((agreed.len(), agreed.values().sum::<i32>(), unsupported), (10, 513, 187));
}

#[test]
fn a_changed_case_and_an_unknown_family_get_no_answer() {
    let row: Value = serde_json::from_str(VECTORS.lines().next().unwrap()).unwrap();
    let mut case = row["case"].clone();
    case["family"] = "aave.unknown".into();
    assert_eq!(adapter::answer(&case).unwrap_err().code, "unknown_family");
    case["input"]["more"] = json!(1);
    assert_eq!(adapter::answer(&case).unwrap_err().code, "case_changed");
}
