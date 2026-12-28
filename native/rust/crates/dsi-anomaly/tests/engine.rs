//! The streaming replay: what it refuses, how it restarts, what a correction does, and what it holds.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{
    NONE, START, SUBJECT, Started, add, at, calibrated, checked, config, dev, finish, fix, keep, later, listener, live, named, ordered, records, row, run,
    seeded, started, started_with, tick, timed,
};
use dsi_anomaly::Error;
use dsi_anomaly::bench::{Load, long_replay};
use dsi_anomaly::calibrate::{Calibration, Window, calibrate};
use dsi_anomaly::classify::Category;
use dsi_anomaly::config::Config;
use dsi_anomaly::engine::{Engine, Event, Pushed};
use dsi_anomaly::observation::{Draft, Observation, Status, Time};
use dsi_anomaly::state::{Bounds, LIMITS, State, slots_until};
use dsi_anomaly::synthetic::TICK;
use serde_json::{Value, json};

const HARD: [&str; 7] = ["corrected_jump", "late_correction", "reorganization", "recovery", "model_revision", "delayed_indexing", "timestamp_error"];

#[test]
fn a_read_at_a_past_time_matches_a_brute_force_scan_of_the_tape() {
    for family in HARD {
        let (x, mut s) = (dev(family), State::default());
        for r in records(&x) {
            s.apply(&r, Bounds { skew_ms: 5_000, max_subjects: 10, tick_ms: TICK });
        }
        for provider in ["feed.a", "feed.b", "feed.c"] {
            let slots = &s.subjects[SUBJECT].providers[provider].slots;
            let mine = |o: &&Observation| o.subject == "market.one" && o.provider == provider && o.effective_at.ms <= o.collected_at.ms + 5_000;
            let rows: Vec<&Observation> = x.records.iter().filter_map(Draft::reading).filter(mine).collect();
            for i in (0..80).step_by(7) {
                let t = tick(i);
                let newest = rows.iter().filter(|o| o.effective_at.ms <= t && o.first_known_at.ms <= t).map(|o| o.effective_at.ms).max().unwrap();
                for k in [t, t + 3 * TICK, t + 20 * TICK] {
                    let known = rows.iter().filter(|o| o.effective_at.ms == newest && o.first_known_at.ms <= k);
                    let want = known.min_by_key(|o| (-o.revision, o.first_known_at.ms)).unwrap();
                    let slot = slots[..slots_until(slots, t)].iter().rev().find(|s| s.at(t).is_some()).unwrap();
                    assert_eq!(slot.at(k).unwrap().record.id, want.id, "{family} {provider} {i}");
                }
            }
        }
    }
}
#[test]
fn a_record_for_a_time_that_is_already_decided_is_refused_and_changes_nothing() {
    let x = dev("provider_outage");
    let late = row(&x, "feed.a", 10);
    let without = keep(&x, |r| r.id() != late.id);
    let mut order = live(&without);
    let want = ordered(&without, &order, x.end);
    order.insert(700, Draft::Observation(late));
    let got = ordered(&without, &order, x.end);
    assert_eq!((got.refused("time_already_decided"), got.stats.refused.len()), (1, 1));
    assert_eq!(got.digest, want.digest);
}
#[test]
fn an_interrupted_replay_continues_to_the_same_result_from_any_point() {
    let x = dev("corrected_jump");
    let (rows, whole) = (live(&x), run(&x));
    for cut in [0, 1, 211, 400, 555, rows.len()] {
        let mut s = started(&x);
        for r in &rows[..cut] {
            s.engine.push(checked(r)).unwrap();
        }
        let saved = s.engine.snapshot().unwrap();
        let Started { heard, calibration, config, engine } = s;
        drop(engine);
        let mut engine = Engine::restore(calibration.clone(), config.clone(), &saved, listener(&heard)).unwrap();
        assert_eq!(engine.snapshot().unwrap(), saved, "a restart alone changes nothing");
        // After a crash the source sends again from an earlier point. Decided records are refused, waiting ones are repeats.
        for r in &rows[cut.saturating_sub(60)..] {
            engine.push(checked(r)).unwrap();
        }
        let got = finish(Started { engine, heard, calibration, config }, x.end);
        assert_eq!((got.digest, &got.events), (whole.digest.clone(), &whole.events), "restart at {cut}");
    }
}
fn code<T>(r: Result<T, Error>) -> &'static str {
    r.err().map_or("no failure", |e| e.code)
}
fn silent(_: &Event) {}
#[test]
fn a_damaged_snapshot_or_one_from_another_calibration_is_refused() {
    let x = dev("quiet");
    let s = started(&x);
    let saved = s.engine.snapshot().unwrap();
    let restore = |c: &Calibration, text: &str| code(Engine::restore(c.clone(), Config::default(), text, silent));
    for bad in ["", "{}", &saved[..saved.len() - 5], &saved.replace("market.one", "market.two")] {
        assert_eq!(restore(&s.calibration, bad), "snapshot_damaged");
    }
    assert_eq!(restore(&started(&seeded("quiet", "test-9")).calibration, &saved), "snapshot_of_other_calibration");
    // A snapshot that is whole but not ours: another version, a field too few, and a waiting record that is malformed.
    let edited = |f: &dyn Fn(&mut Value)| {
        let outer: Value = serde_json::from_str(&saved).unwrap();
        let mut inner: Value = serde_json::from_str(outer["text"].as_str().unwrap()).unwrap();
        f(&mut inner);
        let text = inner.to_string();
        json!({ "digest": dsi_replay::canonical::sha256(text.as_bytes()), "text": text }).to_string()
    };
    assert_eq!(restore(&s.calibration, &edited(&|_| ())), "no failure");
    assert_eq!(restore(&s.calibration, &edited(&|v| v["schema"] = json!("dsi.anomaly-snapshot/2"))), "snapshot_version");
    assert_eq!(restore(&s.calibration, &edited(&|v| drop(v.as_object_mut().unwrap().remove("chain")))), "snapshot_damaged");
    assert_eq!(restore(&s.calibration, &edited(&|v| v["buffer"] = json!([{ "type": "observation" }]))), "snapshot_damaged");
}
#[test]
fn calibration_is_frozen_so_overlap_edits_and_other_settings_are_refused() {
    let x = dev("quiet");
    let cal = calibrated(&x, &json!({}));
    let new = |c: &Calibration, config: Config, start: Time| code(Engine::new(c.clone(), config, start, silent));
    assert_eq!(new(&cal, Config::default(), at(-1)), "replay_overlaps_calibration");
    assert_eq!(new(&Calibration { upstreams: [].into(), ..cal.clone() }, Config::default(), START), "calibration_altered");
    assert_eq!(new(&cal, config(&json!({ "k": 5 })), START), "calibration_used_other_settings");
    assert_eq!(new(&cal, Config::default(), START.plus(30_000)), "bad_start");
    assert_eq!(new(&cal, Config { k: 0, ..Config::default() }, START), "bad_setting");
    let window = |from, to| code(calibrate(&records(&x), Window { from, to }, &Config::default()));
    assert_eq!([window(START, START), window(at(1), START)], ["bad_calibration_window"; 2]);
    let before = keep(&x, |r| r.known() <= START.ms);
    assert_eq!(calibrated(&before, &json!({})).digest, cal.digest, "records after the window must not matter");
    let bad = [
        (json!({ "nope": 1 }), "unknown_setting"),
        (json!({ "k": 0 }), "bad_setting"),
        (json!({ "k": 1.5 }), "bad_setting"),
        (json!({ "k": "5" }), "bad_setting"),
        (json!({ "k": 1_i64 << 31 }), "bad_setting"),
        (json!({ "estimator": "best" }), "bad_setting"),
        (json!({ "window": 64 }), "history_too_short"),
        (json!({ "retain_verdicts": 65 }), "history_too_short"),
    ];
    for (over, want) in bad {
        assert_eq!(code(Config::read(&over)), want, "{over}");
    }
    // The calibration survives a round trip, and an edited one does not pass.
    let mut v = serde_json::to_value(&cal).unwrap();
    assert_eq!(Calibration::read(&v).unwrap(), cal);
    v["records"] = json!(7);
    assert_eq!(code(Calibration::read(&v)), "calibration_altered");
}

