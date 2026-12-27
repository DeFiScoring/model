//! Frozen answers of the replaced JavaScript replay, from
//! `migration/domain/chain/vectors/tapes.v1.jsonl`. See the README there.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_replay::canonical::canonical;
use serde_json::Value;

#[path = "../examples/tape_trace.rs"]
#[allow(dead_code)]
mod trace;

#[test]
fn every_frozen_tape_ends_in_the_same_state_with_the_same_digests() {
    let path = format!("{}/../../../../migration/domain/chain/vectors/tapes.v1.jsonl", env!("CARGO_MANIFEST_DIR"));
    let text = std::fs::read_to_string(path).expect("the vector file is part of the repository");
    for (i, line) in text.lines().enumerate() {
        let v: Value = serde_json::from_str(line).unwrap();
        let got = if v["tape"]["networks"].is_array() { trace::run_fleet(&v["tape"]) } else { trace::run(&v["tape"]) };
        assert_eq!(canonical(&got), canonical(&v["want"]), "line {}", i + 1);
    }
    assert_eq!(text.lines().count(), 30);
}
