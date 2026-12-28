//! The frozen sets, and what the classifier says about them.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::cast_sign_loss, clippy::cast_possible_wrap, clippy::cast_possible_truncation)] // a test may fail loudly
mod sets;
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::run_scenario;
use dsi_anomaly::synthetic::FAMILIES;
use dsi_replay::canonical::digest;
use serde_json::{Value, json};
use sets::report::{self, Study};
use sets::{SETS, Set};
use std::collections::BTreeMap;
use std::path::PathBuf;

fn vector(name: &str) -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../migration/domain/monitoring/vectors").join(name);
    serde_json::from_slice(&std::fs::read(path).expect("a vector")).expect("json")
}
/// Rebuilds one manifest and compares it with the frozen one.
fn frozen(set: &Set) {
    let want = vector(&format!("sets/{}.v1.json", set.name));
    let mut n = 0;
    for ((family, seed), row) in set.cases().zip(want["cases"].as_array().expect("cases")) {
        let x = (set.scenario)(family, seed, true);
        let got = json!({
            "family": family, "seed": seed, "records": x.records.len(), "labels": x.labels.len(),
            "records_sha256": digest(&serde_json::to_value(&x.records).unwrap()).unwrap(), "labels_sha256": digest(&serde_json::to_value(&x.labels).unwrap()).unwrap(),
        });
        assert_eq!(&got, row, "{} {family} {seed}", set.name);
        n += 1;
    }
    assert_eq!(n, want["cases"].as_array().unwrap().len());
    assert_eq!(digest(&json!({ "counts": want["counts"], "cases": want["cases"] })).unwrap(), want["total_sha256"]);
}
#[test]
fn the_first_frozen_set_is_rebuilt_byte_for_byte() {
    frozen(&SETS[0]);
}
#[test]
fn the_second_frozen_set_is_rebuilt_byte_for_byte() {
    frozen(&SETS[1]);
}
#[test]
fn the_third_frozen_set_is_rebuilt_byte_for_byte() {
    frozen(&SETS[2]);
}
#[test]
fn the_fourth_frozen_set_is_rebuilt_byte_for_byte() {
    frozen(&SETS[3]);
}

/// Compares each output with the frozen one of the reference. A release build
/// takes every tape and the two reports of the set. A debug build is about ten
/// times slower and takes the first seed of each family.
fn outputs(name: &str) {
    let want = vector("outputs.v1.json");
    let (every, seeds) =
        (!cfg!(debug_assertions), if name == "dev" { report::DEV.len() } else { SETS.iter().find(|s| s.name == name).expect("a set").seeds.len() });
    let want_outputs = want["sets"][name].as_array().expect("outputs");
    assert_eq!(want_outputs.len() % seeds, 0);
    let mut study = Study::default();
    let mut got: Vec<String> = vec![];
    let mut families: BTreeMap<&str, usize> = BTreeMap::new();
    if name == "dev" {
        for (row, family) in want_outputs.chunks(seeds).zip(FAMILIES) {
            for (seed, want) in report::DEV.into_iter().zip(row).take(if every { seeds } else { 1 }) {
                let digest = run_scenario(&report::dev(family, seed), &Config::default()).unwrap().digest;
                assert_eq!(*want, digest, "{family} {seed}");
                got.push(digest);
                *families.entry(family).or_default() += 1;
            }
        }
    }
    for (i, tape) in report::tapes(name).iter().enumerate().filter(|(i, _)| every || (name != "dev" && i % seeds == 0)) {
        study.add(&tape(), "mad");
        if name != "dev" {
            let digest = study.outputs.last().unwrap();
            assert_eq!(want_outputs[i], *digest, "{name} {i}");
            got.push(digest.clone());
            let family = SETS.iter().find(|s| s.name == name).unwrap().cases().nth(i).unwrap().0;
            *families.entry(family).or_default() += 1;
        }
    }
    println!("{name}: {} of {} outputs compared", got.len(), want_outputs.len());
    assert_eq!(got.len(), if every { want_outputs.len() } else { want_outputs.len() / seeds });
    let mut reports = BTreeMap::new();
    for method in ["mad", "simple"].into_iter().filter(|_| every) {
        let report = digest(&study.report(name, method)).unwrap();
        assert_eq!(want["reports"][format!("{name}.{method}")], report, "{name} {method}");
        reports.insert(method, report);
    }
    // `dsi_eval.benchmarks.anomaly_run` reads this line. It is printed only when every comparison above held.
    let line = json!({
        "set": name, "build": if every { "release" } else { "debug" }, "families": families,
        "outputs_digest": digest(&json!(got)).unwrap(), "reports": reports,
    });
    println!("dsi.anomaly-benchmark/1 {line}");
}
#[test]
fn the_development_families_give_the_frozen_outputs() {
    outputs("dev");
}
#[test]
fn the_first_frozen_set_gives_the_frozen_outputs() {
    outputs("evaluation");
}
#[test]
fn the_second_frozen_set_gives_the_frozen_outputs() {
    outputs("confirmation");
}
#[test]
fn the_third_frozen_set_gives_the_frozen_outputs() {
    outputs("third");
}
#[test]
fn the_fourth_frozen_set_gives_the_frozen_outputs() {
    outputs("fourth");
}