#[test]
fn a_correction_keeps_the_first_verdict_and_adds_the_recomputed_one() {
    let r = run(&dev("corrected_jump"));
    let jump: Vec<_> = r.mine().filter(|v| v.verdict.finding.category == Category::LegitimateChange).collect();
    assert!(jump.len() >= 3);
    for v in jump {
        let again: Vec<_> = r.restatements().filter(|e| e.subject == SUBJECT && e.at == Some(v.verdict.at)).collect();
        assert_eq!(again[0].before.as_ref().unwrap().digest, v.digest);
        assert_eq!(again.last().unwrap().after.as_ref().unwrap().category, Category::Quiet);
        for e in again {
            assert!(e.known_by.ms > v.verdict.at.ms && e.causes == e.caused_by.len() && !e.caused_by.is_empty());
            assert!(e.caused_by.iter().all(|id| id.ends_with(".r1")));
        }
    }
}
#[test]
fn a_later_backfill_does_not_undo_an_outage() {
    let r = run(&dev("recovery"));
    let out: Vec<i64> = r.verdicts().filter(|v| v.verdict.finding.cause == Some("outage")).map(|v| v.verdict.at.ms).collect();
    assert!(out.len() > 5);
    assert!(!r.restatements().any(|e| e.outcome == "changed" && e.at.is_some_and(|t| out.contains(&t.ms))));
}
#[test]
fn a_correction_beyond_the_retained_verdicts_is_reported_and_not_guessed() {
    let x = dev("quiet");
    let o = Observation { value: Some("1.00000000".into()), collected_at: at(70), first_known_at: at(70), ..fix(&row(&x, "feed.a", 2), 1) };
    let r = run(&add(&x, [Draft::Observation(o)]));
    let said: Vec<_> = r.restatements().filter(|e| e.outcome == "not_recomputed").collect();
    assert_eq!(said.len(), 1);
    assert_eq!((said[0].reason, &said[0].after, said[0].at), (Some("older_than_retained_verdicts"), &None, None));
}

