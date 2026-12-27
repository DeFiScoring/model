//! One or more questions for every method, with the whole answer and its receipt. The two files are for programs that ask this one
//! and for people who recalculate it. The answers are of this crate, so an agreement here shows only that nothing changed.
//!
//! After a wanted change: `cargo run --example answer_pack < domain-calls.v1.jsonl > domain-answers.v1.jsonl`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
use dsi_domain_tools::calculate::{Build, answer};
use dsi_domain_tools::catalog::METHODS;
use dsi_replay::canonical::canonical;
use serde_json::{Value, json};
use std::collections::BTreeSet;

const CALLS: &str = include_str!("../../../../../migration/domain/finance/vectors/domain-calls.v1.jsonl");
const ANSWERS: &str = include_str!("../../../../../migration/domain/finance/vectors/domain-answers.v1.jsonl");

#[test]
fn every_method_still_gives_the_same_answer_and_receipt() {
    let build = Build { version: "0.1.0".into(), digest: "b".repeat(64) };
    let (mut calculated, mut states) = (BTreeSet::new(), BTreeSet::new());
    assert_eq!(CALLS.lines().count(), ANSWERS.lines().count());
    for (q, want) in CALLS.lines().zip(ANSWERS.lines()) {
        let q: Value = serde_json::from_str(q).unwrap();
        let got = answer(&q, &build).and_then(|a| a.to_value()).unwrap_or_else(|e| json!({ "error": e.code }));
        assert_eq!(canonical(&got).unwrap(), want, "{q}");
        let state = got["state"].as_str().unwrap_or("error").to_owned();
        if state == "calculated" {
            calculated.insert(q["method"].as_str().unwrap().to_owned());
        }
        states.insert(state);
    }
    assert_eq!(calculated, METHODS.iter().map(|m| m.id.to_owned()).collect(), "a method without an answer in the pack");
    assert_eq!(states.len(), 4, "{states:?}");
}
