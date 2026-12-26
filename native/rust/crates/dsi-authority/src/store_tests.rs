//! Ports of `test/capabilities/queue.test.mjs` and of those parts of
//! `tamper.test.mjs` and `stop.test.mjs` that need a failing disk or a look at
//! the files beside the anchor.
#[path = "../tests/common/mod.rs"]
mod common;
use crate::side_files::{Queue, RefusalLog};
use crate::store::*;
use common::*;
use serde_json::{Value, json};
use std::cell::Cell;
use std::fs;
use std::io::Write;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant, SystemTime};

const LONG: Duration = Duration::from_secs(5);
fn take(q: &Queue, limit: Duration, urgent: bool, mut f: impl FnMut() -> bool) -> (bool, Duration) {
    let t = Instant::now();
    (q.take::<()>(limit, urgent, || Ok(f())).unwrap(), t.elapsed())
}
fn list(d: &Path) -> Vec<String> {
    let mut l: Vec<_> = fs::read_dir(d).unwrap().map(|e| e.unwrap().file_name().into_string().unwrap()).collect();
    l.sort();
    l
}
fn age(f: &Path, by: i64) {
    let t = SystemTime::now();
    let t = if by < 0 { t - Duration::from_secs(by.unsigned_abs()) } else { t + Duration::from_secs(by.unsigned_abs()) };
    fs::File::options().write(true).open(f).unwrap().set_modified(t).unwrap();
}
fn waiting() -> (tempfile::TempDir, PathBuf) {
    // In memory where the system has it. These tests measure the order, and a slow disk can hold up whoever keeps a ticket fresh.
    let memory = PathBuf::from("/dev/shm");
    let root = tempfile::tempdir_in(if memory.is_dir() { memory } else { std::env::temp_dir() }).unwrap();
    let dir = root.path().join("waiting");
    fs::create_dir(&dir).unwrap();
    (root, dir)
}

#[test]
fn an_older_waiter_goes_first_and_one_that_stopped_responding_holds_nobody_up() {
    let (_root, dir) = waiting();
    let q = Queue(dir.clone());
    let older = dir.join("1-000000000000001-00000000000000000001-0000000a");
    fs::write(&older, "").unwrap();
    let mut tries = 0;
    let (got, waited) = take(&q, LONG, false, || {
        tries += 1;
        true
    });
    assert!(got && waited > Duration::from_millis(300) && waited < Duration::from_secs(3), "{waited:?}");
    assert_eq!((tries, list(&dir).len()), (1, 0), "did not even try before that, and neither ticket is left");
    // A stop or a withdrawal does not wait behind ordinary work.
    fs::write(&older, "").unwrap();
    assert!(take(&q, LONG, true, || true).1 < Duration::from_millis(200));
    fs::remove_file(&older).unwrap();
    // The clock was ahead when its owner died. Such a ticket holds up nobody.
    let planted = dir.join("0-000000000000001-00000000000000000001-0000000b");
    fs::write(&planted, "").unwrap();
    age(&planted, 3600);
    assert!(take(&q, LONG, false, || true).1 < Duration::from_millis(200));
    assert!(list(&dir).is_empty());
}

#[test]
fn a_ticket_that_somebody_keeps_fresh_delays_a_withdrawal_by_a_second_and_everybody_else_by_four() {
    let (_root, dir) = waiting();
    let forged = dir.join("0-000000000000001-00000000000000000001-0000000c");
    fs::write(&forged, "").unwrap();
    let stop = std::sync::atomic::AtomicBool::new(false);
    std::thread::scope(|s| {
        s.spawn(|| {
            while !stop.load(std::sync::atomic::Ordering::SeqCst) {
                fs::write(&forged, "x").unwrap();
                std::thread::sleep(Duration::from_millis(20));
            }
        });
        let time = |urgent| take(&Queue(dir.clone()), Duration::from_secs(10), urgent, || true).1.as_millis();
        let (first, other) = (time(true), time(false));
        stop.store(true, std::sync::atomic::Ordering::SeqCst);
        assert!((900..2500).contains(&first) && (3900..6000).contains(&other), "{first} {other}");
    });
}

