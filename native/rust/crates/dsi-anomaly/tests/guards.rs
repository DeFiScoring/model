//! One test per rule that a mutation run or the review of the reference found untested.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{
    Change, SUBJECT, add, at, calibrated, custom, dev, edit, find, fix, keep, later, live, mark, named, on_chain, providers, reading, row, run, scaled,
};
use dsi_anomaly::adapters::{alert_readings, words};
use dsi_anomaly::classify::Category;
use dsi_anomaly::observation::{Chain, ChainEvent, Draft, Observation, Status};
use dsi_anomaly::state::LIMITS;
use dsi_anomaly::synthetic::{Plan, Scenario, Spot};
use serde_json::json;

fn with(names: &[&str], reading: Change) -> Scenario {
    custom(Plan { providers: providers(names), reading, ..Plan::default() })
}
/// These providers are 3% off on the first subject.
fn wrong(names: &'static [&'static str]) -> Change {
    edit(move |x| names.contains(&x.provider) && x.one(20, 35), |o, _| scaled(o, 30_000))
}
const FOUR: [&str; 4] = ["feed.a", "feed.b", "feed.c", "feed.d"];

#[test]
fn a_halt_and_a_finality_stall_each_need_two_independent_node_sources() {
    for family in ["chain_halt", "finality_stall"] {
        let x = dev(family);
        run(&keep(&x, |r| r.chain().is_none_or(|c| c.source != "node.y"))).never("chain_incident");
        let same = on_chain(&x, |c| Chain { upstream: Some("up.nodes-x".into()), ..c });
        run(&same).never("chain_incident");
    }
}
#[test]
fn one_node_that_still_advances_disproves_a_halt() {
    let quiet = dev("quiet");
    let moving = quiet.records.iter().filter_map(Draft::chain).filter(|c| c.event == ChainEvent::Head && c.source == "node.y");
    let moving = moving.map(|c| Chain { id: format!("{}.z", c.id), source: "node.z".into(), upstream: Some("up.nodes-z".into()), ..c.clone() });
    run(&add(&dev("chain_halt"), moving.map(Draft::Chain))).never("chain_incident/chain_halt");
}
#[test]
fn a_majority_of_groups_is_needed_and_a_tie_is_a_conflict() {
    let four = ["feed.a", "feed.b", "feed.c", "feed.e"];
    let tie = run(&with(&four, wrong(&["feed.c", "feed.e"])));
    tie.has(&["unknown/conflicting_sources"]);
    tie.never("provider");
    run(&with(&four, wrong(&["feed.e"]))).has(&["provider_incident/diverging"]);
}
#[test]
fn mirrors_that_differ_from_each_other_are_not_a_conflict_between_sources() {
    run(&with(&["feed.a", "feed.d"], wrong(&["feed.d"]))).never("unknown/conflicting");
}
#[test]
fn several_faults_with_an_unknown_lineage_name_no_culprit() {
    let f = edit(
        |_| true,
        |o, x| {
            let upstream = o.upstream.clone().filter(|_| x.provider != "feed.c");
            let unit = if ["feed.b", "feed.c"].contains(&x.provider) && x.one(20, 80) { "unit.other".into() } else { o.unit.clone() };
            Observation { upstream, unit, ..o }
        },
    );
    let r = run(&with(&FOUR, f));
    r.has(&["unknown/lineage_unknown"]);
    r.never("provider");
}
#[test]
fn two_answers_for_one_revision_are_a_fault_and_the_first_one_stays_in_use() {
    let f = reading(|o, x| if x.provider == "feed.c" && x.one(20, 21) { vec![o.clone(), later(scaled(named(&o, ".b"), 500_000), 1_000)] } else { vec![o] });
    let r = run(&with(&FOUR, f));
    let roles: Vec<_> = r.of(21).verdict.finding.evidence.iter().map(|e| e.role).take(2).collect();
    assert_eq!(roles, ["first_answer", "second_answer"]);
    assert_eq!([21, 30, 32].map(|i| r.cause(i)), [Some("conflicting_revision"), Some("conflicting_revision"), None]);
}
#[test]
fn a_reading_whose_time_disagrees_with_its_own_block_is_a_clock_error() {
    let off = |o, x: &Spot<'_>| Observation { block: Some(x.clock.block(x.t - 120_000)), ..o };
    run(&with(&FOUR, edit(|x| x.provider == "feed.c" && x.during(20, 30), off))).has(&["provider_incident/timestamp_error"]);
}
#[test]
fn a_correction_of_a_reading_older_than_the_stored_history_is_reported() {
    let x = custom(Plan { calibration: 200, ..Plan::default() });
    let o = find(&x.records, |o| o.provider == "feed.a" && o.subject == "market.one");
    let r = run(&add(&x, [Draft::Observation(Observation { collected_at: at(20), first_known_at: at(20).plus(1), ..fix(&o, 1) })]));
    assert_eq!([21, 32].map(|i| r.cause(i)), [Some("historical_correction"), None]);
    assert!(r.of(21).verdict.finding.evidence.iter().any(|e| e.role == "correction_older_than_history"));
}
#[test]
fn the_highest_revision_counts_also_when_a_lower_one_arrives_after_it() {
    let f = reading(|o, x| {
        let rev = |n, ppm, late| later(scaled(fix(&o, n), ppm), late);
        if x.one(20, 21) { vec![o.clone(), rev(2, 300, 10_000), rev(1, 100, 20_000)] } else { vec![o] }
    });
    let r = run(&with(&["feed.a"], f));
    assert!(r.of(21).last_valid.as_ref().unwrap().last.reading.id.ends_with(".r2"));
}
#[test]
fn a_restatement_does_not_use_repeats_that_came_after_the_decision() {
    let f = reading(|o, x| {
        let copies = if x.provider == "feed.b" && x.one(20, 21) { 4 } else { 0 };
        std::iter::once(o.clone()).chain((1..=copies).map(|k| later(named(&o, &format!(".again{k}")), k * 70_000))).collect()
    });
    let x = with(&FOUR, f);
    let nearly = Observation { collected_at: at(30), first_known_at: at(30).plus(1), ..scaled(fix(&row(&x, "feed.a", 19), 1), 1) };
    let r = run(&add(&x, [Draft::Observation(nearly)]));
    r.has(&["provider_incident/duplicate_delivery"]);
    assert!(r.restatements().count() > 0);
    assert!(r.restatements().all(|e| e.outcome != "changed"));
}
#[test]
fn providers_and_chain_sources_are_capped_and_the_cap_is_reported() {
    let x = dev("quiet");
    let (rows, o) = (live(&x), find(&live(&x), |_| true));
    let many = (0..40).map(|i| Draft::Observation(Observation { id: format!("flood.{i}"), provider: format!("feed.f{i}"), ..o.clone() }));
    assert_eq!(run(&add(&x, many)).refused("too_many_providers"), 40 - (LIMITS.providers as u64 - 4));
    // The flood starts after both real nodes are known. Only live records count.
    let before: Vec<Draft> = x.records.iter().rev().filter(|r| r.known() <= x.start.ms).cloned().collect();
    let (old, new) = (mark(&before, ChainEvent::Head), mark(&rows, ChainEvent::Head));
    let node = |c: &Chain, i, more| Draft::Chain(Chain { id: format!("node.{i}{more}"), source: format!("node.f{i}"), ..c.clone() });
    let nodes = (0..20).flat_map(|i| [node(&old, i, ""), node(&new, i, ".b")]);
    assert_eq!(run(&add(&x, nodes)).refused("too_many_sources"), 20 - (LIMITS.sources as u64 - 2));
}
#[test]
fn calibration_leaves_out_impossible_times_uses_the_newest_revision_and_marks_unclear_lineage() {
    let x = custom(Plan::default());
    let cal = |x: &Scenario| calibrated(x, &json!({}));
    let (base, key) = (cal(&x), "net.synthetic|provider:feed.b");
    assert_eq!(base.upstreams[key].as_deref(), Some("up.two"));
    let first = find(&x.records, |o| o.provider == "feed.b").id;
    let moved = common::on_readings(&x, |o| if o.id == first { Observation { upstream: Some("up.nine".into()), ..o } } else { o });
    assert_eq!(cal(&moved).upstreams[key], None);
    let o = row(&x, "feed.b", -30);
    let readings = |x: &Scenario| cal(x).subjects[SUBJECT].providers["feed.b"].readings;
    let ahead = Observation { id: "obs.future".into(), effective_at: at(500), ..o.clone() };
    assert_eq!(readings(&add(&x, [Draft::Observation(ahead)])), readings(&x));
    let other = Observation { unit: "unit.other".into(), ..fix(&o, 1) };
    assert_eq!(cal(&add(&x, [Draft::Observation(other)])).subjects[SUBJECT].unit, None);
}
#[test]
fn an_abstention_is_a_gap_for_alerts_and_never_a_zero() {
    let words = words(&run(&dev("dark")).events);
    let rows = alert_readings(&words, SUBJECT, Category::ProviderIncident).unwrap();
    let gaps = rows.iter().filter(|r| r.status == Status::Unavailable);
    assert!(gaps.clone().count() > 5 && gaps.clone().all(|r| r.value.is_none()));
    assert!(rows.iter().any(|r| r.value == Some("0")));
}
