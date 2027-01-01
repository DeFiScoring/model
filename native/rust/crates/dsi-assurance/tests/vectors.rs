//! Frozen answers of the replaced JavaScript. A case with `legacy` is one where
//! this crate differs on purpose. See `migration/domain/monitoring/README.md`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use dsi_assurance::evaluate::Cause;
use dsi_replay::canonical::canonical;
use serde_json::Value;

#[test]
fn recorded_registers_give_the_same_answers() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/domain/monitoring/vectors/assurance.v1.jsonl");
    let text = std::fs::read_to_string(path).expect("the vector file is part of the repository");
    let additions = include_str!("../../../../../migration/domain/monitoring/vectors/assurance-standing.v1.jsonl");
    let mut differ = 0;
    for (i, line) in text.lines().chain(additions.lines()).enumerate() {
        let v: Value = serde_json::from_str(line).unwrap();
        assert_eq!(canonical(&common::run(&v["job"])), canonical(&v["want"]), "line {}", i + 1);
        differ += usize::from(!v["legacy"].is_null());
    }
    assert_eq!((text.lines().count(), additions.lines().count(), differ), (CASES, 3, 4));
    for c in Cause::ALL {
        let wanted = format!("\"cause\":\"{}\"", c.name());
        assert!(text.contains(&wanted) || additions.contains(&wanted), "no case has {}", c.name());
    }
}
const CASES: usize = 47;

/// The catalog of #112 names two functions of this crate.
#[test]
fn the_catalog_of_risks_names_functions_that_exist() {
    let all = dsi_risk::catalog::methods().unwrap();
    let mut named: Vec<_> =
        all.iter().filter_map(|m| common::out(m)["implemented_by"].as_str().map(str::to_owned)).filter(|p| p.starts_with("dsi_assurance::")).collect();
    named.sort();
    let (_, _) = (dsi_assurance::evaluate, dsi_assurance::checklist::gap_report); // both compile
    assert_eq!(named, ["dsi_assurance::checklist::gap_report", "dsi_assurance::evaluate"]);
}