#[test]
fn without_a_usable_folder_the_lock_still_decides_and_the_limit_still_holds() {
    let root = tempfile::tempdir().unwrap();
    let file = root.path().join("waiting");
    fs::write(&file, "a file is in the way").unwrap();
    let q = Queue(file);
    let mut n = 0;
    assert!(
        take(&q, Duration::from_secs(2), false, || {
            n += 1;
            n == 3
        })
        .0
    );
    assert!(!take(&q, Duration::from_millis(50), false, || false).0);
}

// ------------------------------------------------------------------ refusals during a stop
fn refusal(n: i64) -> Value {
    json!({ "event": "authorize", "code": "halted", "n": n })
}
fn stopping() -> H {
    let h = H::new();
    h.a().announce_stop().unwrap();
    h
}
fn append(f: &Path, text: &str) {
    fs::File::options().append(true).create(true).open(f).unwrap().write_all(text.as_bytes()).unwrap();
}
fn numbers(h: &H) -> Vec<i64> {
    h.events("stop.refused").iter().filter_map(|e| e["n"].as_i64()).collect()
}
fn sum(h: &H, k: &str) -> i64 {
    h.events("stop.refusals").iter().map(|e| e[k].as_i64().unwrap()).sum()
}
fn log(h: &H) -> PathBuf {
    h.dirs.anchor.join("refused")
}

#[test]
fn refusals_during_a_stop_come_into_the_audit_afterwards_each_once() {
    let h = H::new();
    let r = h.read(&h.session(ANALYST));
    h.a().announce_stop().unwrap();
    for _ in 0..6 {
        let got = h.broker().authorize(&r).0;
        assert_eq!((got.code, got.audit_id), ("halted", None));
    }
    assert!(h.a().refusals_pending() && h.events("stop.refusals").is_empty());
    h.halt();
    assert!(!h.a().refusals_pending());
    assert_eq!((sum(&h, "entries"), sum(&h, "unreadable"), sum(&h, "only_counted")), (6, 0, 0));
    let late = h.events("stop.refused");
    assert_eq!(late.len(), 6);
    for e in late {
        assert_eq!((&e["code"], &e["actor"], &e["during_stop"], e["refused_at"].is_i64()), (&json!("halted"), &json!("agent-a"), &json!(true), true));
    }
    h.a().record_refusals().unwrap();
    assert_eq!(h.events("stop.refusals").len(), 1);
    assert!(h.whole());
}

#[test]
fn a_crash_while_refusals_are_taken_over_loses_none_and_doubles_none() {
    let mut h = stopping();
    (0..4).for_each(|n| h.a().note_refusal(refusal(n)));
    // Dies before the transaction.
    let crash = RefusalLog::new(&h.dirs.anchor, "refused").take(|_, _| Err(std::io::Error::other("crash")));
    assert!(crash.is_err() && h.a().refusals_pending());
    h.close();
    let a = h.open();
    h.set(a);
    assert!(list(&h.dirs.anchor).iter().any(|n| n.starts_with("refused.taken-")));
    h.a().note_refusal(refusal(4));
    h.a().record_refusals().unwrap();
    assert_eq!((h.events("stop.refusals").len(), sum(&h, "entries"), h.a().refusals_pending()), (2, 5, false));
    // Dies right after the transaction, before the file is gone: the same file is there again under its name.
    let batch = h.events("stop.refusals")[0].clone();
    let lines: String = (0..batch["entries"].as_i64().unwrap()).map(|n| format!("{}\n", with(refusal(n), json!({ "at": 1 })))).collect();
    let until = batch["until"].as_u64().unwrap() as usize;
    fs::write(h.dirs.anchor.join(batch["batch"].as_str().unwrap()), format!("{lines:<until$}")).unwrap();
    h.a().record_refusals().unwrap();
    assert_eq!((h.events("stop.refused").len(), h.a().refusals_pending()), (5, false));
}

