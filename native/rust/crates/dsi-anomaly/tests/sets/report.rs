//! What a careful reader would want to know about one method on one set, as the
//! reference prints it. `examples/anomaly_score.rs` prints it, and
//! `tests/evaluation.rs` compares it with the frozen digests.
use super::SETS;
use dsi_anomaly::classify::Category;
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::{Score, fixed_threshold, lead_time, run_scenario, said, score, summarize};
use dsi_anomaly::observation::Time;
use dsi_anomaly::synthetic::{FAMILIES, Frame, Plan, Scenario, between, scenario, world};
use dsi_replay::canonical::digest;
use serde_json::{Value, json};

/// Seeds of the development families.
pub const DEV: [&str; 7] = ["dev-1", "dev-2", "dev-3", "dev-4", "dev-5", "test-1", "test-2"];
pub fn config(method: &str) -> Config {
    Config::read(&json!({ "estimator": method })).expect("an estimator")
}
/// Compares the estimators on moves of known size.
pub fn study() -> Value {
    let mut rows = vec![];
    for spikes in [0, 5, 20] {
        for estimator in ["mad", "iqr", "std", "ewma", "fixed"] {
            let mut row = json!({ "spikes_percent": spikes, "estimator": estimator });
            for size in [0, 3_000, 6_000, 12_000, 25_000] {
                let (mut hits, mut alarmed) = (0, 0);
                for n in 0..5 {
                    let seed = format!("est-{n}");
                    let s = seed.clone();
                    let level = move |i: i64, si: usize| {
                        let of = |lo, hi, name: &str| between(&s, lo, hi, &format!("{name}|{si}|{i}"));
                        let spike = if i < 0 && of(0, 99, "spike?") < spikes { of(15_000, 40_000, "spike") } else { 0 };
                        of(-500, 500, "rough") + spike + if i >= 40 { size } else { 0 }
                    };
                    let start = Time::parse("2026-01-20T00:00:00Z").unwrap();
                    let plan = Plan { level: Some(Box::new(level)), providers: super::TRIO.to_vec(), ..Plan::default() };
                    let x = world(&Frame { ticks: 60, ..Frame::new(&seed, start) }, plan);
                    let run = run_scenario(&x, &config(estimator)).unwrap();
                    let changed: Vec<(String, i64)> = said(&run.events)
                        .into_iter()
                        .filter(|v| v.category == Category::LegitimateChange)
                        .map(|v| (v.subject, (v.at - start.ms) / 60_000))
                        .collect();
                    // The first readings still have the spikes of the calibration window in front of them.
                    alarmed += changed.iter().filter(|(_, at)| *at > 13 && *at <= 40).count();
                    hits += ["one", "two"].iter().filter(|s| changed.iter().any(|(k, at)| k.contains(**s) && *at > 40 && *at <= 43)).count();
                }
                if size == 0 {
                    row["false_alarm_ticks"] = json!(format!("{alarmed}/270"));
                } else {
                    row[format!("found_{size}_ppm")] = json!(format!("{hits}/10"));
                }
            }
            rows.push(row);
        }
    }
    json!({ "schema": "dsi.anomaly-estimators/1", "seeds": 5, "rows": rows })
}

pub fn dev(family: &str, seed: &str) -> Scenario {
    scenario(family, seed, Time::parse("2026-01-10T00:00:00Z").unwrap()).unwrap()
}
/// Every tape of a set that a report covers, in its order.
pub fn tapes(set: &str) -> Vec<Box<dyn Fn() -> Scenario>> {
    if set == "dev" {
        let cases = FAMILIES.iter().flat_map(|f| DEV[..5].iter().map(move |seed| (*f, *seed)));
        return cases.map(|(f, seed)| Box::new(move || dev(f, seed)) as _).collect();
    }
    let set = SETS.into_iter().find(|s| s.name == set).expect("a set");
    let cases: Vec<_> = set.cases().collect();
    cases.into_iter().map(|(f, seed)| Box::new(move || (set.scenario)(f, seed, true)) as _).collect()
}
/// One method on some tapes, beside the simple baseline.
#[derive(Default)]
pub struct Study {
    scores: Vec<Score>,
    simple: Vec<Score>,
    pub outputs: Vec<String>,
    plain: Vec<String>,
}
impl Study {
    pub fn add(&mut self, x: &Scenario, method: &str) {
        let (said_simply, digest) = fixed_threshold(&x.records, x.start, x.end).unwrap();
        self.simple.push(score(x, &said_simply, 60_000));
        self.plain.push(digest);
        if method != "simple" {
            let run = run_scenario(x, &config(method)).unwrap();
            self.scores.push(score(x, &said(&run.events), run.tick_ms));
            self.outputs.push(run.digest);
        }
    }
    pub fn report(&self, set: &str, method: &str) -> Value {
        let (ours, outputs, lead) =
            if method == "simple" { (&self.simple, &self.plain, Value::Null) } else { (&self.scores, &self.outputs, lead_time(&self.scores, &self.simple)) };
        let mut out = json!({ "schema": "dsi.anomaly-evaluation/1", "set": set, "method": method, "output_digest": digest(&json!(outputs)).unwrap() });
        out.as_object_mut().unwrap().extend(summarize(ours).as_object().unwrap().clone());
        out["lead_over_simple"] = lead;
        out
    }
}
