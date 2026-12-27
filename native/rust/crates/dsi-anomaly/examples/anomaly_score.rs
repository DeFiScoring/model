//! Scores one method on one set and prints JSON with the digest of the whole output.
//!
//! `cargo run --release --example anomaly_score -- SET METHOD`. Sets: dev and the
//! four frozen ones. Methods: the estimators, and `simple`. SET `estimators`
//! compares the estimators on moves of known size.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::cast_sign_loss, clippy::cast_possible_wrap, clippy::cast_possible_truncation)] // a study may fail loudly
#[path = "../tests/sets/mod.rs"]
mod sets;
use dsi_replay::canonical::digest;
use sets::report::{Study, study, tapes};

fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let (set, method) = (argv[0].as_str(), argv.get(1).map_or("mad", String::as_str));
    let out = if set == "estimators" {
        study()
    } else {
        let mut all = Study::default();
        tapes(set).iter().for_each(|tape| all.add(&tape(), method));
        all.report(set, method)
    };
    println!("{out}\n{}", digest(&out).unwrap());
}
