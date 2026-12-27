//! One or more questions for every method, with the whole answer and its receipt. The two files are for programs that ask this one
//! and for people who recalculate it. The answers are of this crate, so an agreement here shows only that nothing changed.
//!
//! After a wanted change: `cargo run --example answer_pack < domain-calls.v1.jsonl > domain-answers.v1.jsonl`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
use dsi_domain_tools::calculate::{Build, answer};
use dsi_domain_tools::catalog::METHODS;
use dsi_replay::canonical::{canonical, digest};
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

/// Paths of all objects in a value, as JSON pointers.
fn objects(v: &Value, at: &str, out: &mut Vec<String>) {
    match v {
        Value::Object(m) => {
            out.push(at.to_owned());
            for (k, x) in m {
                objects(x, &format!("{at}/{}", k.replace('~', "~0").replace('/', "~1")), out);
            }
        }
        Value::Array(xs) => xs.iter().enumerate().for_each(|(i, x)| objects(x, &format!("{at}/{i}"), out)),
        _ => {}
    }
}

/// Fields that may be left out. A map has names and no fields. The records of an assurance claim and the messages of a replay
/// have their own format, which their engine reads. A mark that is left out counts as not seen, and a price as missing.
const OPTIONAL: [(&str, &str); 11] = [
    ("assurance.claim", "/records/#"),
    ("assurance.gaps", "/held"),
    ("chain.finality", "/marks"),
    ("chain.replay", "/messages/#"),
    ("exposure.common_oracle", "/upstreams"),
    ("exposure.factor_loss", "/positions/#/factors"),
    ("exposure.look_through", "/wraps"),
    ("exposure.reuse", "/backing"),
    ("lending.aave.accounts", "/snapshot/accounts/#/legs/#"),
    ("lending.aave.accounts", "/snapshot/accounts/#/legs/#/price"),
    ("stress.liquidation_cascade", "/accounts/#/collateral"),
];

#[test]
fn no_method_ignores_a_field_or_guesses_a_missing_one() {
    let build = Build { version: "0.1.0".into(), digest: "b".repeat(64) };
    let mut wrong = BTreeSet::new();
    for q in CALLS.lines().zip(ANSWERS.lines()).filter(|(_, a)| a.contains(r#""state":"calculated""#)).map(|(q, _)| q) {
        let q: Value = serde_json::from_str(q).unwrap();
        let method = q["method"].as_str().unwrap();
        let refused = |change: &dyn Fn(&mut Value)| {
            let mut q = q.clone();
            change(&mut q["input"]);
            q["input_digest"] = json!(digest(&q["input"]).unwrap_or_default());
            answer(&q, &build).is_err()
        };
        let mut at = vec![];
        objects(&q["input"], "", &mut at);
        for path in at {
            if !refused(&|v| v.pointer_mut(&path).unwrap()["surprise"] = json!(1)) {
                wrong.insert(format!("{method}: takes an unknown field at '{path}'"));
            }
            let place = path.split('/').map(|s| if s.parse::<usize>().is_ok() { "#" } else { s }).collect::<Vec<_>>().join("/");
            if OPTIONAL.contains(&(method, place.as_str())) {
                continue;
            }
            for k in q["input"].pointer(&path).unwrap().as_object().unwrap().keys() {
                if !refused(&|v| drop(v.pointer_mut(&path).unwrap().as_object_mut().unwrap().remove(k))) {
                    wrong.insert(format!("{method}: does not miss '{k}' at '{place}'"));
                }
            }
        }
        for k in q["input"].as_object().unwrap().keys() {
            if !refused(&|v| drop(v.as_object_mut().unwrap().remove(k))) {
                wrong.insert(format!("{method}: does not miss '{k}'"));
            }
            if !refused(&|v| v[k] = json!(0.5)) {
                wrong.insert(format!("{method}: takes a binary fraction as '{k}'"));
            }
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}
