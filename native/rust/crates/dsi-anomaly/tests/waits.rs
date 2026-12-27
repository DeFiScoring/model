//! Limits for sources and chains that do not keep a steady pace, and for final blocks that do not move.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::finality::{CHAIN_SLOWS, KINDS, MARKS_MISSING, MERGE, RHYTHMS, Rhythm, finality_scenario, lasting, named};
use common::{START, SUBJECT, calibrated, custom, reading, seeded};
use dsi_anomaly::calibrate::{self, finality_rhythm};
use dsi_anomaly::classify::Category;
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::{Score, run_scenario, said, score};
use dsi_anomaly::robust::Half;
use dsi_anomaly::state::LIMITS;
use dsi_anomaly::synthetic::{Plan, Scenario, TICK};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

/// `feed.b` with the given silent stretches in a calibration of 240 ticks.
fn silence(holes: &'static [(i64, i64)]) -> i64 {
    let f = reading(|o, x| if x.provider == "feed.b" && holes.iter().any(|h| x.during(h.0, h.1)) { vec![] } else { vec![o] });
    let x = custom(Plan { calibration: 240, reading: f, ..Plan::default() });
    calibrated(&x, &json!({})).subjects[SUBJECT].providers["feed.b"].silence_ms.expect("enough readings")
}
#[test]
fn one_or_two_outages_in_the_calibration_window_do_not_teach_the_classifier_to_accept_outages() {
    let steady = silence(&[]);
    assert!(steady * 10 < 41 * TICK);
    for got in [silence(&[(-200, -170)]), silence(&[(-200, -170), (-100, -80)])] {
        assert!((got - steady).abs() < TICK);
    }
    let often = silence(&[(-200, -190), (-160, -152), (-100, -80)]);
    assert!(often > 30 * TICK && often < 33 * TICK, "three long waits are a pattern: half as much again as the longest");
}
#[test]
fn how_far_behind_is_too_far_depends_on_the_pace_of_the_chain() {
    let lag = |family| calibrated(&seeded(family, "w"), &json!({})).subjects.values().next().unwrap().providers["feed.b"].block_lag.unwrap();
    assert!(lag("slow_blocks_old_answer") <= 2 && lag("quiet") >= 10);
}
fn scored(x: &Scenario, over: &Value) -> (Score, BTreeSet<String>) {
    let r = run_scenario(x, &Config::read(over).unwrap()).unwrap();
    let verdicts = r.events.iter().filter_map(|e| e.verdict()).map(|v| &v.verdict.finding);
    let causes = verdicts.filter(|f| f.category != Category::Quiet).map(common::kind).collect();
    (score(x, &said(&r.events), r.tick_ms), causes)
}
#[test]
fn random_waits_raise_few_false_alarms_and_a_real_outage_is_still_found() {
    let (mut quiet, mut found, mut n) = ([0; 3], 0, 0);
    for seed in ["w1", "w2", "w3", "w4"] {
        for family in ["irregular_blocks", "irregular_source", "irregular_source_stops"] {
            let (s, _) = scored(&seeded(family, seed), &json!({}));
            (0..3).for_each(|i| quiet[i] += s.quiet[i]);
            n += s.labels.len();
            found += s.labels.iter().filter(|l| l.detected).count();
        }
    }
    assert!(n > 0 && found == n);
    assert!(quiet[1] * 100 < 6 * quiet[0], "{quiet:?}");
}

