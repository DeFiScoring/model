//! What only several processes or connections can show: ports of the concurrent
//! tests of `test/capabilities` and `test/authority`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
mod common;
use common::*;
use dsi_authority::ledger::State;
use dsi_authority::store::NORMAL;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdout, Command, Stdio};
use std::sync::{Arc, Barrier};
use std::thread;
use std::time::{Duration, Instant};

fn now() -> i64 {
    dsi_authority::store::system_clock()().unwrap()
}
struct Other {
    child: Child,
    out: BufReader<ChildStdout>,
}
impl Drop for Other {
    // The files go away after the test, so the process has to be gone before that.
    fn drop(&mut self) {
        self.kill();
    }
}
impl Other {
    fn line(&mut self) -> String {
        let mut s = String::new();
        self.out.read_line(&mut s).unwrap();
        s.trim().to_owned()
    }
    fn kill(&mut self) {
        let _ = self.child.kill();
        self.child.wait().unwrap();
    }
    /// Its last words, once it has ended by itself.
    fn end(mut self) -> String {
        let mut s = String::new();
        self.out.read_to_string(&mut s).unwrap();
        assert!(self.child.wait().unwrap().success());
        s.trim().to_owned()
    }
}
/// Another process with the same authority.
fn other(s: &State0, job: Value) -> Other {
    let exe = std::env::current_exe().unwrap();
    let worker = exe.parent().unwrap().parent().unwrap().join("examples/worker");
    let file = s.path(&format!("job-{:x}", new_key().to_bytes()[..8].iter().fold(0u64, |n, b| n << 8 | u64::from(*b))));
    let own = json!({ "dir": s.dirs.dir, "anchor": s.dirs.anchor });
    std::fs::write(&file, with(own, job).to_string()).unwrap();
    let mut child = Command::new(worker).arg(file).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
    let out = BufReader::new(child.stdout.take().unwrap());
    Other { child, out }
}

#[test]
fn separate_processes_one_lease_winner_and_a_halt_reaches_the_other_process() {
    let h = H::at(now());
    let sessions = ["agent-a", "agent-b"].map(|a| h.session_of(a, WRITER, "task-1").session);
    let (_, _, g) = h.running(); // agent-a also holds a running grant
    let who = &h.principals;
    let race: Vec<_> = (0..6).map(|i| other(&h, json!({ "do": "lease", "session": sessions[i % 2], "principals": who }))).collect();
    let mut codes: Vec<_> = race.into_iter().map(Other::end).collect();
    codes.sort();
    assert_eq!(codes, [&["allowed"][..], &["lease_not_current"; 5]].concat());
    let watcher = other(&h, json!({ "do": "watch", "grant": g, "principals": who }));
    thread::sleep(Duration::from_millis(200));
    other(&h, json!({ "do": "halt", "principals": who })).end();
    assert_eq!(watcher.end(), "halted");
}

#[test]
fn writes_of_another_process_never_look_like_a_withdrawal_a_rollback_or_a_broken_audit() {
    let h = H::at(now());
    let (_, _, g) = h.running();
    let mut w = other(&h, json!({ "do": "write", "ms": 3 }));
    w.line();
    let (before, begin, b) = (h.a().meta().unwrap().generation, Instant::now(), h.broker());
    let mut i = 0;
    while begin.elapsed() < Duration::from_secs(3) {
        assert_eq!(b.check(&g), None);
        if i % 10 == 0 {
            assert!(h.whole());
            h.open();
        }
        i += 1;
    }
    assert!(h.a().meta().unwrap().generation > before + 10, "the other process did write");
}

