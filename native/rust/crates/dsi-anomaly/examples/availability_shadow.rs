//! Replays one public synthetic availability tape alongside the unmodified classifier.
//! `availability_shadow FAMILY SEED TICK [restart-reverse]`
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a synthetic replay must fail loudly
#[path = "../tests/sets/mod.rs"]
mod sets;
#[path = "../tests/tapes/mod.rs"]
mod tapes;

use dsi_anomaly::availability::{Monitor, Policy, Rhythms};
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::run_scenario;
use dsi_anomaly::observation::{Draft, Time};
use dsi_anomaly::synthetic::{TICK, scenario};
use dsi_replay::canonical::digest;
use serde_json::json;
use std::collections::BTreeSet;

fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    assert!((3..=4).contains(&args.len()), "FAMILY SEED TICK [restart-reverse]");
    let restart = args.get(3).is_some_and(|s| s == "restart-reverse");
    assert!(args.len() == 3 || restart, "unsupported replay mode");
    let family = args[0].as_str();
    let seed = args[1].parse::<u32>().expect("unsigned seed");
    let tick = args[2].parse::<i64>().expect("tick");
    assert!((1..=tapes::TICKS).contains(&tick), "tick outside tape");
    let mut x = if family == "conflicting_sources" {
        scenario(family, &seed.to_string(), Time::at(1_768_003_200_000)).unwrap()
    } else {
        let family = *tapes::DEVELOPMENT.iter().chain(tapes::HELD_OUT).find(|&&f| f == family).expect("synthetic family");
        tapes::tape(family, seed).scenario
    };
    x.end = x.start.plus(tick * TICK);
    x.records.retain(|r| r.known() <= x.end.ms);
    // The chain ID is a fixture scope used by the specialist; the records still describe a synthetic chain.
    for r in &mut x.records {
        match r {
            Draft::Observation(o) => o.network = "eip155:1".into(),
            Draft::Chain(c) => c.network = "eip155:1".into(),
        }
    }
    let mut records = x.read().unwrap();
    let policy = Policy::default();
    let rhythms = Rhythms::learn(&records, x.from, x.start, &policy).unwrap();
    let subject = rhythms.feeds.keys().next().expect("calibrated subject").clone();
    let mut m = Monitor::new(rhythms.clone(), policy.clone(), x.start).unwrap();
    m.prime(&records);
    let input = digest(&json!(records.iter().map(dsi_anomaly::observation::Record::digest).collect::<Vec<_>>())).unwrap();
    if restart {
        records.reverse();
    }
    for r in records.into_iter().filter(|r| r.known() > x.start.ms) {
        assert!(m.push(r), "fixture record refused");
    }
    if restart {
        m.advance(x.start.plus((tick / 2) * TICK), |_| {}).unwrap();
        m = Monitor::restore(rhythms, policy, &m.snapshot().unwrap()).unwrap();
    }
    m.advance(x.end, |_| {}).unwrap();
    let shadow = m.shadow(&subject).unwrap();
    let control = run_scenario(&x, &Config::default()).unwrap();
    let verdict = control.events.iter().filter_map(|e| e.verdict()).find(|d| d.verdict.at.ms == x.end.ms && d.verdict.subject == subject);
    let findings: Vec<_> = verdict.into_iter().flat_map(|d| d.verdict.all()).collect();
    let availability_findings: Vec<_> = findings.iter().filter(|f| f.cause.is_some_and(|c| tapes::study::CAUSES.contains(&c))).collect();
    let classified: BTreeSet<_> = availability_findings.iter().flat_map(|f| &f.providers).collect();
    let failed: BTreeSet<_> = shadow.feeds.iter().filter(|f| f.status.fails()).map(|f| &f.source).collect();
    let comparison = if verdict.is_none() {
        "no_classifier_verdict"
    } else if classified == failed && availability_findings.iter().all(|f| !f.providers.is_empty()) && findings.iter().all(|f| !f.category.abstains()) {
        "same_availability_signal"
    } else {
        "different_availability_signal"
    };
    let out = json!({
        "schema": "dsi.synthetic-shadow-replay/1", "synthetic": true, "family": family, "seed": seed, "input_digest": input,
        "monitor": shadow, "classifier": {"digest": control.digest, "findings": findings.iter().map(|f| f.cause.unwrap_or_else(|| f.category.name())).collect::<Vec<_>>()}, "comparison": comparison,
    });
    println!("{out}");
}