/// One node, asked every minute. `moves` lists the minutes at which its final block goes up by `size`. The head grows by `pace` a minute.
struct Node {
    minutes: i64,
    size: i64,
    pace: i64,
    lag: i64,
}
const NODE: Node = Node { minutes: 100, size: 10, pace: 10, lag: 20 };
type Marks = BTreeMap<String, Vec<(i64, i64)>>;
impl Node {
    fn marks(&self, moves: &[i64]) -> Marks {
        let mut n = 1_000;
        let one = |i: i64| {
            n += if moves.contains(&i) { self.size } else { 0 };
            (i * TICK, n)
        };
        [("x".to_owned(), (0..self.minutes).map(one).collect())].into()
    }
    fn rhythm(&self, moves: &[i64]) -> Option<calibrate::Rhythm> {
        finality_rhythm(&self.marks(moves), |t| Some(1_000 + self.lag + t / TICK * self.pace), &Config::default())
    }
}
fn rhythm(moves: &[i64]) -> calibrate::Rhythm {
    NODE.rhythm(moves).expect("a rhythm")
}
fn every(k: i64, n: i64) -> Vec<i64> {
    (1..n).filter(|i| i % k == 0).collect()
}
fn without(rows: Vec<i64>, hole: std::ops::RangeInclusive<i64>) -> Vec<i64> {
    rows.into_iter().filter(|i| !hole.contains(i)).collect()
}
const fn min(n: i64) -> Half {
    Half::whole(n * TICK)
}
#[test]
fn the_limit_counts_missing_updates_of_the_chain_itself_and_never_less_than_the_stall_floor() {
    let slow = rhythm(&every(10, 100));
    assert_eq!((slow.step_ms, slow.wait_ms, slow.updates, slow.sure), (min(10), min(30), 9, true));
    let quick = rhythm(&every(1, 100));
    assert_eq!(quick.wait_ms, min(4), "one minute, and the floor of three");
    assert_eq!(quick.lag, Half::whole(20 + 20), "usual distance and two updates of ten blocks");
    let big = Node { size: 4_000, pace: 400, lag: 9_000, ..NODE }.rhythm(&every(10, 100)).unwrap();
    assert_eq!(big.wait_ms, slow.wait_ms, "the same rhythm on a chain with forty times as many blocks");
}
#[test]
fn few_updates_support_an_abstention_and_fewer_support_nothing() {
    let r = rhythm(&every(12, 97));
    assert_eq!((r.updates, r.sure), (8, true));
    assert!(!rhythm(&every(12, 96)).sure && !rhythm(&[20, 40, 60]).sure);
    assert!(NODE.rhythm(&[20, 40]).is_none() && NODE.rhythm(&[]).is_none());
    assert!(finality_rhythm(&BTreeMap::new(), |_| Some(1), &Config::default()).is_none());
    // Without a head nobody can say how far behind it is.
    assert!(finality_rhythm(&NODE.marks(&every(10, 100)), |_| None, &Config::default()).is_none());
}
#[test]
fn one_long_wait_in_the_calibration_window_does_not_teach_the_classifier_to_accept_stalls_and_three_do() {
    let holes = |from: &[i64]| from.iter().fold(every(2, 100), |rows, f| without(rows, f + 1..=f + 19));
    assert_eq!(rhythm(&holes(&[10])).wait_ms, rhythm(&holes(&[])).wait_ms);
    assert_eq!(rhythm(&holes(&[10, 40, 70])).wait_ms, min(30), "half as much again as the longest");
}
#[test]
fn a_wait_near_the_usual_limit_is_the_tail_of_the_rhythm_and_a_longer_one_is_a_fault() {
    let hole = |hole| rhythm(&without(every(1, 100), hole)).wait_ms;
    assert_eq!(hole(50..=53), min(6), "five minutes were seen, and one update more is allowed");
    assert_eq!(hole(50..=54), min(7), "six minutes are exactly half above the limit of four, and belong to the tail");
    assert_eq!(hole(50..=55), min(4), "seven minutes are more than half above the limit");
}
#[test]
fn two_nodes_count_as_one_chain_so_the_number_of_updates_is_not_a_sum() {
    let mut marks = NODE.marks(&every(20, 100));
    marks.insert("y".into(), marks["x"].clone());
    assert_eq!(finality_rhythm(&marks, |t| Some(1_020 + t / TICK * 10), &Config::default()).unwrap().updates, 4);
}

