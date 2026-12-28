//! What a score counts, on verdicts and labels that are worked out by hand.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::{START, at, custom, dev, find, tick, timed};
use dsi_anomaly::classify::Category::{self, ChainIncident, InsufficientEvidence, LegitimateChange, ProviderIncident, Quiet, Unknown};
use dsi_anomaly::classify::Certainty;
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::{Said, Score, Seen, Truths, fixed_threshold, interval, lead_time, run_scenario, score, summarize};
use dsi_anomaly::observation::{Draft, Observation, Time};
use dsi_anomaly::synthetic::{Label, Plan, TICK};
use dsi_replay::canonical::digest;
use serde_json::{Value, json};

fn says(subject: &str, i: i64, category: Category) -> Said {
    Said { subject: subject.into(), at: tick(i), category, cause: None, certainty: None, findings: vec![], restated: None }
}
/// An incident of the category that lasts from one tick to another.
fn label(subject: &str, from: i64, to: i64, category: Category) -> Label {
    Label { subject: subject.into(), from: at(from), to: at(to), category, causes: None, accept: None, corrected_at: None, corrected: None }
}
fn scored(labels: &[Label], verdicts: &[Said]) -> Score {
    score(Truths { family: "family.one", seed: "seed.one", start: Some(START), labels }, verdicts, TICK)
}
/// Forty quiet ticks, some of them changed. One incident lasts from tick 10 to tick 20, and a second subject has one that nobody saw.
fn example() -> Score {
    let mut l = label("s", 10, 20, LegitimateChange);
    (l.causes, l.accept) = (Some(vec!["cause.right".into()]), Some(vec![ChainIncident]));
    (l.corrected_at, l.corrected) = (Some(15), Some(Quiet));
    let unseen = Label { to: at(5).plus(TICK / 2), ..label("z", 3, 5, ChainIncident) };
    let mut rows: Vec<Said> = (1..=40).map(|i| says("s", i, Quiet)).collect();
    let mut set = |i: usize, c| {
        rows[i - 1].category = c;
        rows[i - 1].certainty = c.attributes().then_some(if i < 15 { Certainty::High } else { Certainty::Limited });
    };
    [5, 13, 32, 33].into_iter().for_each(|i| set(i, ProviderIncident));
    [14, 15, 18, 20, 21].into_iter().for_each(|i| set(i, LegitimateChange));
    set(6, Unknown);
    set(12, InsufficientEvidence);
    set(16, ChainIncident);
    rows[6].findings = vec![Unknown, ChainIncident];
    rows[7].findings = vec![Unknown];
    (rows[13].cause, rows[13].restated) = (Some("cause.right"), Some(Quiet));
    scored(&[l, unseen], &rows)
}
#[test]
fn every_tick_is_quiet_or_inside_or_shortly_after_an_incident() {
    let s = example();
    // Ticks 1 to 10 and 33 to 40. An alarm at 5, 7 (beside a quiet verdict) and 33, and an abstention at 6.
    assert_eq!(s.quiet, [18, 3, 1]);
    // Named at 5, 13, 14, 15, 16, 18, 20 and 33. Right at 14, 15, 16, 18 and 20. Shortly after: 21 and 32.
    assert_eq!(s.claimed, [8, 5, 2]);
}
#[test]
fn an_alarm_is_a_run_of_one_category_and_right_when_it_begins_inside() {
    let s = example();
    let got: Vec<_> = s.alarms.iter().map(|a| (a.category, (a.from - START.ms) / TICK, (a.to - START.ms) / TICK, a.right)).collect();
    let want = [
        (ProviderIncident, 5, 5, false),
        (ProviderIncident, 13, 13, false),
        (LegitimateChange, 14, 15, true),
        (ChainIncident, 16, 16, true),
        (LegitimateChange, 18, 18, true),
        (LegitimateChange, 20, 21, true),
        (ProviderIncident, 32, 33, false),
    ];
    assert_eq!(got, want);
    assert!(s.alarms.iter().all(|a| a.subject == "s" && a.family == "family.one"));
    // One that begins with the incident could not know of it, and one after its end is late.
    for (i, right) in [(10, false), (11, true), (20, true), (21, false)] {
        let s = scored(&[label("s", 10, 20, ChainIncident)], &[says("s", i, ChainIncident)]);
        assert_eq!(s.alarms[0].right, right, "{i}");
        assert_eq!(s.labels[0].detected, right, "{i}");
    }
}
#[test]
fn an_incident_counts_its_ticks_and_the_first_right_one() {
    let s = example();
    let [l, unseen] = &s.labels[..] else { panic!("two incidents") };
    assert_eq!((l.detected, l.only_beside, l.latency_ticks, l.first_sign_ticks), (true, false, Some(4), Some(2)));
    assert_eq!((l.ticks, l.right, l.abstained, l.wrong), (10, 5, 1, 1));
    // Ticks 11 to 15 were decided before the correction. The last word is quiet at 11 and 14.
    assert_eq!((l.cause_right, l.corrected), (Some(true), Some((5, 2))));
    assert_eq!((unseen.detected, unseen.only_beside, unseen.latency_ticks, unseen.first_sign_ticks), (false, false, None, None));
    // Two and a half ticks count as three.
    assert_eq!((unseen.ticks, unseen.right, unseen.cause_right, unseen.corrected), (3, 0, None, None));
    assert_eq!((l.seed.as_str(), l.subject.as_str(), l.category), ("seed.one", "s", LegitimateChange));
    let shorter = Label { to: at(5).plus(TICK / 2 - 1), ..label("z", 3, 5, ChainIncident) };
    assert_eq!(scored(&[shorter], &[]).labels[0].ticks, 2);
}
#[test]
fn a_further_explanation_is_no_detection_and_a_wrong_cause_is_counted() {
    let beside = Said { findings: vec![ChainIncident], ..says("s", 12, ProviderIncident) };
    let l = Label { causes: Some(vec!["cause.right".into()]), ..label("s", 10, 20, ChainIncident) };
    let s = scored(std::slice::from_ref(&l), std::slice::from_ref(&beside));
    assert_eq!((s.labels[0].detected, s.labels[0].only_beside, s.labels[0].cause_right), (false, true, None));
    let hit = Said { cause: Some("cause.other"), ..says("s", 13, ChainIncident) };
    let s = scored(&[l], &[beside, hit]);
    assert_eq!((s.labels[0].detected, s.labels[0].only_beside, s.labels[0].cause_right), (true, false, Some(false)));
}
#[test]
fn without_a_start_every_tick_of_the_incident_can_be_corrected() {
    let l = Label { corrected_at: Some(15), corrected: Some(Quiet), ..label("s", 10, 20, ChainIncident) };
    let rows: Vec<_> = (1..=40).map(|i| says("s", i, Quiet)).collect();
    let of = |start| score(Truths { family: "f", seed: "s", start, labels: std::slice::from_ref(&l) }, &rows, TICK).labels[0].corrected;
    assert_eq!([of(None), of(Some(START))], [Some((10, 10)), Some((5, 5))]);
}