#[test]
fn a_stop_refuses_at_once_while_another_process_holds_the_lock() {
    let h = H::at(now());
    let (_, r, g) = h.running();
    // Holds the write lock for longer than this test waits for a refusal.
    let mut holder = other(&h, json!({ "do": "hold", "ms": 2000 }));
    assert_eq!(holder.line(), "locked");
    let begin = Instant::now();
    h.a().announce_stop().unwrap();
    assert_eq!((h.broker().check(&g), h.ask(&r)), (Some("halted"), "halted"));
    assert!(begin.elapsed() < Duration::from_secs(1), "refused without waiting for the lock");
    h.halt();
    assert!(begin.elapsed() > Duration::from_secs(1), "the durable halt did have to wait");
    assert_eq!(h.state(), (true, false));
}

#[test]
fn a_request_that_already_waits_for_the_lock_is_refused_when_it_gets_it() {
    let h = H::at(now());
    let (_, r, _) = h.running();
    let mut holder = other(&h, json!({ "do": "hold", "ms": 1000, "stop": true }));
    assert_eq!(holder.line(), "locked");
    assert!(!h.a().stopping(), "the request starts before the stop");
    assert_eq!(h.ask(&r), "halted");
}

#[test]
fn a_held_lock_is_not_reported_as_damage() {
    let h = H::new();
    let db = h.db();
    db.execute_batch("BEGIN EXCLUSIVE").unwrap();
    assert_eq!(h.try_open().err().unwrap().code(), "authority_busy");
}

#[test]
fn a_process_killed_at_any_moment_leaves_a_whole_state() {
    let h = H::at(now());
    let mut last = 0;
    for i in 0..12 {
        let mut p = other(&h, json!({ "do": "write", "ms": 0 }));
        // It has written once: a slow machine or the ticket of the one before can delay its first write.
        assert_eq!(p.line(), "wrote");
        thread::sleep(Duration::from_millis(20 + i * 7));
        p.kill();
        let a = h.open();
        let (m, f) = (a.meta().unwrap(), a.floor().unwrap());
        assert!(a.verify_audit().unwrap().ok());
        assert_eq!((m.epoch, m.generation), (f.epoch, f.generation));
        assert_eq!(f.audit_seq % 2, 0, "both entries of a transaction or none");
        assert!(f.audit_seq > last, "it did write");
        last = f.audit_seq;
    }
}

#[test]
fn processes_that_write_without_a_pause_all_get_their_turn() {
    let h = common::State0::on(&common::fast_disk(), now());
    let mut ps: Vec<_> = (0..4).map(|_| other(&h, json!({ "do": "rush", "ms": 1500 }))).collect();
    for p in &mut ps {
        assert_eq!(p.line(), "ready");
    }
    for p in &mut ps {
        p.child.stdin.as_mut().unwrap().write_all(b"go\n").unwrap();
    }
    let out: Vec<String> = ps.into_iter().map(Other::end).collect();
    let n: Vec<u32> = out.iter().map(|o| o.split(' ').next().unwrap().parse().unwrap()).collect();
    let (min, max) = (*n.iter().min().unwrap(), *n.iter().max().unwrap());
    assert!(min > 5 && min * 4 > max, "{out:?}");
    assert!(h.whole());
}

#[test]
fn several_processes_take_the_same_refusals_over_and_each_is_recorded_once() {
    let h = H::at(now());
    h.a().announce_stop().unwrap();
    let n = 300;
    let mut ps: Vec<_> = (0..2).map(|_| other(&h, json!({ "do": "refused", "n": n, "principals": h.principals }))).collect();
    ps.extend((0..3).map(|_| other(&h, json!({ "do": "record", "n": 60 }))));
    for p in ps {
        p.end();
    }
    h.a().record_refusals().unwrap();
    assert_eq!(h.events("stop.refused").len(), 2 * n);
    let entries: u64 = h.events("stop.refusals").iter().map(|e| e["entries"].as_u64().unwrap() + e["only_counted"].as_u64().unwrap()).sum();
    assert_eq!(entries, 2 * n as u64);
    assert!(h.whole());
}