#[test]
fn a_line_that_arrives_while_the_log_is_taken_over_is_recorded_once() {
    let h = stopping();
    h.a().note_refusal(refusal(1));
    // A writer that opened the file earlier writes right after the first batch is durable.
    let (dir, first) = (h.dirs.anchor.clone(), Cell::new(true));
    let (tx, late) = (h.a(), Cell::new(0));
    let log = RefusalLog::new(&dir, "refused");
    log.take::<crate::fault::Fault>(|name, read| {
        let from = late.get();
        let b = read(from)?;
        tx.tx(URGENT, |_, _| b.entries.iter().try_for_each(|e| tx.audit(e.clone()).map(|_| ())))?;
        if first.replace(false) {
            append(&dir.join(name), "{\"at\":2,\"event\":\"authorize\",\"n\":2}\n");
        }
        late.set(b.until);
        Ok(b.until)
    })
    .unwrap();
    assert_eq!(h.events("authorize").iter().map(|e| e["n"].as_i64().unwrap()).collect::<Vec<_>>(), [1, 2]);
    assert!(!h.a().refusals_pending());
}

#[test]
fn a_link_leads_nowhere_and_foreign_files_stay() {
    let h = H::new();
    let (dir, other) = (h.dirs.anchor.clone(), h.path("other"));
    fs::create_dir(&other).unwrap();
    for n in [".env", "00.txt"] {
        fs::write(other.join(n), "keep").unwrap();
        age(&other.join(n), -3600);
    }
    let _ = fs::remove_dir_all(dir.join("waiting"));
    symlink(&other, dir.join("waiting")).unwrap();
    symlink(other.join(".env"), log(&h)).unwrap();
    symlink(other.join(".env"), dir.join("refused.taken-000")).unwrap();
    let mut n = 0;
    take(&Queue(dir.join("waiting")), Duration::from_secs(2), false, || {
        n += 1;
        n > 5
    });
    h.a().announce_stop().unwrap();
    h.a().note_refusal(refusal(1));
    h.halt();
    assert_eq!((h.state(), list(&other)), ((true, false), vec![".env".to_owned(), "00.txt".into()]));
    assert_eq!(fs::read_to_string(other.join(".env")).unwrap(), "keep");
    // In the real folder, too, only tickets are removed.
    let real = h.path("real");
    fs::create_dir(&real).unwrap();
    fs::write(real.join("00.txt"), "").unwrap();
    age(&real.join("00.txt"), -3600);
    n = 0;
    take(&Queue(real.clone()), Duration::from_secs(2), false, || {
        n += 1;
        n > 3
    });
    assert_eq!(list(&real), ["00.txt"]);
}

#[test]
fn a_forged_line_cannot_pose_as_an_entry_of_the_audit_itself() {
    let h = stopping();
    for event in ["audit.broken", "recovered", "stop.refusals"] {
        append(&log(&h), &format!("{}\n", json!({ "at": 1, "event": event, "lost_audit_entries": 5, "until": "x" })));
    }
    h.halt();
    assert!(h.whole());
    assert_eq!(["audit.broken", "recovered", "stop.refused", "stop.refusals"].map(|e| h.events(e).len()), [0, 0, 3, 1]);
    assert_eq!(h.resume("resume.one"), "allowed");
}

