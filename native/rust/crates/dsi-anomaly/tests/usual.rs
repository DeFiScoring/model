//! What a calibration takes as usual, on small tapes whose answers can be worked out by hand.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{SUBJECT, at, config, custom, find, mark, named, tick, timed};
use dsi_anomaly::calibrate::{Calibration, NetworkCalibration, ProviderCalibration, Window, calibrate, finality_rhythm};
use dsi_anomaly::config::Config;
use dsi_anomaly::observation::{Block, Chain, ChainEvent, Completeness, Draft, Observation, Time};
use dsi_anomaly::synthetic::{Plan, TICK, text};
use serde_json::{Value, json};
use std::collections::BTreeMap;

/// A window from tick 0 to tick 1,000.
fn learned(rows: impl IntoIterator<Item = Draft>, over: &Value) -> Calibration {
    let rows: Vec<_> = rows.into_iter().map(|r| r.read().expect("a good record")).collect();
    calibrate(&rows, Window { from: at(0), to: at(1_000) }, &config(over)).unwrap()
}
fn subject(rows: Vec<Observation>) -> Calibration {
    learned(rows.into_iter().map(Draft::Observation), &json!({}))
}
fn feed(rows: Vec<Observation>) -> ProviderCalibration {
    subject(rows).subjects[SUBJECT].providers["feed.b"].clone()
}
/// One reading for each level, a tick apart.
fn readings(levels: &[i128]) -> Vec<Observation> {
    let o = find(&custom(Plan::default()).records, |o| o.provider == "feed.b" && o.subject == "market.one");
    let one = |(i, n): (i64, &i128)| {
        let o = Observation { id: format!("obs.{i}"), block: None, value: Some(text(*n, 8)), ..o.clone() };
        timed(o, tick(i), tick(i), tick(i))
    };
    (0..).zip(levels).map(one).collect()
}
/// Chain reports as event, time in seconds and height.
fn network(rows: &[(ChainEvent, i64, i64)], over: &Value) -> NetworkCalibration {
    let c = mark(&custom(Plan::default()).records, ChainEvent::Head);
    let one = |(i, &(event, s, number)): (usize, &(ChainEvent, i64, i64))| {
        let t = Time::at(tick(0) + s * 1_000);
        let block = Block { number, hash: format!("0x{number:064}"), time: t };
        Draft::Chain(Chain { id: format!("c.{i}"), event, block, effective_at: t, collected_at: t, first_known_at: t, ..c.clone() })
    };
    learned(rows.iter().enumerate().map(one), over).networks["net.synthetic"].clone()
}

