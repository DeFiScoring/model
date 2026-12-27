//! Reads one `[kind, input]` per line and writes one canonical result per line.
//! It is how this crate is compared with a second implementation.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a developer tool may fail loudly
#[path = "../tests/common/mod.rs"]
mod common;
use std::io::{BufRead, BufWriter, Write, stdin, stdout};

fn main() {
    let mut out = BufWriter::new(stdout().lock());
    for line in stdin().lock().lines() {
        let job: serde_json::Value = serde_json::from_str(&line.unwrap()).expect("one job per line");
        let answer = common::run(job[0].as_str().unwrap(), &job[1]);
        writeln!(out, "{}", dsi_replay::canonical::canonical(&answer).unwrap()).unwrap();
    }
}
