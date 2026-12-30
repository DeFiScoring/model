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
use dsi_anomaly::evaluate::run_scenario;
use dsi_anomaly::synthetic::TICK;
use serde_json::{Map, Value, json};
use tapes::study::{Score, challenger, control, manifest, score, shadow};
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
fn shadow_study() {
    // Chosen separately from the original calibration and held-out seeds. The default policy is fixed.
    let seeds = [81_001, 81_002, 81_003, 81_004, 81_005];
    let old = score(HELD_OUT, &seeds, |t| control(t, &Config::default()));
    let availability = score(HELD_OUT, &seeds, |t| challenger(t, &Policy::default()));
    let guarded = score(HELD_OUT, &seeds, |t| shadow(t, &Policy::default()));
    let of = |x: &std::collections::BTreeMap<String, Score>| x.iter().map(|(k, s)| (k.clone(), s.json())).collect::<Map<String, Value>>();
    println!(
        "{}",
        json!({
            "manifest": manifest(HELD_OUT, &seeds), "seeds": seeds, "policy": Policy::default().digest().unwrap(),
            "control": of(&old), "availability": of(&availability), "shadow": of(&guarded),
        })
    );
}
/// How often the classifier gives each finding during the incidents of a held-out family.
fn words(family: &str) {
    let family = HELD_OUT.iter().chain(DEVELOPMENT).find(|f| **f == family).expect("a family");
    let mut out = std::collections::BTreeMap::<String, i64>::new();
    for seed in FRESH_SEEDS {
        let t = tapes::tape(family, seed);
        for d in run_scenario(&t.scenario, &Config::default()).unwrap().events.iter().filter_map(|e| e.verdict()) {
            let i = (d.verdict.at.ms - t.scenario.start.ms) / TICK;
            if t.gone.iter().any(|g| i > g.from && i <= g.to) {
                let said: Vec<_> = d.verdict.all().map(|f| format!("{:?}/{} {:?}", f.category, f.cause.unwrap_or("null"), f.providers)).collect();
                *out.entry(said.join(" + ")).or_default() += 1;
            }
        }
    }
    out.iter().for_each(|(k, n)| println!("{n:6} {k}"));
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
        // Added after the held-out tapes were scored. They explain a result and decide nothing.
        Some("words") => words(std::env::args().nth(2).as_deref().unwrap_or("chain_stands_feeds_dark")),
        Some("gaps") => {
            const GAPS: &[&str] = &["random_gaps_quiet", "random_gaps_outage"];
            for silence_cadences in 1..=8 {
                let all = score(GAPS, &FRESH_SEEDS, |t| control(t, &Config { silence_cadences, ..Config::default() }));
                line(&format!("control cadences {silence_cadences}"), &all["all"]);
            }
            for odds in [100, 1_000, 10_000, 100_000] {
                let all = score(GAPS, &FRESH_SEEDS, |t| challenger(t, &Policy { odds, ..Policy::default() }));
                line(&format!("challenger odds {odds}"), &all["all"]);
            }
        }
        Some("development") => both(DEVELOPMENT, &DEV_SEEDS),
        Some("held_out") => both(HELD_OUT, &FRESH_SEEDS),
        Some("shadow") => shadow_study(),
        _ => panic!("grid | manifest | development | held_out | sweep | words FAMILY | gaps | shadow"),
    }
}
