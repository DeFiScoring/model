//! `COVERAGE.md` names every method, its version and its reference, and everything that has no method.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
use dsi_domain_tools::catalog::{METHODS, to_value};
use serde_json::Value;
use std::collections::BTreeMap;

const PAGE: &str = include_str!("../COVERAGE.md");
const VECTORS: &str = include_str!("../../../../../migration/domain/finance/vectors/oracle.v1.jsonl");

#[test]
fn the_matrix_has_one_row_for_each_method_and_for_each_gap() {
    let rows: Vec<Vec<&str>> = PAGE.lines().filter(|l| l.starts_with("| `")).map(|l| l.trim_matches('|').split('|').map(str::trim).collect()).collect();
    let row = |id: &str| {
        let own: Vec<_> = rows.iter().filter(|r| r[0] == format!("`{id}`")).collect();
        assert_eq!(own.len(), 1, "{id}");
        own[0]
    };
    let mut families: BTreeMap<String, usize> = BTreeMap::new();
    for line in VECTORS.lines() {
        let v: Value = serde_json::from_str(line).unwrap();
        *families.entry(v["case"]["family"].as_str().unwrap().to_owned()).or_default() += 1;
    }
    for m in &METHODS {
        let r = row(m.id);
        assert_eq!((r.len(), r[1]), (6, m.version), "{}", m.id);
        assert!(r.iter().all(|cell| !cell.is_empty()), "{}", m.id);
        match m.independent_reference {
            Some(f) => assert!(r[5].starts_with(&format!("oracle of #125, {}", families[f])), "{}: {} cases, {}", m.id, families[f], r[5]),
            None => assert!(!r[5].contains("oracle of #125"), "{}", m.id),
        }
    }
    let all = to_value().unwrap();
    for (gap, why) in all["unsupported"].as_object().unwrap() {
        assert_eq!(row(gap)[1], why.as_str().unwrap());
    }
    for n in all["networks"].as_array().unwrap() {
        assert_eq!(row(n["id"].as_str().unwrap())[2], n["product_decision"].as_str().unwrap());
    }
    let known = METHODS.len() + all["unsupported"].as_object().unwrap().len() + all["networks"].as_array().unwrap().len();
    assert_eq!(rows.len(), known, "a row for something that does not exist");
}
