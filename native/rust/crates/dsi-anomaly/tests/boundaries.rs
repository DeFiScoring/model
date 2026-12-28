//! Exact limits. In the reference each of these was once a change that no test noticed.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{
    NONE, START, SUBJECT, add, at, calibrated, checked, config, custom, dev, edit, find, fix, keep, kind, later, live, map, mark, named, ordered, reading,
    records, run, scaled, started, started_with, tick, timed,
};
use dsi_anomaly::calibrate::{Calibration, ProviderCalibration, Window, calibrate};
use dsi_anomaly::classify::Category;
use dsi_anomaly::config::Config;
use dsi_anomaly::engine::Pushed;
use dsi_anomaly::observation::{Block, Chain, ChainEvent, Draft, Observation, Time, fixed};
use dsi_anomaly::state::{Content, Slot, slots_until};
use dsi_anomaly::synthetic::{Plan, Scenario, Spot, TICK, between};
use serde_json::{Value, json};
use std::collections::BTreeSet;

fn base() -> Scenario {
    custom(Plan::default())
}
fn first(x: &Scenario) -> Observation {
    find(&live(x), |_| true)
}
fn feed(c: &Calibration, name: &str) -> ProviderCalibration {
    c.subjects[SUBJECT].providers[name].clone()
}

#[test]
fn a_jump_of_exactly_the_limit_is_taken_from_one_source_and_a_longer_one_needs_a_second() {
    let x = base();
    let c = Config::default();
    let (jump, wait) = (c.jump_ticks * TICK, c.lateness_ms);
    let o = first(&x);
    let row = |ms: i64, provider: &str, id: &str| {
        let upstream = common::providers(&[provider])[0].1;
        let y = Observation { id: id.into(), provider: provider.into(), upstream: Some(upstream.into()), block: None, ..o.clone() };
        checked(&Draft::Observation(timed(y, START.ms + ms, START.ms + ms, START.ms + ms)))
    };
    let quiet = keep(&x, |r| r.known() <= START.ms);
    let decided = Pushed::Refused("time_already_decided".into());
    let mut one = started(&quiet).engine;
    one.push(row(jump, "feed.b", "x.1")).unwrap();
    assert_eq!(one.push(row(jump - wait, "feed.a", "late.1")).unwrap(), decided);
    assert_eq!(one.push(row(jump - wait + 1, "feed.a", "late.2")).unwrap(), Pushed::Accepted);
    let mut far = started(&quiet).engine;
    far.push(row(jump + 1, "feed.b", "x.1")).unwrap();
    assert_eq!(far.push(row(1, "feed.a", "late.1")).unwrap(), Pushed::Accepted, "one source alone does not move the clock");
    far.push(row(3 * jump, "feed.b", "x.2")).unwrap();
    far.push(row(2 * jump, "feed.c", "x.3")).unwrap();
    // The second source confirms the nearer of the two times, so the clock is at the limit and one millisecond.
    assert_eq!(far.push(row(jump - wait, "feed.a", "late.2")).unwrap(), decided);
    assert_eq!(far.push(row(jump + 1, "feed.a", "late.3")).unwrap(), Pushed::Accepted);
}
#[test]
fn the_longest_gap_is_taken_and_one_millisecond_more_is_refused() {
    let x = keep(&base(), |r| r.known() <= START.ms);
    let limit = Config::default().max_gap_ticks * TICK;
    let o = Observation { block: None, ..first(&base()) };
    let push = |ms| started(&x).engine.push(checked(&Draft::Observation(timed(o.clone(), START.ms, START.ms, START.ms + ms)))).unwrap();
    assert_eq!([push(limit), push(limit + 1)], [Pushed::Accepted, Pushed::Refused("time_too_far_ahead".into())]);
}
#[test]
fn priming_takes_records_known_exactly_at_the_start_once_and_only_before_the_first_record() {
    let x = base();
    let edge = timed(Observation { id: "obs.edge".into(), ..first(&x) }, START.ms - 1_000, START.ms, START.ms);
    let edge = checked(&Draft::Observation(edge));
    let mut s = started(&keep(&x, |r| r.known() < START.ms));
    assert_eq!(s.engine.prime(std::slice::from_ref(&edge)).unwrap(), 1);
    s.engine.push(checked(&Draft::Observation(first(&x)))).unwrap();
    assert_eq!(s.engine.prime(&[edge]).unwrap_err().code, "already_started");
    let mut idle = started(&x).engine;
    idle.advance(at(2)).unwrap();
    assert_eq!(idle.prime(&[]).unwrap_err().code, "already_started");
}

