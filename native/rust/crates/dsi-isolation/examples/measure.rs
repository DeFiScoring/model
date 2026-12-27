//! Times of jobs in the jail. `cargo run --release --features jail-tests --example measure -p dsi-isolation`
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
#[path = "../tests/common/mod.rs"]
mod common;
use common::{Repo, clean, setup, temporary};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{RunOptions, Runner};
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::time::{Duration, Instant};

fn spread(mut t: Vec<f64>) -> String {
    t.sort_by(f64::total_cmp);
    format!("p50 {:.0} p95 {:.0} max {:.0} ms (n={})", t[t.len() / 2], t[t.len() * 95 / 100], t[t.len() - 1], t.len())
}
fn ms(from: Instant) -> f64 {
    from.elapsed().as_secs_f64() * 1000.0
}
fn main() {
    let dir = temporary();
    let state = dir.path().join("state");
    let begin = Instant::now();
    let r = Runner::prepare(setup(&state)).unwrap();
    println!("prepare and probe {:.0} ms", ms(begin));
    let repo = Repo::new(&[&[("a.txt", Some("a"))]]);
    let begin = || (Instant::now(), r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap());
    let whole = || {
        let (t, mut ws) = begin();
        assert!(r.run(&mut ws, &["/usr/bin/true"], &RunOptions::default()).unwrap().ok());
        r.destroy(ws).unwrap();
        ms(t)
    };
    for load in [1, 4, 8] {
        let t = Instant::now();
        let all: Vec<f64> = std::thread::scope(|s| {
            let jobs: Vec<_> = (0..load).map(|_| s.spawn(|| (0..40).map(|_| whole()).collect::<Vec<_>>())).collect();
            jobs.into_iter().flat_map(|j| j.join().unwrap()).collect()
        });
        println!("{load} at once, workspace, run and removal: {:.0} per second, {}", all.len() as f64 / t.elapsed().as_secs_f64(), spread(all));
    }
    let many = ["/bin/sh", "-c", "for i in 1 2 3 4 5 6 7 8 9 10; do sleep 60 & done; while :; do :; done"];
    let cancelled = (0..20).map(|_| {
        let (_, mut ws) = begin();
        let (stop, at) = (AtomicBool::new(false), std::sync::Mutex::new(Instant::now()));
        std::thread::scope(|s| {
            s.spawn(|| {
                std::thread::sleep(Duration::from_millis(150));
                *at.lock().unwrap() = Instant::now();
                stop.store(true, SeqCst);
            });
            r.run(&mut ws, &many, &RunOptions { cancel: Some(&stop), ..RunOptions::default() }).unwrap();
        });
        let at = *at.lock().unwrap();
        ms(at)
    });
    println!("from a cancellation until all 12 processes are gone: {}", spread(cancelled.collect()));
    let limited = (0..20).map(|_| {
        let (_, mut ws) = begin();
        let limits = Limits { wall_ms: 200, ..Limits::default() };
        let o = r.run(&mut ws, &many, &RunOptions { limits, ..RunOptions::default() }).unwrap();
        o.usage.unwrap().wall_ms as f64 - 200.0
    });
    println!("beyond a wall limit of 200 ms: {}", spread(limited.collect()));
    println!("clean {}", clean(&r));
    let status = std::fs::read_to_string("/proc/self/status").unwrap();
    println!("{}", status.lines().find(|l| l.starts_with("VmHWM")).unwrap());
}
