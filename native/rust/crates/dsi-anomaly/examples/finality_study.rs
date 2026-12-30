//! Compares settings of the finality rule on the development scenarios and prints JSON.
//!
//! `cargo run --release --example finality_study -- [SEEDS] [SETTINGS AS JSON]`
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a study may fail loudly
#[path = "../tests/common/mod.rs"]
mod common;
use common::finality::{KINDS, RHYTHMS, finality_scenario};
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::{run_scenario, said, score};
use dsi_replay::canonical::digest;
use serde_json::{Map, Value, json};

const NAMES: [&str; 8] =
    ["incidents", "found", "incident_ticks", "right_ticks", "abstained_in_incidents", "quiet_ticks", "false_alarm_ticks", "abstained_in_quiet"];
fn counts(n: [i64; 8]) -> Map<String, Value> {
    NAMES.iter().zip(n).map(|(k, v)| ((*k).to_owned(), json!(v))).collect()
}
/// Computes the reference study used by the command and the release benchmark.
pub fn report(seeds: usize, over: Value) -> Value {
    let config = Config::read(&over).expect("settings");
    let (mut total, mut families, mut outputs) = ([0; 8], Map::new(), vec![]);
    for rhythm in RHYTHMS {
        for kind in KINDS {
            let (mut n, mut delays) = ([0; 8], vec![]);
            for k in 0..seeds {
                let x = finality_scenario(rhythm, kind, &format!("finality-{k}"));
                let r = run_scenario(&x, &config).expect("a run");
                let s = score(&x, &said(&r.events), r.tick_ms);
                outputs.push(r.digest);
                for l in &s.labels {
                    for (sum, more) in n.iter_mut().zip([1, i64::from(l.detected), l.ticks, l.right, l.abstained]) {
                        *sum += more;
                    }
                    delays.extend(l.latency_ticks.filter(|_| l.detected));
                }
                for (sum, more) in n[5..].iter_mut().zip(s.quiet) {
                    *sum += more;
                }
            }
            delays.sort_unstable();
            for (sum, more) in total.iter_mut().zip(n) {
                *sum += more;
            }
            let mut row = counts(n);
            let delay = delays.last().map(|max| json!({ "median": delays[(delays.len() - 1) / 2], "max": max }));
            row.insert("delay_ticks".into(), json!(delay));
            families.insert(format!("{}.{kind}", rhythm.name), row.into());
        }
    }
    let output_digest = digest(&json!(outputs)).expect("a digest");
    json!({ "schema": "dsi.finality-study/1", "config": over, "seeds": seeds, "output_digest": output_digest, "total": counts(total), "families": families })
}

fn main() {
    let mut argv = std::env::args().skip(1);
    let seeds = argv.next().map_or(6, |s| s.parse().expect("a number of seeds"));
    let over = argv.next().map_or(json!({}), |s| serde_json::from_str(&s).expect("settings"));
    let out = report(seeds, over);
    println!("{}", serde_json::to_string_pretty(&out).expect("text"));
}
