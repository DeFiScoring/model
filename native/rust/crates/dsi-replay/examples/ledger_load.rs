//! Time and memory of the ledger for a generated crawl.
//!
//!     cargo run --release --example ledger_load -- 100000
//!
//! One page of 20 events after another, each with a checkpoint. One page in
//! five arrives twice, and the others arrive with their items in another order.
//! Then the same crawl is cancelled in the middle and goes on from its
//! checkpoint, and has to end in the same state.
#![allow(clippy::expect_used, clippy::float_arithmetic, clippy::cast_precision_loss, clippy::cast_possible_truncation, clippy::cast_sign_loss)] // a measurement
use dsi_replay::evidence::to_text;
use dsi_replay::ledger::{Batch, Ledger};
use dsi_replay::prng::Prng;
use serde_json::{Value, json};
use std::time::{Duration, Instant};

const START: i64 = 1_769_904_000_000; // 2026-02-01T00:00:00Z

fn page(p: usize) -> Vec<Value> {
    let one = |i: usize| {
        json!({"source_id": "s1", "partition": "p1", "subject_id": format!("s{}", (p * 20 + i) % 50), "event_id": format!("e{p}-{i}"),
            "observed_at": "2026-01-02T00:00:00Z", "source_revision": 1, "status": "observed", "value": "1", "licence": "ok",
            "owner": "synthetic", "upstream_group": "g1", "raw_digest": "0".repeat(64)})
    };
    (0..20).map(one).collect()
}
/// Highest resident memory so far. Linux only, null elsewhere.
fn peak_mb() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    let line = status.lines().find(|l| l.starts_with("VmHWM:"))?;
    Some(line.split_whitespace().nth(1)?.parse::<u64>().ok()? / 1024)
}
fn us(d: Duration) -> f64 {
    (d.as_secs_f64() * 1e9).round() / 1e3
}

/// Delivers the pages from the checkpoint up to `to`.
fn crawl(l: &mut Ledger, to: usize, times: &mut Vec<Duration>) {
    let from = l.checkpoint("s").and_then(Value::as_u64).map_or(0, |n| usize::try_from(n).expect("small"));
    for p in from..to {
        let mut items = page(p);
        Prng::new(p as u64).shuffle(&mut items);
        let (id, at) = (format!("page-{p}"), to_text(START + 1000 * p as i64));
        let batch = Batch { attempt_id: &id, known_at: &at, items: &items, checkpoint: Some(("s", json!(p + 1))), interrupt_after: None };
        let clock = Instant::now();
        l.deliver(&batch).expect("a good page");
        if p % 5 == 0 {
            l.deliver(&batch).expect("a repeat");
        }
        times.push(clock.elapsed());
    }
}

fn main() {
    let events = std::env::args().nth(1).and_then(|a| a.parse::<usize>().ok()).unwrap_or(4000);
    let (pages, mut times, mut l) = (events / 20, vec![], Ledger::new(600, &["ok"]));
    crawl(&mut l, pages, &mut times);
    let total: Duration = times.iter().sum();
    times.sort_unstable();
    let at = |p: f64| us(times[((times.len() as f64 * p) as usize).min(times.len() - 1)]);

    let mut again = Ledger::new(600, &["ok"]);
    crawl(&mut again, pages / 2, &mut vec![]);
    crawl(&mut again, pages, &mut vec![]);
    let digest = l.economic_digest().expect("safe integers");
    assert_eq!((again.economic_digest().expect("safe integers"), again.counts()), (digest.clone(), l.counts()), "a cancelled crawl ends in the same state");

    let as_of = to_text(START + 1000 * pages as i64);
    let clock = Instant::now();
    let reading = l.read("s1", "p1", "s7", &as_of).expect("a good question");
    let read = us(clock.elapsed());
    println!(
        "{}",
        json!({"events": events, "rows": l.counts().0, "events_per_second": (events as f64 / total.as_secs_f64()).round(), "page_of_20_us": {"p50": at(0.5), "p95": at(0.95), "max": at(1.0)},
            "one_read_us": read, "read_status": reading.to_value()["status"], "peak_mb": peak_mb(), "economic_digest": digest})
    );
}