fn result(r: Rhythm, kind: &str) -> (Score, BTreeSet<String>) {
    scored(&finality_scenario(r, kind, "test-1"), &json!({}))
}
fn set(names: &[&str]) -> BTreeSet<String> {
    names.iter().map(|s| (*s).to_owned()).collect()
}
const STALL: &str = "chain_incident/finality_stall";
const ONE_SOURCE: &str = "insufficient_evidence/finality_seen_by_one_source";
const NO_RHYTHM: &str = "insufficient_evidence/finality_rhythm_not_established";
#[test]
fn for_each_rhythm_a_stall_is_found_or_withheld_and_ordinary_gaps_are_quiet() {
    assert_eq!(KINDS.len(), 8);
    for r in RHYTHMS {
        let (stall, causes) = result(r, "stall");
        let l = &stall.labels[0];
        if r.name == "few_updates" {
            assert!(!l.detected && l.abstained > 0);
            assert_eq!(causes, set(&[NO_RHYTHM]));
        } else {
            assert_eq!(causes, set(&[STALL]), "{}", r.name);
            let limit = 4.max(-(-3 * r.step).div_euclid(TICK)) + 2;
            assert!(l.detected && l.latency_ticks.unwrap() <= limit, "{} {l:?}", r.name);
        }
        if r.name == "irregular_votes" {
            continue; // the next test
        }
        for kind in ["quiet", "one_update_missing", "two_updates_missing", "one_node_stuck"] {
            let (s, _) = result(r, kind);
            let allowed = if kind == "two_updates_missing" && r.late > 0 { 2 } else { 0 };
            assert!(s.quiet[1] <= allowed && s.quiet[2] == 0, "{} {kind} {:?}", r.name, s.quiet);
        }
    }
}
#[test]
fn irregular_updates_still_raise_a_rare_false_alarm_which_is_a_known_limit() {
    let (mut ticks, mut alarmed) = (0, 0);
    for i in 0..12 {
        let (s, _) = scored(&finality_scenario(named("irregular_votes"), "quiet", &format!("limit-{i}")), &json!({}));
        ticks += s.quiet[0];
        alarmed += s.quiet[1];
    }
    assert!(alarmed * 100 < ticks, "{alarmed}/{ticks}");
}
#[test]
fn finality_at_half_speed_is_found_and_a_halt_takes_over_from_a_stall() {
    let (half, causes) = result(named("fixed_depth"), "half_speed");
    assert!(half.labels[0].detected);
    assert_eq!(causes, set(&[STALL]));
    assert_eq!(result(named("fixed_depth"), "stall_then_halt").1, set(&["chain_incident/chain_halt", STALL]));
}
#[test]
fn a_wider_allowance_finds_the_same_stall_later() {
    let after = |name, over: Value| scored(&finality_scenario(named(name), "stall", "test-1"), &over).0.labels[0].latency_ticks.unwrap();
    assert!(after("fixed_depth", json!({ "finality_missed": 2 })) < after("fixed_depth", json!({ "finality_missed": 5 })));
    assert_eq!([after("fixed_depth", json!({})), after("certificates", json!({}))], [4, 4], "the limits are exact");
}
#[test]
fn a_stall_that_one_lineage_alone_reports_is_withheld_and_ends_when_finality_moves_again() {
    for name in ["epochs", "certificates", "fixed_depth", "slow_blocks"] {
        let (s, causes) = result(named(name), "nodes_share_upstream");
        assert!(s.quiet[1] == 0 && s.quiet[2] > 0, "{name}");
        assert_eq!(causes, set(&[ONE_SOURCE]), "{name}");
    }
    assert_eq!(result(named("few_updates"), "nodes_share_upstream").1, set(&[NO_RHYTHM]));
}
#[test]
fn two_nodes_that_now_share_an_upstream_are_one_witness_whatever_they_were_during_calibration() {
    for name in ["epochs", "certificates", "slow_blocks"] {
        for kind in MERGE {
            let (s, causes) = result(named(name), kind);
            assert_eq!((s.quiet[1], causes), (0, set(&[ONE_SOURCE])), "{name} {kind}");
        }
    }
}
#[test]
fn a_chain_that_slows_down_while_finality_keeps_pace_has_no_finality_stall() {
    for name in ["epochs", "rollup_on_epochs", "certificates", "few_updates"] {
        let (_, causes) = result(named(name), CHAIN_SLOWS);
        assert!(!causes.iter().any(|c| c.contains("finality")), "{name}: {causes:?}");
    }
}
#[test]
fn finality_that_nobody_reports_for_a_while_is_not_a_stall() {
    for r in RHYTHMS {
        for seed in ["test-1", "b", "c"] {
            let quiet = |kind| scored(&finality_scenario(r, kind, seed), &json!({})).0.quiet;
            let missing = quiet(MARKS_MISSING);
            assert!(missing[1] <= quiet("quiet")[1] && missing[2] == 0, "{} {seed}", r.name);
        }
    }
}
#[test]
fn a_stall_is_still_reported_when_it_outlasts_the_stored_head_history() {
    let x = lasting(named("certificates"), "stall", "test-1", LIMITS.heads as i64 + 60);
    let r = run_scenario(&x, &Config::default()).unwrap();
    let causes: Vec<_> = r.events.iter().filter_map(|e| e.verdict()).map(|v| v.verdict.finding.cause).collect();
    let last = &causes[causes.len() - 20..causes.len() - 1]; // the last tick is the recovery
    assert!(last.iter().all(|c| *c == Some("finality_stall")), "{last:?}");
    assert_eq!(x.start, START);
}
