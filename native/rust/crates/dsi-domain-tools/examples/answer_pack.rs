//! Reads questions (`dsi.domain-call/1`), one on each line, and prints the answers of this library in the same order.
//!
//! The receipts name a made-up program digest, 64 times `b`, so that the answers do not change with every build. This needs no
//! authority, because it calculates synthetic questions for a comparison and is no part of the program.
#![allow(clippy::expect_used, clippy::print_stdout)]
use dsi_domain_tools::calculate::{Build, answer};
use dsi_replay::canonical::canonical;
use serde_json::json;
use std::io::BufRead;

fn main() {
    let build = Build { version: "0.1.0".into(), digest: "b".repeat(64) };
    for line in std::io::stdin().lock().lines() {
        let question = serde_json::from_str(&line.expect("a line")).expect("JSON");
        let said = answer(&question, &build).and_then(|a| a.to_value()).unwrap_or_else(|e| json!({ "error": e.code }));
        println!("{}", canonical(&said).expect("canonical"));
    }
}
