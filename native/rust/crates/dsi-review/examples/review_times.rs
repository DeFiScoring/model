//! Times of a whole verification in the real jail, and of the static checks.
//! `cargo run --release --features jail-tests --example review_times -p dsi-review`
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
#[path = "../tests/common/mod.rs"]
mod common;
use common::jail::{setup, temporary};
use common::{FIX, Stub, World, file, good};
use dsi_isolation::leased::Who;
use dsi_isolation::runner::{Runner, system_clock};
use std::time::Instant;

fn spread(name: &str, n: usize, mut f: impl FnMut()) {
    let mut t: Vec<f64> = (0..n)
        .map(|_| {
            let begin = Instant::now();
            f();
            begin.elapsed().as_secs_f64() * 1000.0
        })
        .collect();
    t.sort_by(f64::total_cmp);
    println!("{name}: p50 {:.0} p95 {:.0} max {:.0} ms (n={n})", t[n / 2], t[n * 95 / 100], t[n - 1]);
}
fn main() {
    let dir = temporary();
    let r = Runner::prepare(setup(&dir.path().join("state"))).unwrap();
    let w = World::at(system_clock()());
    for files in [1, 5] {
        let more = (1..files).map(|i| file(&format!("src/more-{i}.sh"), "x=1\n"));
        let c = w.candidate(more.chain([file("src/clamp.sh", FIX)]).collect());
        let job = |who: &Who| {
            let mut j = w.job(&c);
            j.who = Some(who.clone());
            j
        };
        // A session has a budget, so each series gets its own.
        let (real, stub) = (w.who("agent-b"), w.who("agent-b"));
        spread(&format!("{files} files, six real runs"), 40, || assert_eq!(job(&real).run(&r).unwrap().receipt()["result"], "passed"));
        spread(&format!("{files} files, without the runs"), 40, || assert_eq!(job(&stub).run(&Stub::new(good)).unwrap().receipt()["result"], "passed"));
    }
    let status = std::fs::read_to_string("/proc/self/status").unwrap();
    println!("{}", status.lines().find(|l| l.starts_with("VmHWM")).unwrap());
}
