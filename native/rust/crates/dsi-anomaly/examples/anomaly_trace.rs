//! Prints one line of digests for each development tape: records, labels, calibration and output.
//!
//! `cargo run --release --example anomaly_trace -- SEED...`
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::run_scenario;
use dsi_anomaly::observation::Time;
use dsi_anomaly::synthetic::{FAMILIES, scenario};
use dsi_replay::canonical::digest;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let start = Time::parse("2026-01-10T00:00:00Z").ok_or("start")?;
    for seed in std::env::args().skip(1) {
        for family in FAMILIES {
            let x = scenario(family, &seed, start)?;
            let r = run_scenario(&x, &Config::default())?;
            let of = |v| digest(&v);
            println!("{family} {seed} {} {} {} {}", of(serde_json::to_value(&x.records)?)?, of(serde_json::to_value(&x.labels)?)?, r.calibration, r.digest);
        }
    }
    Ok(())
}
