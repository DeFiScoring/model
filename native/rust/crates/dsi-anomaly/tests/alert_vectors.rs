//! The file that the Python tests of the alert timeline, the delivery and the reads at a past time take from here.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
#[path = "../examples/alert_readings.rs"]
mod alert_readings;

#[test]
fn the_shared_alert_readings_are_what_the_classifier_gives() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/domain/monitoring/vectors/alerts.v1.jsonl");
    let (file, now) = (std::fs::read_to_string(path).unwrap(), alert_readings::document().unwrap());
    let changed = file.lines().zip(now.lines()).position(|(a, b)| a != b);
    assert!(file == now, "line {changed:?} changed. The tests of #125 read this file too");
}