#[test]
fn intervals_match_hand_worked_values() {
    // z is 1.959964. For 1 of 4: center 0.3725, half width 0.3269.
    assert_eq!(interval(1, 4), Some([0.046, 0.699]));
    assert_eq!(interval(5, 10), Some([0.237, 0.763]));
    assert_eq!([interval(0, 10), interval(10, 10), interval(0, 0)], [Some([0.0, 0.278]), Some([0.722, 1.0]), None]);
}
/// A share as a report writes it. Whole numbers have no decimals.
fn share(k: i64, n: i64, rate: f64) -> Value {
    let number = |x: f64| if x == 0.0 || x == 1.0 { json!(u8::from(x == 1.0)) } else { json!(x) };
    json!({ "k": k, "n": n, "rate": number(rate), "ci95": interval(k, n).unwrap().map(number) })
}
#[test]
fn a_report_adds_the_scores_up() {
    let empty = json!({ "k": 0, "n": 0, "rate": null, "ci95": null });
    let calm = Score { family: "family.two".into(), quiet: [2, 0, 0], ..Score::default() };
    let r = summarize(&[example(), calm]);
    let block = |quiet: i64, false_alarms: f64, abstained: f64| {
        json!({
            "recall": share(1, 2, 0.5), "false_negative_rate": 0.5, "time_right": share(5, 13, 0.385), "found_only_beside": 0,
            "precision": share(4, 7, 0.571), "tick_precision": share(5, 8, 0.625), "alarm_ticks_after_end": 2,
            "false_positive_rate": share(3, quiet, false_alarms), "latency_ticks": { "median": 4, "max": 4 },
            "abstention_in_incidents": share(1, 13, 0.077), "abstention_in_quiet": share(1, quiet, abstained), "wrong_ticks": share(1, 13, 0.077),
            "cause_named": share(1, 1, 1.0), "correction_accuracy": share(2, 5, 0.4),
        })
    };
    assert_eq!((&r["scenarios"], &r["overall"]), (&json!(2), &block(20, 0.15, 0.05)));
    assert_eq!(r["by_family"]["family.one"], block(18, 0.167, 0.056));
    let calm = &r["by_family"]["family.two"];
    assert_eq!((&calm["recall"], &calm["false_negative_rate"], &calm["false_positive_rate"]), (&empty, &Value::Null, &share(0, 2, 0.0)));
    assert_eq!(calm["latency_ticks"], json!({ "median": null, "max": null }));
    let categories = json!({
        "chain_incident": { "recall": share(0, 1, 0.0), "precision": share(1, 1, 1.0) },
        "legitimate_change": { "recall": share(1, 1, 1.0), "precision": share(3, 3, 1.0) },
        "provider_incident": { "recall": empty, "precision": share(0, 3, 0.0) },
    });
    assert_eq!(r["by_category"], categories);
    // High before tick 15: two false alarms and a right one.
    assert_eq!(r["by_certainty"], json!({ "high": share(1, 3, 0.333), "limited": share(3, 4, 0.75) }));
}
#[test]
fn an_abstention_that_was_expected_has_a_recall_and_no_precision() {
    let r = summarize(&[scored(&[label("s", 10, 20, Unknown)], &[says("s", 12, Unknown)])]);
    assert_eq!(r["by_category"], json!({ "unknown": { "recall": share(1, 1, 1.0), "precision": null } }));
    // Beside one that was found, one that was only a further explanation.
    let beside = Said { findings: vec![ChainIncident], ..says("t", 12, Quiet) };
    let s = scored(&[label("s", 10, 20, ChainIncident), label("t", 10, 20, ChainIncident)], &[says("s", 12, ChainIncident), beside]);
    assert_eq!(summarize(&[s])["overall"]["found_only_beside"], 1);
    let missed = |found: i64| {
        let (labels, rows): (Vec<_>, Vec<_>) = [("s", 1), ("t", 2), ("u", 3), ("v", 4)]
            .map(|(subject, i)| (label(subject, 10, 20, ChainIncident), says(subject, 12, if i <= found { ChainIncident } else { Quiet })))
            .into_iter()
            .unzip();
        summarize(&[scored(&labels, &rows)])["overall"]["false_negative_rate"].clone()
    };
    assert_eq!([missed(0), missed(1), missed(3), missed(4)], [json!(1), json!(0.75), json!(0.25), json!(0)]);
}
#[test]
fn a_lead_is_counted_only_where_both_saw_the_incident() {
    let seen = |i: usize, latency: Option<i64>, sign: Option<i64>| Seen {
        seed: format!("seed.{i}"),
        latency_ticks: latency,
        first_sign_ticks: sign,
        ..example().labels.remove(0)
    };
    // Ours, and the first sign of the other: leads of 4, 0, -2, 5, 6 and 7 ticks, and three that one or both missed.
    let rows =
        [(1, 5), (2, 2), (3, 1), (4, 9), (1, 7), (2, 9)].map(|(a, b)| (Some(a), Some(b))).into_iter().chain([(Some(1), None), (None, Some(1)), (None, None)]);
    let (ours, other): (Vec<_>, Vec<_>) = rows.enumerate().map(|(i, (a, b))| (seen(i, a, Some(0)), seen(i, None, b))).unzip();
    let of = |labels| [Score { labels, ..Score::default() }];
    let want = json!({ "both": 6, "median_lead_ticks": 4, "earlier": 4, "same": 1, "later": 1, "only_ours": 1, "only_other": 1 });
    assert_eq!(lead_time(&of(ours), &of(other)), want);
    assert_eq!(lead_time(&[], &[])["median_lead_ticks"], Value::Null);
}