#[test]
fn three_waits_exactly_at_the_limit_are_not_a_long_tail() {
    // The usual wait is 60 s, and the floor of 180 s goes on top. The longest wait and one more update give 300 s.
    let (mut t, mut marks) = (0, vec![(0, 0)]);
    for (i, wait) in (1..).zip([60_000; 10].into_iter().chain([240_000; 3])) {
        t += wait;
        marks.push((t, i));
    }
    let of = |marks: Vec<(i64, i64)>| {
        let height = marks.clone();
        let at = move |t| height.iter().rev().find(|m| m.0 <= t).map(|m| m.1);
        finality_rhythm(&BTreeMap::from([("node.a".to_owned(), marks)]), at, &Config::default()).unwrap().wait_ms.twice() / 2
    };
    assert_eq!(of(marks.clone()), 300_000);
    for m in marks.iter_mut().rev().take(3).zip([3, 2, 1]) {
        m.0.0 += m.1; // each of the three is one millisecond longer
    }
    assert_eq!(of(marks), 360_002, "half as much again as the longest");
}
#[test]
fn a_chain_at_its_first_block_is_not_behind_itself() {
    use ChainEvent::{Finalized, Head};
    let rows: Vec<_> = (0..12).flat_map(|i| [(Head, 60 * i, i), (Finalized, 60 * i, i)]).collect();
    // One missed update of one block is allowed.
    assert_eq!(network(&rows, &json!({ "finality_missed": 1 })).finality.unwrap().lag.twice(), 2);
}
#[test]
fn the_time_for_a_block_needs_enough_heads_that_take_time() {
    let heads = |n: i64, seconds: i64| network(&(0..n).map(|i| (ChainEvent::Head, seconds * i, 100 + 2 * i)).collect::<Vec<_>>(), &json!({})).block_ms;
    assert_eq!([heads(31, 10), heads(30, 10), heads(31, 0)], [Some(5_000), None, None]);
}
#[test]
fn a_level_at_exactly_a_quarter_of_the_usual_one_needs_no_other_base() {
    let of = |low: i128| subject(readings(&[4_000, 4_000, low, 4_000])).subjects[SUBJECT].least_base.to_string();
    assert_eq!([of(1_000), of(999)], ["0", "40000000000000"], "0.00004 with 18 decimals");
    let c = subject(readings(&[4_000, 4_000, 999, 4_000]));
    assert_eq!(Calibration::read(&serde_json::to_value(&c).unwrap()).unwrap(), c, "the base survives a round trip");
}
#[test]
fn of_two_answers_with_one_revision_the_first_counts() {
    let mut rows = readings(&[4_000]);
    let models = |rows: &[Observation]| feed(rows.to_vec()).models;
    rows[0].model_revision = Some("model.a".into());
    let mut other = named(&rows[0], ".b");
    other.model_revision = Some("model.b".into());
    rows.push(other);
    assert_eq!(models(&rows), ["model.a"]);
}
#[test]
fn a_usual_level_is_that_of_the_last_readings_and_not_of_all() {
    // The level doubles once. Only the next few readings are far from their recent past, so the usual move is the smallest one.
    let levels: Vec<i128> = [4_000; 50].into_iter().chain([8_000; 42]).collect();
    assert_eq!(feed(readings(&levels)).move_ppm, Some(Config::default().move_floor_ppm));
}
#[test]
fn a_cadence_needs_more_readings_than_the_window() {
    let of = |n: usize| feed(readings(&vec![4_000; n])).cadence_ms.map(|c| c.twice() / 2);
    assert_eq!([of(12), of(13)], [None, Some(TICK)]);
}
#[test]
fn the_usual_share_of_an_answer_is_the_middle_one_or_between_the_middle_two() {
    let of = |shares: &[i64]| {
        let mut rows = readings(&vec![4_000; shares.len()]);
        for (o, received) in rows.iter_mut().zip(shares) {
            o.completeness = Some(Completeness { received: *received, expected: 10 });
        }
        feed(rows).complete_ppm
    };
    // One percent of slack is taken off.
    assert_eq!([of(&[10, 8]), of(&[10, 5, 8]), of(&[10, 5, 7, 8]), of(&[9])], [Some(890_000), Some(790_000), Some(740_000), Some(890_000)]);
}
#[test]
fn a_repeat_exactly_one_hold_ago_still_counts() {
    let hold = Config::default().hold_ticks * TICK;
    let of = |apart: i64| {
        let o = readings(&[4_000]).remove(0);
        let again = |id: &str, ms: i64| common::later(named(&o, id), ms);
        feed(vec![o.clone(), again(".b", 1_000), again(".c", 1_000 + apart)]).repeats
    };
    assert_eq!([of(hold), of(hold + 1)], [2, 1]);
}
/// Two feeds with 40 readings each. `feed.c` is `off` from 900,000 units and reads `late` after `feed.b`.
/// Both read every second tick, so the next reading is never the nearer one.
fn pair(off: i128, late: i64) -> Calibration {
    let level = 900_000;
    let slow = |n| (0..).zip(readings(&[n; 40])).map(|(i, o)| timed(o, tick(2 * i), tick(2 * i), tick(2 * i)));
    let b = slow(level);
    let c = slow(level + off).map(|o| {
        let t = o.effective_at.ms + late;
        let o = Observation { id: format!("{}.c", o.id), provider: "feed.c".into(), upstream: Some("up.three".into()), ..o };
        timed(o, t, t, t)
    });
    subject(b.chain(c).collect())
}
#[test]
fn an_offset_is_more_than_one_millionth_and_less_than_half() {
    // Each feed is half of the distance away from the middle.
    let offsets = |off| ["feed.b", "feed.c"].map(|f| pair(off, 0).subjects[SUBJECT].providers[f].offset_ppm);
    assert_eq!([offsets(2), offsets(4)], [[0, 0], [-2, 2]]);
    assert_eq!([offsets(1_799_990), offsets(1_800_000)], [[-499_998, 499_998], [0, 0]]);
}
#[test]
fn two_sources_are_compared_when_they_read_within_half_a_tick() {
    let known = |late| pair(0, late).subjects[SUBJECT].divergence_ppm.is_some();
    assert_eq!([known(TICK / 2), known(TICK / 2 + 1)], [true, false]);
}
#[test]
fn an_offset_must_be_larger_than_its_own_spread() {
    // The middle of the two feeds stays at one hundred million units, so each is exactly `d` parts per million from it.
    let of = |usual: i128| {
        let distances: Vec<i128> = (0..40).map(|i| usual + if i % 2 == 0 { 1 } else { -1 }).collect();
        let side = |sign: i128| readings(&distances.iter().map(|d| 100_000_000 + sign * 100 * d).collect::<Vec<_>>());
        let c = side(1).into_iter().map(|o| Observation { id: format!("{}.c", o.id), provider: "feed.c".into(), upstream: Some("up.three".into()), ..o });
        let rows = side(-1).into_iter().chain(c).map(Draft::Observation);
        let got = learned(rows, &json!({ "k": 5_000 }));
        ["feed.b", "feed.c"].map(|f| got.subjects[SUBJECT].providers[f].offset_ppm)
    };
    // The median deviation is 1, and 5,000 * 1.4826 is 7,413.
    assert_eq!([of(7_413), of(7_414)], [[0, 0], [-7_414, 7_414]]);
}
