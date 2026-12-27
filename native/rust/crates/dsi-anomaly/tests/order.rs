//! Delivery order, repeats, and time: nothing that was not known yet may count.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{at, dev, live, ordered, run};
use dsi_anomaly::observation::Draft;
use dsi_anomaly::parts;
use dsi_anomaly::synthetic::{FAMILIES, between};

const HARD: [&str; 7] = ["corrected_jump", "late_correction", "reorganization", "recovery", "model_revision", "delayed_indexing", "timestamp_error"];

#[test]
fn delivery_order_inside_the_waiting_time_does_not_matter_and_neither_do_repeats() {
    for family in HARD {
        let x = dev(family);
        let (want, rows) = (run(&x).digest, live(&x));
        for seed in ["o1", "o2", "o3"] {
            let mut order: Vec<(i64, &Draft)> = rows.iter().enumerate().map(|(i, r)| (r.known() + between(seed, 0, 110_000, &parts![i]), r)).collect();
            order.sort_by_key(|r| r.0);
            let twice = |(i, (_, r)): (usize, (i64, &Draft))| vec![r.clone(); if i % 5 == 0 { 2 } else { 1 }];
            let order: Vec<Draft> = order.into_iter().enumerate().flat_map(twice).collect();
            let got = ordered(&x, &order, x.end);
            assert_eq!(got.digest, want, "{family} {seed}");
            assert!(got.stats.refused.is_empty() && got.stats.repeats > 0, "{family} {seed}");
        }
    }
}
fn cut(part: usize) {
    for family in FAMILIES.iter().skip(part).step_by(4) {
        let x = dev(family);
        let full = run(&x).events;
        for cut in [25, 33, 41, 60] {
            let until = at(cut);
            let known = common::keep(&x, |r| r.known() <= until.ms);
            let part = ordered(&known, &live(&known), until).events;
            let before: Vec<_> = full.iter().filter(|e| e.known_by().ms <= until.ms).cloned().collect();
            assert!(!before.is_empty());
            assert_eq!(part, before, "{family} at {cut}");
        }
    }
}
#[test]
fn cutting_the_tape_leaves_every_earlier_event_unchanged_part_1() {
    cut(0);
}
#[test]
fn cutting_the_tape_leaves_every_earlier_event_unchanged_part_2() {
    cut(1);
}
#[test]
fn cutting_the_tape_leaves_every_earlier_event_unchanged_part_3() {
    cut(2);
}
#[test]
fn cutting_the_tape_leaves_every_earlier_event_unchanged_part_4() {
    cut(3);
}