#[test]
fn the_simple_monitor_follows_its_fixed_limits() {
    let o = find(&dev("quiet").records, |_| true);
    let row = |provider: &str, i: i64, value: Option<&str>| {
        Draft::Observation(Observation { provider: provider.into(), value: value.map(str::to_owned), ..timed(o.clone(), tick(i), tick(i), tick(i)) })
    };
    let rows = [
        ("feed.b", 1, Some("100")),
        ("feed.a", 2, Some("100")),
        ("feed.a", 3, Some("102")), // two percent from before and from the other: just usual
        ("feed.a", 4, Some("104.1")),
        ("feed.b", 4, Some("104.1")),
        ("feed.a", 5, Some("104.1")),
        ("feed.b", 5, Some("100")),
        ("feed.b", 6, Some("104.1")),
        ("feed.a", 10, None), // no value is no sign of life
        ("feed.a", 11, Some("104.1")),
        ("feed.c", 11, Some("1")), // nobody looks at a third one
        ("feed.a", 12, Some("101")),
        ("feed.b", 12, Some("101")),
        ("feed.a", 13, Some("999")), // after the end
    ];
    let rows: Vec<Draft> = rows.into_iter().map(|(p, i, v)| row(p, i, v)).collect();
    let (said, got) = fixed_threshold(&rows, START, at(12)).unwrap();
    let (p, l, q) = (ProviderIncident, LegitimateChange, Quiet);
    // Silent for more than three ticks after tick 5: from tick 9 on.
    let want = [p, q, q, l, p, q, q, q, p, p, q, l];
    assert_eq!(said.iter().map(|s| s.category).collect::<Vec<_>>(), want);
    assert_eq!(said.iter().map(|s| s.at).collect::<Vec<_>>(), (1..=12).map(tick).collect::<Vec<_>>());
    let event = |(i, c): (i64, Category)| {
        let subject = o.subject_key();
        json!({ "kind": "verdict", "subject": subject, "at": Time::long(tick(i)).to_string(), "category": c.name(), "cause": null, "certainty": null, "findings": [] })
    };
    assert_eq!(got, digest(&(1..).zip(want).map(event).collect()).unwrap());
}
#[test]
fn a_record_known_at_the_start_belongs_to_the_calibration() {
    let mut x = custom(Plan::default());
    let o = find(&x.records, |o| o.first_known_at.ms > START.ms);
    x.records.push(Draft::Observation(Observation { id: "obs.at-start".into(), ..timed(o, START.ms, START.ms, START.ms) }));
    let after = x.records.iter().filter(|r| r.known() > START.ms).count();
    let stats = run_scenario(&x, &Config::default()).unwrap().stats;
    assert_eq!((stats.received, stats.refused.len()), (after as u64, 0));
}