#[test]
fn hostile_input_meets_a_bounded_buffer_a_guarded_clock_and_a_limit_on_subjects() {
    let x = dev("quiet");
    let mut s = started_with(&x, &json!({ "max_buffer": 50, "max_subjects": 3 }));
    let o = live(&x).iter().find_map(|r| r.reading().cloned()).unwrap();
    let mut push = |o: Observation| s.engine.push(checked(&Draft::Observation(o))).unwrap();
    assert_eq!(push(Observation { first_known_at: at(500_000), ..o.clone() }), Pushed::Refused("time_too_far_ahead".into()));
    assert_eq!(push(o.clone()), Pushed::Accepted);
    assert_eq!(push(o.clone()), Pushed::Repeat);
    let clash = Observation { value: Some("7.00000000".into()), ..o.clone() };
    assert_eq!(push(clash), Pushed::Accepted, "which of the two counts is decided at the tick, not by arrival");
    for i in 0..100 {
        push(Observation { id: format!("flood.{i}"), subject: format!("market.f{i}"), ..o.clone() });
    }
    assert_eq!(s.engine.push_value(&Value::Null).unwrap(), Pushed::Refused("malformed:malformed".into()));
    assert_eq!((s.engine.size().buffer, s.engine.stats().refused["buffer_full"]), (50, 52));
    s.engine.advance(at(2)).unwrap();
    let refused = s.engine.stats().refused.clone();
    assert_eq!((s.engine.size().subjects, refused["id_reused"], refused["too_many_subjects"]), (3, 1, 47));
    assert_eq!(code(s.engine.prime(&[])), "already_started");
    let whole = s.engine.stats();
    assert_eq!(whole.received, whole.applied + 1 + refused.values().sum::<u64>(), "every record is accounted for");
}
#[test]
fn revisions_of_one_reading_are_capped_and_the_cap_is_reported() {
    let x = dev("quiet");
    let o = live(&x).iter().find_map(|r| r.reading().cloned()).unwrap();
    let r = run(&add(&x, (1..=30).map(|n| Draft::Observation(fix(&o, n)))));
    assert_eq!(r.refused("too_many_revisions"), 30 - (LIMITS.revisions as u64 - 1));
}

