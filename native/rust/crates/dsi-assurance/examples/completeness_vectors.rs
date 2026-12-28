//! Writes `migration/domain/monitoring/vectors/completeness.v1.jsonl`: one situation and its projection on each line.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a tool for the vectors
#[path = "../tests/common/mod.rs"]
mod common;
fn main() {
    for c in common::scenarios::all() {
        println!("{}", dsi_replay::canonical::canonical(&common::vector(&c)).unwrap());
    }
}