#[test]
fn a_line_that_the_audit_cannot_hold_is_counted_and_the_genuine_ones_beside_it_are_recorded() {
    let nest = |open: &str, close: &str, n: usize| format!(r#"{{"at":1,"event":"x","n":{}1{}}}"#, open.repeat(n), close.repeat(n));
    for bad in [r#"{"at":1,"event":"x","n":1e400}"#.to_owned(), nest("[", "]", 20_000), nest(r#"{"a":"#, "}", 9)] {
        let h = stopping();
        h.a().note_refusal(refusal(1));
        append(&log(&h), &format!("{bad}\n"));
        h.a().note_refusal(refusal(2));
        h.halt();
        assert_eq!((numbers(&h), sum(&h, "unreadable"), h.a().refusals_pending(), h.whole()), (vec![1, 2], 1, false, true));
    }
    let h = stopping();
    append(&log(&h), "null\n5\n[]\n{}\n{\"at\":\"x\",\"event\":\"a\"}\n{\"at\":1e99,\"event\":\"a\"}\n");
    h.a().note_refusal(refusal(1));
    h.halt();
    assert_eq!((sum(&h, "entries"), sum(&h, "unreadable"), h.a().refusals_pending()), (1, 6, false));
}

#[test]
fn refusals_that_were_only_counted_survive_and_an_odd_file_keeps_nothing_else_out() {
    let h = stopping();
    fs::write(h.dirs.anchor.join("refused.more"), ".......").unwrap();
    assert!(h.a().refusals_pending());
    fs::create_dir(h.dirs.anchor.join("refused.taken-000")).unwrap();
    h.a().note_refusal(refusal(1));
    h.halt();
    assert_eq!((sum(&h, "entries"), sum(&h, "only_counted")), (1, 7));
    assert_eq!((h.a().refusals_pending(), h.state()), (true, (true, false)), "the odd one stays visible");
}

#[test]
fn the_refusal_log_has_a_limit_and_beyond_it_the_refusals_are_counted() {
    let h = stopping();
    for n in 0..100 {
        h.a().note_refusal(with(refusal(n), json!({ "long": "x".repeat(3000) })));
    }
    append(&log(&h), "half a li");
    h.halt();
    assert_eq!(sum(&h, "entries") + sum(&h, "only_counted"), 100);
    assert!(sum(&h, "only_counted") > 0 && sum(&h, "unreadable") == 1);
    assert!(h.events("stop.refusals").iter().all(|e| e["only_counted_is_exact"] == true));
    // A planted log is read up to a limit, and the audit says that there was more.
    let h = stopping();
    fs::write(log(&h), "{\"at\":1,\"event\":\"x\"}\n".repeat(100_000)).unwrap();
    h.halt();
    let b = &h.events("stop.refusals")[0];
    assert!((1..26_000).contains(&b["entries"].as_i64().unwrap()) && b["unreadable"].as_i64().unwrap() > 0);
    assert_eq!((&b["only_counted_is_exact"], h.a().refusals_pending()), (&json!(false), false));
}

#[test]
fn a_refusal_with_its_own_reason_is_recorded_too_also_without_a_clock() {
    let h = stopping();
    let b = h.broker();
    assert_eq!([b.settle(&"0".repeat(64), &usage(1, 1, 0, 1)).code, b.settle("x", &json!({})).code], ["grant_unknown", "request_malformed"]);
    let at = h.clock.t();
    h.clock.set(NONE);
    h.a().note_refusal(refusal(1));
    h.clock.set(at);
    h.halt();
    let got: Vec<_> = h.events("stop.refused").iter().map(|e| (e["refused_event"].clone(), e["code"].clone(), e["refused_at"] == 0)).collect();
    assert_eq!(
        got,
        [(json!("settle"), json!("grant_unknown"), false), (json!("settle"), json!("request_malformed"), false), (json!("authorize"), json!("halted"), true)]
    );
}

#[test]
fn a_pipe_in_place_of_a_log_makes_nobody_wait() {
    for name in ["refused", "refused.more"] {
        let h = stopping();
        assert!(Command::new("mkfifo").arg(h.dirs.anchor.join(name)).status().unwrap().success());
        if name == "refused.more" {
            fs::write(log(&h), " ".repeat(262_144)).unwrap();
        }
        let begin = Instant::now();
        h.a().note_refusal(refusal(1));
        let _ = h.a().record_refusals();
        h.halt();
        assert!(begin.elapsed() < LONG && h.state() == (true, false), "{name}");
    }
}

#[test]
fn a_refusal_keeps_its_own_reason_when_a_stop_comes_in_between() {
    let w = W::new();
    let r = request();
    let e = w.sign(&r, By { id: "nobody", ..By::default() });
    // The stop is announced after the request was refused and before the refusal is written down.
    w.a().after.set(Some(|a| a.announce_stop().unwrap()));
    let refused = w.ledger().begin(&e, Some(&r), false).err().unwrap();
    assert_eq!((refused.code, refused.audit_id, w.a().refusals_pending()), ("reviewer_unknown", None, true));
    w.halt();
    assert!(w.events("stop.refused").iter().any(|b| b["code"] == "reviewer_unknown"));
}

// ------------------------------------------------------------------ stop, rules and a full disk
#[test]
fn finishing_one_stop_does_not_end_a_later_one() {
    let h = H::new();
    h.a().announce_stop().unwrap();
    let mine = h.a().stops();
    // The second operator asks after the first halt has committed, and then their process dies.
    h.a().announce_stop().unwrap();
    h.a().end_stop(&mine);
    assert!(h.a().stopping());
    assert_eq!(h.resume("resume.early"), "halted");
    h.halt();
    assert_eq!((h.state(), h.resume("resume.later")), ((true, false), "allowed"));
}

#[test]
fn a_request_that_breaks_a_rule_of_the_tables_is_no_damage_and_halts_nothing() {
    let h = H::new();
    let e = h.a().tx(URGENT, |_, _| h.a().run("INSERT INTO leases VALUES ('w', 'a', 's', 'b', 1, 1, 1, 'odd')", &[])).unwrap_err();
    assert!(e.is_constraint());
    assert_eq!((h.state(), h.whole()), ((false, false), true));
}

#[test]
fn a_full_disk_is_no_damage_and_nothing_claims_to_have_worked() {
    let h = H::new();
    let (s, _, g) = h.running();
    let full = |x| h.a().full.set(x);
    full(Some("UPDATE grants"));
    h.broker().revoke_session(&s.session_ref, "owner-1").unwrap_err();
    assert_eq!((h.state(), h.broker().check(&g)), ((false, false), None));
    full(None);
    h.broker().revoke_session(&s.session_ref, "owner-1").unwrap();
    assert_eq!(h.text("SELECT state FROM grants"), "revoked");
    // Also when the tables are damaged and the disk is full.
    h.edit("DROP TABLE leases");
    full(Some("UPDATE sessions"));
    h.broker().halt("owner-1", "x").unwrap_err();
    assert_eq!(h.state(), (false, true));
    full(None);
    h.halt();
    assert_eq!(h.state(), (true, false));
}

#[test]
fn a_disk_that_really_fills_up_refuses_and_leaves_a_whole_state() {
    let h = H::new();
    let r = h.read(&h.session(ANALYST));
    let pages = h.number("PRAGMA page_count");
    h.a().db.pragma_update(None, "max_page_count", pages + 2).unwrap();
    let mut codes = vec![];
    for _ in 0..200 {
        codes.push(h.ask(&r));
    }
    assert_eq!((codes[0], *codes.last().unwrap()), ("allowed", "authority_unavailable"));
    let grants = h.number("SELECT COUNT(*) FROM grants");
    assert_eq!(grants, codes.iter().filter(|c| **c == "allowed").count() as i64, "a refused grant left nothing");
    assert!(h.whole());
    // The stop is announced before it is written. So everything stays refused, also when it cannot be written.
    let durable = h.broker().halt("owner-1", "disk").is_ok();
    assert_eq!((h.ask(&r), h.state()), ("halted", (durable, !durable)));
    h.a().db.pragma_update(None, "max_page_count", pages + 1000).unwrap();
    h.halt();
    assert_eq!((h.state(), h.whole(), h.resume("resume.one")), ((true, false), true, "allowed"));
}