#[test]
fn the_calibration_window_includes_both_ends_and_thirty_samples_are_enough() {
    let x = base();
    let (from, to, o) = (x.from.ms, x.start.ms, first(&x));
    let cal = |rows: Vec<Draft>| calibrated(&Scenario { records: rows, ..x.clone() }, &json!({}));
    let edge = |id: &str, known, eff| Draft::Observation(timed(Observation { id: id.into(), ..o.clone() }, eff, known, known));
    assert_eq!(cal(vec![]).records, 0);
    let rows = vec![edge("a", from, from), edge("b", to, to), edge("c", to + 1, to + 1), edge("d", from - 1, from - 1), edge("e", from, from - 1)];
    assert_eq!(cal(rows).records, 2);
    let head = mark(&x.records, ChainEvent::Head);
    let heads = |k: i64| {
        let one = |i: i64| {
            let t = Time::at(from + i * 1_000);
            let block = Block { number: 100 + i, hash: format!("0x{i:064}"), time: t };
            Draft::Chain(Chain { id: format!("h.{i}"), block, effective_at: t, collected_at: t, first_known_at: t, ..head.clone() })
        };
        cal((0..k).map(one).collect()).networks["net.synthetic"].head_interval_ms.map(|h| h.twice() / 2)
    };
    assert_eq!([heads(31), heads(30)], [Some(1_000), None]);
}
#[test]
fn calibration_measures_the_usual_index_delay_offset_and_repeats() {
    let floor = Config::default().delay_floor_ms;
    let c = feed(&calibrated(&base(), &json!({})), "feed.b");
    let delay = c.index_delay_ms.unwrap();
    assert!(delay >= floor && delay < floor + 5_000, "the usual delay plus the allowance: {delay}");
    assert_eq!((c.repeats, c.offset_ppm), (0, 0));
    let of = |f: common::Change| feed(&calibrated(&custom(Plan { reading: f, ..Plan::default() }), &json!({})), "feed.b");
    let b = |x: &Spot<'_>| x.provider == "feed.b";
    let slow = of(edit(b, |o, _| Observation { first_known_at: o.collected_at.plus(90_000), ..o })).index_delay_ms.unwrap();
    assert!((90_000..180_000).contains(&slow), "{slow}");
    let off = of(edit(b, |o, _| scaled(o, 10_000))).offset_ppm;
    assert!((off - 10_000).abs() < 200, "{off}");
    let twice = of(reading(move |o, x| if b(x) && x.i % 5 == 0 { vec![o.clone(), later(named(&o, ".again"), 1_000)] } else { vec![o] }));
    assert_eq!(twice.repeats, 3, "in ten minutes, ends included");
}
#[test]
fn more_repeats_than_usual_are_a_fault_and_the_usual_number_is_not() {
    let of = |n: i64| {
        let f = reading(move |o, x| {
            let copies = if x.provider != "feed.b" || x.si != 0 {
                0
            } else if x.during(20, 32) && n > 1 {
                n
            } else {
                i64::from(x.i % 5 == 0)
            };
            std::iter::once(o.clone()).chain((0..copies).map(|k| later(named(&o, &format!(".again{k}")), 1_000 * (k + 1)))).collect()
        });
        run(&custom(Plan { reading: f, ..Plan::default() }))
    };
    of(2).has(&["provider_incident/duplicate_delivery"]);
    of(1).only(NONE);
}
#[test]
fn a_feed_that_stands_still_while_the_market_moves_is_named_stale_and_one_that_is_wrong_is_not() {
    let causes = |family| {
        run(&dev(family)).mine().filter(|v| common::incident(v, Category::ProviderIncident)).filter_map(|v| v.verdict.finding.cause).collect::<BTreeSet<_>>()
    };
    assert!(causes("stale_feed").contains("stale_feed") && !causes("outlier_feed").contains("stale_feed"));
}
#[test]
fn a_tie_between_two_answers_for_one_time_does_not_depend_on_the_order_of_delivery() {
    let f = reading(|o, x| if x.provider == "feed.c" && x.one(20, 21) { vec![o.clone(), scaled(named(&o, ".b"), 500_000)] } else { vec![o] });
    let x = custom(Plan { reading: f, ..Plan::default() });
    let a = run(&x);
    assert_eq!(a.cause(21), Some("conflicting_revision"));
    let mut order = live(&x);
    order.reverse();
    order.sort_by_key(Draft::known);
    assert_eq!(ordered(&x, &order, x.end).digest, a.digest);
}
#[test]
fn a_constant_offset_does_not_widen_the_usual_distance_between_sources() {
    let far = |ppm| {
        let x = custom(Plan { reading: edit(|x| x.provider == "feed.b", move |o, _| scaled(o, ppm)), ..Plan::default() });
        calibrated(&x, &json!({ "divergence_floor_ppm": 1 })).subjects[SUBJECT].divergence_ppm.unwrap()
    };
    let (off, usual) = (far(30_000), far(0));
    assert!(off * 10 < usual * 12 && off * 10 > usual * 8, "{off} and {usual}");
}
#[test]
fn a_correction_known_exactly_at_a_tick_counts_at_that_tick() {
    let f = reading(|o, x| {
        if x.provider != "feed.c" || !x.one(20, 21) {
            return vec![o];
        }
        let exact = Observation { id: "obs.exact".into(), collected_at: at(23), first_known_at: at(23), ..scaled(fix(&o, 1), 50_000) };
        vec![o, exact]
    });
    let r = run(&custom(Plan { reading: f, ..Plan::default() }));
    let f = &r.of(23).verdict.finding;
    assert_eq!(f.cause, Some("historical_correction"));
    assert!(f.evidence.iter().any(|e| e.id == "obs.exact"));
}
#[test]
fn a_good_reading_after_one_with_a_wrong_clock_ends_that_fault() {
    let ahead = |o: Observation, _: &Spot<'_>| Observation { effective_at: o.effective_at.plus(3_600_000), ..o };
    let r = run(&custom(Plan { reading: edit(|x| x.provider == "feed.b" && x.one(20, 21), ahead), ..Plan::default() }));
    assert_eq!([21, 22, 23, 25].map(|i| r.cause(i)), [Some("timestamp_error"), None, None, None]);
}
#[test]
fn two_sources_in_an_unknown_format_confirm_nothing_not_even_each_other() {
    let new = |o, _: &Spot<'_>| Observation { schema_revision: "schema.v9".into(), ..scaled(o, 30_000) };
    let r = run(&custom(Plan { reading: edit(|x| ["feed.b", "feed.c"].contains(&x.provider) && x.one(20, 80), new), ..Plan::default() }));
    r.never("legitimate_change");
    assert!(!r.verdicts().any(|v| v.verdict.finding.providers.iter().any(|p| p == "feed.a")));
    assert!(r.kinds().iter().any(|k| k == "provider_incident/schema_change" || k.starts_with("unknown")));
}
#[test]
fn a_conflict_keeps_the_last_value_that_sources_agreed_on_and_says_that_it_is_not_current() {
    let r = run(&dev("conflicting_sources"));
    let v = r.mine().rfind(|v| v.verdict.finding.cause == Some("conflicting_sources")).unwrap();
    let last = v.last_valid.as_ref().unwrap();
    assert!(!last.current && r.of(15).last_valid.as_ref().unwrap().current);
    assert!(last.last.reading.effective_at.ms < v.verdict.at.ms && last.last.confirmed_at.ms < v.verdict.at.ms - 5 * TICK);
}
#[test]
fn a_reorganization_restates_verdicts_on_its_own_network_and_none_on_one_with_the_same_hashes() {
    let x = dev("reorganization");
    let is_reorg = |r: &Draft| r.chain().is_some_and(|c| c.event == ChainEvent::Reorg);
    let first = |r: &Draft| r.reading().is_none_or(|o| o.revision == 0);
    let twin = map(&keep(&x, |r| !is_reorg(r) && first(r)), |r| match r {
        Draft::Observation(o) => Draft::Observation(Observation { network: "net.second".into(), ..named(&o, ".second") }),
        Draft::Chain(c) => Draft::Chain(Chain { network: "net.second".into(), id: format!("{}.second", c.id), ..c }),
    });
    let both = add(&x, twin.records);
    let r = run(&both);
    assert!(r.restatements().any(|e| e.subject == SUBJECT));
    r.has(&["chain_incident/reorganization"]);
    assert!(r.restatements().all(|e| !e.subject.starts_with("net.second")));
    assert!(r.verdicts().filter(|v| v.verdict.subject.starts_with("net.second")).all(|v| kind(&v.verdict.finding) == NONE));
    // A late report restates the verdicts since the reorganization.
    let late = common::on_chain(&keep(&both, first), |c| {
        if c.event == ChainEvent::Reorg {
            Chain { collected_at: c.collected_at.plus(3 * TICK), first_known_at: c.first_known_at.plus(3 * TICK), ..c }
        } else {
            c
        }
    });
    let r = run(&late);
    assert!(r.restatements().count() > 0);
    assert!(r.restatements().all(|e| !e.subject.starts_with("net.second") && e.after.as_ref().unwrap().category == Category::ChainIncident));
}
#[test]
fn stored_history_includes_both_ends_and_the_highest_revision_known_by_then_is_used() {
    let x = base();
    let o = find(&live(&x), |o| o.provider == "feed.a" && o.subject == "market.one");
    let content = |rev, known: i64| {
        let r = checked(&Draft::Observation(Observation { block: None, ..timed(if rev == 0 { o.clone() } else { fix(&o, rev) }, 0, 0, known) }));
        let mut s = dsi_anomaly::state::State::default();
        s.apply(&r, dsi_anomaly::state::Bounds { skew_ms: 0, max_subjects: 1, tick_ms: TICK });
        let c: Content = s.subjects[SUBJECT].providers["feed.a"].slots[0].revs[0].clone();
        c
    };
    let slot = Slot { eff: 0, revs: vec![content(0, 10), content(2, 20), content(1, 30)] };
    assert_eq!([9, 10, 19, 20, 30].map(|t| slot.at(t).map(|c| c.record.revision)), [None, Some(0), Some(0), Some(2), Some(2)]);
    let slots = [Slot { eff: 5, revs: vec![] }, Slot { eff: 10, revs: vec![] }];
    assert_eq!([4, 5, 9, 10].map(|t| slots_until(&slots, t)), [0, 1, 1, 2]);
}
#[test]
fn a_settings_file_changes_only_what_it_names() {
    assert_eq!(config(&json!({})), Config::default());
    let c = config(&json!({ "k": 7, "estimator": "iqr" }));
    assert_eq!((c.k, c.window), (7, Config::default().window));
    assert_ne!(c.digest().unwrap(), Config::default().digest().unwrap());
    for bad in [Value::Null, json!([]), json!("k"), json!(5)] {
        assert!(Config::read(&bad).is_err(), "{bad}");
    }
}
/// Decimal text at both sides of the exact range, and one draw, so that the generator itself has a known answer.
#[test]
fn draws_and_levels_have_known_answers() {
    assert_eq!(between("w", 5, 5, "x"), 5);
    assert_eq!(dsi_anomaly::synthetic::text(-5, 8), "-0.00000005");
    assert_eq!(dsi_anomaly::synthetic::text(123, 0), "123");
    assert_eq!(fixed("-1.5").unwrap().to_string(), "-1500000000000000000");
    let x = base();
    let again = calibrate(&records(&x), Window { from: x.from, to: x.start }, &Config::default()).unwrap();
    assert_eq!(again.digest, started_with(&x, &json!({})).calibration.digest);
    assert_eq!(tick(0), x.start.ms);
}
#[test]
fn a_report_from_far_ahead_that_the_clock_has_passed_confirms_nothing() {
    let x = base();
    let jump = Config::default().jump_ticks * TICK;
    let o = first(&x);
    let row = |ms: i64, provider: &str, id: &str| {
        let upstream = common::providers(&[provider])[0].1;
        let y = Observation { id: id.into(), provider: provider.into(), upstream: Some(upstream.into()), block: None, ..o.clone() };
        checked(&Draft::Observation(timed(y, START.ms + ms, START.ms + ms, START.ms + ms)))
    };
    let mut e = started(&keep(&x, |r| r.known() <= START.ms)).engine;
    e.push(row(jump + 1, "feed.b", "x.1")).unwrap();
    // Two ordinary steps bring the clock past the first report.
    e.push(row(jump, "feed.a", "x.2")).unwrap();
    e.push(row(2 * jump, "feed.a", "x.3")).unwrap();
    let decided = e.decided();
    e.push(row(4 * jump, "feed.c", "x.4")).unwrap();
    assert_eq!(e.decided(), decided, "one source alone");
    e.push(row(4 * jump, "feed.b", "x.5")).unwrap();
    assert!(e.decided().ms > decided.ms, "the second one confirms the new report and not the old one");
}
#[test]
fn the_same_record_again_is_counted_and_an_engine_names_all_that_it_said() {
    let x = base();
    let mut s = started(&x);
    let r = checked(&Draft::Observation(first(&x)));
    assert_eq!(s.engine.push(r.clone()).unwrap(), Pushed::Accepted);
    assert_eq!([s.engine.push(r.clone()).unwrap(), s.engine.push(r).unwrap()], [Pushed::Repeat, Pushed::Repeat]);
    assert_eq!(s.engine.stats().repeats, 2);
    let before = s.engine.digest().to_owned();
    s.engine.advance(at(3)).unwrap();
    assert_eq!((before.len(), s.engine.digest().len()), (64, 64));
    assert_ne!(before, s.engine.digest());
}
#[test]
fn a_setting_may_be_as_large_as_two_to_the_thirtieth() {
    let with = |n: i64| Config::read(&json!({ "fixed_ppm": n }));
    assert_eq!(with(1 << 30).unwrap().fixed_ppm, 1 << 30);
    assert_eq!(with((1 << 30) + 1).unwrap_err().code, "bad_setting");
}