#[test]
fn a_hundred_simultaneous_duplicates_have_exactly_one_recorded_effect() {
    let w = W::new();
    let (r, e) = (request(), w.approve(&request()));
    let gate = Arc::new(Barrier::new(100));
    let log = w.path("effects.log");
    let (counts, mut timings) = thread::scope(|s| {
        let jobs: Vec<_> = (0..100)
            .map(|_| {
                let (r, e, log, gate, trust) = (&r, &e, &log, Arc::clone(&gate), w.trust());
                let (dirs, clock) = (&w.dirs, w.clock.clock());
                s.spawn(move || {
                    let a = dsi_authority::store::Authority::open(dirs, clock).unwrap();
                    let l = dsi_authority::ledger::Ledger::open(&a, trust).unwrap();
                    // The effect is a real append, counted outside the ledger.
                    let mut x = act(|_| {
                        let mut f = std::fs::OpenOptions::new().append(true).create(true).open(log).unwrap();
                        f.write_all(b"effect\n").unwrap();
                        Ok(json!({}))
                    });
                    gate.wait();
                    let start = Instant::now();
                    // On a busy machine the wait for the lock can reach its limit. That is a refusal without an effect,
                    // and the caller delivers again. Any other refusal is reported as it is.
                    loop {
                        let out = say(&l.run(e, Some(r), &mut x));
                        if out != "refused:authority_busy" {
                            return (out, start.elapsed());
                        }
                    }
                })
            })
            .collect();
        let mut counts = BTreeMap::new();
        let mut timings = Vec::with_capacity(jobs.len());
        for j in jobs {
            let (out, took) = j.join().unwrap();
            *counts.entry(out).or_insert(0) += 1;
            timings.push(took);
        }
        (counts, timings)
    });
    assert_eq!(std::fs::read_to_string(&log).unwrap_or_default(), "effect\n", "{counts:?}");
    assert_eq!((counts["done"], counts.values().sum::<i32>()), (1, 100), "{counts:?}");
    assert!(counts.keys().all(|k| ["done", "already_done", "in_progress"].contains(&k.as_str())), "every other delivery learns the state: {counts:?}");
    assert_eq!(w.ledger().report().unwrap()["counts"], json!({ "started": 0, "done": 1, "not_done": 0, "unknown": 0 }));
    assert!(w.ledger().verify_audit().unwrap().ok());
    timings.sort_unstable();
    println!("100 duplicate deliveries: p95 {:.2} ms, one effect", timings[94].as_secs_f64() * 1000.0);
}

#[test]
fn one_grant_that_many_redeem_at_once_is_used_once() {
    let h = H::new();
    let r = h.read(&h.session(ANALYST));
    let g = h.broker().authorize(&r).0.value.unwrap().grant_id;
    let gate = Barrier::new(16);
    let codes: Vec<_> = thread::scope(|s| {
        let jobs: Vec<_> = (0..16)
            .map(|_| {
                let a = h.open();
                let (h, g, r, gate) = (&h.principals, &g, &r, &gate);
                s.spawn(move || {
                    use dsi_authority::broker::{Approvals, Broker};
                    let who = dsi_policy::principals::Principals::from_value(h).unwrap();
                    let b = Broker::new(&a, who, all_tools(), dsi_policy::policy::Policy::shipped(), Approvals::SignedDecision);
                    gate.wait();
                    b.redeem(g, r).code
                })
            })
            .collect();
        jobs.into_iter().map(|j| j.join().unwrap()).collect()
    });
    assert_eq!(codes.iter().filter(|c| **c == "allowed").count(), 1, "{codes:?}");
    assert_eq!(codes.iter().filter(|c| **c == "grant_not_issued").count(), 15, "{codes:?}");
}

