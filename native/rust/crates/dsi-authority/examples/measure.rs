//! Times of the authority at several sizes of the audit, and under load. Synthetic data in a temporary folder.
//! `cargo run --release --example measure -p dsi-authority`
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
#[path = "../tests/common/mod.rs"]
mod common;
use common::{ANALYST, H, all_tools, usage};
use dsi_authority::broker::{Approvals, Broker};
use dsi_authority::ledger::Act;
use dsi_authority::store::{ANCHOR_FILE, Authority, NORMAL, system_clock};
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use serde_json::{Value, json};
use std::time::{Duration, Instant};

/// p50, p95 and the largest, in milliseconds.
fn spread(mut t: Vec<Duration>) -> String {
    t.sort_unstable();
    let ms = |i: usize| t[i.min(t.len() - 1)].as_secs_f64() * 1000.0;
    format!("p50 {:.2} p95 {:.2} max {:.2} ms (n={})", ms(t.len() / 2), ms(t.len() * 95 / 100), ms(t.len() - 1), t.len())
}
fn timed(n: usize, mut f: impl FnMut()) -> String {
    let one = |_| {
        let t = Instant::now();
        f();
        t.elapsed()
    };
    spread((0..n).map(one).collect())
}
/// Each request frees what it had reserved, so the limits of the session last.
fn flow(b: &Broker, r: &Value) {
    let g = b.authorize(r).0.value.unwrap().grant_id;
    assert!(b.redeem(&g, r).allowed() && b.check(&g).is_none());
    assert!(b.settle(&g, &usage(0, 0, 0, 0)).allowed());
}

fn scoped_decisions(operations: &[(&str, &str, &str)]) {
    let w = common::W::new();
    let anchor = rusqlite::Connection::open_with_flags(w.dirs.anchor.join(ANCHOR_FILE), rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY).unwrap();
    let count = || anchor.query_row("SELECT count(*) FROM operations", [], |row| row.get::<_, i64>(0)).unwrap();
    let before = count();
    for &(operation, audience, purpose) in operations {
        let requests: Vec<_> = (0..12)
            .map(|i| {
                let subject = common::d(&format!("{operation}.{i}"));
                let r = dsi_policy::decision::Request {
                    operation: operation.into(),
                    audience: audience.into(),
                    purpose: purpose.into(),
                    input_digest: subject.clone(),
                    subject_digest: subject,
                    patch_digest: None,
                    ..common::request()
                };
                let e = w.approve(&r);
                (r, e)
            })
            .collect();
        let timings = requests.iter().map(|(r, e)| {
            let mut effect = common::act(|act: &Act| {
                act.confirm()?;
                Ok(json!({"synthetic": true}))
            });
            effect.asks = true;
            let t = Instant::now();
            assert_eq!(w.run(e, r, &mut effect), "done");
            t.elapsed()
        });
        println!("{operation}: {}", spread(timings.collect()));
        if operation == "dataset_use" {
            let l = w.ledger();
            let r = &requests[0].0;
            println!("  standing: {}", timed(100, || assert_eq!(l.standing(Some(r)), None)));
        }
    }
    assert_eq!(count() - before, 12 * operations.len() as i64);
    println!("completed operations: {before} -> {}", count());
}

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("models") => return scoped_decisions(&[("model_admit", "models", "local_trial"), ("model_qualify", "models", "specialist_qualification")]),
        Some("dataset") => return scoped_decisions(&[("dataset_use", "datasets", "dataset_research")]),
        _ => {}
    }
    let now = system_clock()().unwrap();
    let h = H::at(now);
    let b = h.broker();
    let r = h.read(&h.session(ANALYST));
    let mut rows = 0;
    for size in [100, 1_000, 10_000, 100_000] {
        h.a().tx(NORMAL, |_, _| (rows..size).try_for_each(|_| h.a().audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" })).map(|_| ()))).unwrap();
        rows = size;
        let mut grants = vec![];
        println!("{size} entries: authorize {}", timed(200, || grants.push(b.authorize(&r).0.value.unwrap().grant_id)));
        let g = &grants[0];
        assert!(b.redeem(g, &r).allowed());
        println!("  check {}", timed(200, || assert!(b.check(g).is_none())));
        println!("  open {}", timed(50, || drop(h.open())));
        println!("  full audit check {}", timed(if size > 50_000 { 5 } else { 20 }, || assert!(h.whole())));
        // Reservations stay until they are settled.
        for g in &grants {
            assert!(b.settle(g, &usage(0, 0, 0, 0)).allowed());
        }
    }
    for load in [4, 8] {
        // The other connections use the real clock, and time never runs backwards.
        h.clock.set(system_clock()().unwrap());
        let begin = Instant::now();
        let all: Vec<Duration> = std::thread::scope(|s| {
            let jobs: Vec<_> = (0..load)
                .map(|i| {
                    let actor = ["agent-a", "agent-b"][i % 2];
                    let r = common::with(h.read(&h.session_of(actor, ANALYST, &format!("task-{load}-{i}"))), json!({ "permission.actor.id": actor }));
                    let (h, a) = (&h.principals, Authority::open(&h.dirs, system_clock()).unwrap());
                    s.spawn(move || {
                        let b = Broker::new(&a, Principals::from_value(h).unwrap(), all_tools(), Policy::shipped(), Approvals::SignedDecision);
                        let (begin, mut t) = (Instant::now(), vec![]);
                        while begin.elapsed() < Duration::from_secs(4) {
                            let one = Instant::now();
                            flow(&b, &r);
                            t.push(one.elapsed());
                        }
                        t
                    })
                })
                .collect();
            jobs.into_iter().flat_map(|j| j.join().unwrap()).collect()
        });
        let rate = all.len() as f64 / begin.elapsed().as_secs_f64();
        println!("{load} writers at once, whole flow of four calls: {rate:.0}/s, {}", spread(all));
    }
    h.clock.set(system_clock()().unwrap());
    let t = Instant::now();
    b.halt("owner-1", "measure").unwrap();
    println!("halt {:.2} ms, whole {}", t.elapsed().as_secs_f64() * 1000.0, h.whole());
    let peak = std::fs::read_to_string("/proc/self/status").unwrap();
    println!("{}", peak.lines().find(|l| l.starts_with("VmHWM")).unwrap());
}
