//! Prints what the alert timeline and the reads at a past time of #125 take from this crate, one JSON line for each scenario.
//!
//! `cargo run --example alert_readings > migration/domain/monitoring/vectors/alerts.v1.jsonl`
use dsi_anomaly::adapters::{alert_histories, alert_readings, to_validation_observation, words};
use dsi_anomaly::classify::Category;
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::run_scenario;
use dsi_anomaly::observation::{Draft, Observation, Time};
use dsi_anomaly::synthetic::{Scenario, scenario};
use serde_json::{Value, json};

const SUBJECT: &str = "net.synthetic|market.one|metric.level";
const SEED: &str = "test-1";
const START: i64 = 1_768_003_200_000;
const TICK: i64 = 300_000;
type Any<T> = Result<T, Box<dyn std::error::Error>>;

fn of(family: &str) -> Any<Scenario> {
    Ok(scenario(family, SEED, Time::at(START))?)
}
/// The rule and the readings of each category that ever held. `also` is a category that never did.
fn alerts(family: &str, also: Option<Category>) -> Any<Value> {
    let said = words(&run_scenario(&of(family)?, &Config::default())?.events);
    let said: Vec<_> = said.into_iter().filter(|w| w.subject == SUBJECT).collect();
    let mut histories: Vec<Value> = alert_histories(&said)?.iter().map(|(rule, readings)| json!({ "rule": rule, "readings": readings })).collect();
    if let Some(category) = also {
        histories.push(json!({ "rule": dsi_anomaly::adapters::alert_rule(SUBJECT, category), "readings": alert_readings(&said, SUBJECT, category)? }));
    }
    Ok(json!({ "kind": "alerts", "family": family, "seed": SEED, "histories": histories }))
}
/// Observations of two providers, and the one that was the newest at each moment. `want` does not come from the module under test.
fn point_in_time(family: &str) -> Any<Value> {
    let x = of(family)?;
    let mine = |o: &Observation| o.subject == "market.one" && ["feed.b", "feed.c"].contains(&o.provider.as_str());
    let rows: Vec<(&Draft, &Observation)> = x.records.iter().filter_map(|d| Some((d, d.reading().filter(|o| mine(o))?))).collect();
    let mut observations = vec![];
    for (draft, _) in &rows {
        observations.extend(to_validation_observation(&draft.read()?));
    }
    let mut reads = vec![];
    for tick in [10, 30, 36, 44] {
        for provider in ["feed.b", "feed.c"] {
            let at = Time::at(START + tick * TICK);
            let known = rows.iter().map(|r| r.1).filter(|o| o.provider == provider && o.value.is_some() && o.first_known_at.ms <= at.ms);
            let want = known.max_by_key(|o| (o.effective_at.ms, o.revision)).ok_or("nothing was known")?;
            reads.push(json!({ "entity": format!("{SUBJECT}|{provider}"), "field": "metric.level", "as_of": at, "known_by": at, "want": want.id }));
        }
    }
    Ok(json!({ "kind": "point_in_time", "family": family, "seed": SEED, "observations": observations, "reads": reads }))
}
/// The whole file.
pub fn document() -> Any<String> {
    let mut lines = vec![alerts("provider_outage", None)?, alerts("corrected_jump", None)?, alerts("dark", Some(Category::ProviderIncident))?];
    for family in ["corrected_jump", "late_correction", "delayed_indexing", "reorganization"] {
        lines.push(point_in_time(family)?);
    }
    let text: Result<Vec<String>, _> = lines.iter().map(dsi_replay::canonical::canonical).collect();
    Ok(text?.join("\n") + "\n")
}
#[allow(dead_code)] // a test uses the rest of this file
fn main() -> Any<()> {
    print!("{}", document()?);
    Ok(())
}