#[test]
fn after_a_killed_process_the_next_one_never_repeats_the_effect() {
    for (moment, effects, found) in [
        ("in-transaction", 0, None),
        ("begun", 0, Some(State::NotDone)),
        ("before-effect", 0, Some(State::NotDone)),
        ("after-effect", 1, Some(State::Done)),
        ("performed", 1, Some(State::Done)),
    ] {
        let w = W::new();
        let (r, e, log) = (request(), w.approve(&request()), w.path("effects.log"));
        let mut p = other(
            &w,
            json!({ "do": "operation", "moment": moment, "now": w.clock.t(), "policy": w.policy, "envelope": e, "request": r.to_value(), "log": log }),
        );
        assert_eq!(p.line(), "here", "{moment}");
        p.kill();
        let count = std::fs::read_to_string(&log).map_or(0, |t| t.lines().count());
        assert_eq!(count, effects, "{moment}");
        // Opening it recovers the interrupted journal of both files.
        let mut x = Target::default();
        let a = w.open();
        let l = w.ledger_on(&a);
        match found {
            None => {
                assert!(w.events("synthetic").is_empty(), "the half transaction is gone");
                assert_eq!(say(&l.run(&e, Some(&r), &mut x)), "done");
            }
            Some(found) => {
                assert_eq!(say(&l.run(&e, Some(&r), &mut x)), "in_progress", "{moment}");
                assert_eq!(l.report().unwrap()["open"][0]["next"], "wait");
                w.clock.add(MINUTE);
                assert_eq!(l.reconcile(&r.operation_key(), found, "op").unwrap(), Some(found), "{moment}");
                assert!(x.effects.is_empty());
            }
        }
        assert!(l.verify_audit().unwrap().ok(), "{moment}");
    }
}

#[test]
fn the_audit_check_lets_writers_in_between_its_parts() {
    let h = H::at(now());
    h.a().tx(NORMAL, |_, _| (0..1300).try_for_each(|_| h.a().audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" })).map(|_| ()))).unwrap();
    let mut w = other(&h, json!({ "do": "write", "ms": 1 }));
    w.line();
    let (mut between, mut checks) = (0, 0);
    // A slow machine can keep the other process from writing for longer than sixty checks take.
    let until = Instant::now() + Duration::from_secs(30);
    while checks < 60 || (between == 0 && Instant::now() < until) {
        checks += 1;
        let before = h.a().floor().unwrap().audit_seq;
        let v = h.a().verify_audit().unwrap().to_value();
        assert_eq!(v["ok"], true);
        between += i32::from(v["length"].as_i64().unwrap() > before);
    }
    assert!(between > 0, "at least one check saw a write that came after its start");
}

#[test]
fn an_operation_that_has_begun_does_not_give_up_because_the_store_is_busy() {
    let w = W::new();
    let (r, e) = (request(), w.approve(&request()));
    let mut holder = None;
    let mut x = act(|_| {
        let db = w.db();
        db.execute_batch("BEGIN IMMEDIATE").unwrap();
        holder = Some(thread::spawn(move || {
            thread::sleep(Duration::from_millis(10_500));
            db.execute_batch("ROLLBACK").unwrap();
        }));
        Ok(json!({}))
    });
    // One wait for the lock ends after ten seconds. The effect is there, so its record has to follow.
    assert_eq!(say(&w.ledger().run(&e, Some(&r), &mut x)), "done");
    holder.unwrap().join().unwrap();
}

#[test]
fn a_long_wait_for_the_lock_has_its_own_code_and_nothing_was_used() {
    let w = W::new();
    let (r, e) = (request(), w.approve(&request()));
    let db = w.db();
    db.execute_batch("BEGIN IMMEDIATE").unwrap();
    let holder = thread::spawn(move || {
        thread::sleep(Duration::from_millis(10_500));
        db.execute_batch("ROLLBACK").unwrap();
    });
    let mut x = Target::default();
    // It gives up after ten seconds. The refusal itself then waits its turn, so it is in the audit.
    assert_eq!(w.run(&e, &r, &mut x), "refused:authority_busy");
    holder.join().unwrap();
    assert!(x.effects.is_empty() && w.a().meta().is_ok());
    assert_eq!(w.run(&e, &r, &mut x), "done");
}
