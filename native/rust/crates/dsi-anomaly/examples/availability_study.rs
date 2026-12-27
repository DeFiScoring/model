//! Compares the availability monitor with the unchanged classifier (#229).
//!
//! `cargo run --release --example availability_study -- PART`. `grid` tries
//! operating points on the development tapes, `development` and `held_out`
//! score the frozen one, `sweep` tries other limits of the classifier on the
//! held-out tapes, and `manifest` names the tapes without scoring them.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a study may fail loudly
#[path = "../tests/sets/mod.rs"]
mod sets;
#[path = "../tests/tapes/mod.rs"]
mod tapes;
use dsi_anomaly::availability::Policy;
use dsi_anomaly::config::Config;
use serde_json::{Map, Value, json};
use tapes::study::{Score, challenger, control, manifest, score};
use tapes::{DEV_SEEDS, DEVELOPMENT, FRESH_SEEDS, HELD_OUT};

fn line(name: &str, s: &Score) {
    println!(
        "{name:32} found {:4}/{:<4} right {:4}/{:<4} false {:5}/{:<6} delay {:?}/{:?} asked {:?} confirmed {:?}",
        s.found,
        s.incidents,
        s.right,
        s.alarms,
        s.false_ticks,
        s.quiet,
        s.median(),
        s.delays.iter().max(),
        s.unconfirmed,
        s.confirmed
    );
}
fn both(families: &[&'static str], seeds: &[u32]) {
    let of = |x: &std::collections::BTreeMap<String, Score>| x.iter().map(|(k, s)| (k.clone(), s.json())).collect::<Map<String, Value>>();
    let (old, new) = (score(families, seeds, |t| control(t, &Config::default())), score(families, seeds, |t| challenger(t, &Policy::default())));
    for (k, s) in &old {
        line(&format!("control    {k}"), s);
        line(&format!("challenger {k}"), &new[k]);
    }
    println!("{}", json!({ "policy": Policy::default().digest().unwrap(), "control": of(&old), "challenger": of(&new) }));
}
fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("grid") => {
            for silence_cadences in [2, 3, 4, 5, 6, 8] {
                let all = score(DEVELOPMENT, &DEV_SEEDS, |t| control(t, &Config { silence_cadences, ..Config::default() }));
                line(&format!("control cadences {silence_cadences}"), &all["all"]);
            }
            for least_missed in [2, 3, 4] {
                for odds in [100, 1_000, 10_000, 100_000, 1_000_000] {
                    let all = score(DEVELOPMENT, &DEV_SEEDS, |t| challenger(t, &Policy { least_missed, odds, ..Policy::default() }));
                    line(&format!("challenger {least_missed} {odds}"), &all["all"]);
                }
            }
        }
        Some("manifest") => println!("{} {}", manifest(DEVELOPMENT, &DEV_SEEDS), manifest(HELD_OUT, &FRESH_SEEDS)),
        Some("sweep") => {
            for silence_cadences in 1..=8 {
                let all = score(HELD_OUT, &FRESH_SEEDS, |t| control(t, &Config { silence_cadences, ..Config::default() }));
                line(&format!("control cadences {silence_cadences}"), &all["all"]);
            }
        }
        Some("development") => both(DEVELOPMENT, &DEV_SEEDS),
        Some("held_out") => both(HELD_OUT, &FRESH_SEEDS),
        _ => panic!("grid | manifest | development | held_out | sweep"),
    }
}