#[test]
fn memory_stays_bounded_over_a_long_replay_and_the_result_repeats() {
    let go = |events, restarts| long_replay(Load { events, subjects: 3, restarts }, || 0).unwrap();
    let (a, b, again) = (go(6_000, 0), go(12_000, 1), go(6_000, 4));
    assert_eq!((again.restarts, &again.digest), (4, &a.digest), "four crashes change nothing");
    assert!(a.refused.is_empty());
    assert_eq!((a.peak_slots, b.peak_slots), (3 * 4 * LIMITS.slots, 3 * 4 * LIMITS.slots));
    assert!(b.snapshot_bytes * 10 < again.snapshot_bytes * 11, "state must not grow with the tape");
    assert!(b.counts["legitimate_change"] > 0 && b.restatements > 0);
}
#[test]
fn a_quiet_feed_that_affirms_no_activity_is_healthy_and_a_silent_one_is_not() {
    let x = dev("low_activity");
    run(&x).only(NONE);
    run(&keep(&x, |r| r.reading().is_none_or(|o| o.status != Status::NoActivity))).has(&["unknown/all_sources_failed"]);
}
#[test]
fn repeats_and_corrections_are_counted() {
    let x = dev("quiet");
    let first = run(&x).stats;
    let more = |i: i64| {
        let o = row(&x, "feed.a", i);
        [later(named(&o, ".again"), 1_000), later(fix(&o, 1), 2_000)].map(Draft::Observation)
    };
    let got = run(&add(&x, more(20).into_iter().chain(more(30)))).stats;
    assert_eq!((first.repeats, first.corrections), (0, 0));
    assert_eq!((got.repeats, got.corrections, got.applied - first.applied), (2, 2, 4));
}
#[test]
fn a_correction_of_the_oldest_retained_tick_is_recomputed_in_full() {
    let x = dev("quiet");
    // At tick 70 the verdicts of ticks 30 to 69 are retained.
    let told = |i: i64| {
        let o = Observation { value: Some("1.00000000".into()), collected_at: at(70), first_known_at: at(70), ..fix(&row(&x, "feed.a", i), 1) };
        let r = run(&add(&x, [Draft::Observation(o)]));
        assert!(r.restatements().any(|e| e.outcome == "same_outcome_new_evidence"));
        r.restatements().any(|e| e.reason == Some("older_than_retained_verdicts"))
    };
    assert_eq!([told(29), told(30)], [true, false]);
}
#[test]
fn a_time_that_was_reached_confirms_no_later_one() {
    let x = dev("quiet");
    let mut s = started(&x);
    let (a, b) = (row(&x, "feed.a", 1), row(&x, "feed.b", 1));
    let mut push = |o: &Observation, i: i64| {
        let o = Draft::Observation(timed(named(o, &format!(".{i}")), tick(i), tick(i), tick(i)));
        assert_eq!(s.engine.push(checked(&o)).unwrap(), Pushed::Accepted);
        if i == 20 {
            assert_eq!(s.engine.decided(), START, "one source alone does not move the clock so far");
            s.engine.advance(at(20)).unwrap();
        }
        s.engine.decided()
    };
    push(&a, 20);
    assert_eq!(push(&b, 40), at(20));
    // Now two sources are ahead. The clock follows the nearer one, less the two ticks for late records.
    assert_eq!(push(&a, 41), at(38));
}
