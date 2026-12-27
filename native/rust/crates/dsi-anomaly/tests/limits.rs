//! Each limit of the classifier, at exactly the measured value and one step beside it. A quantity is measured on a
//! small tape first, then the calibrated limit is set to it: a value at its limit is usual, and one above it is not.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{SUBJECT, add, calibrated, checked, custom, dev, edit, keep, kind, mark, providers, reading, scaled, tick};
use dsi_anomaly::calibrate::{Calibration, NetworkCalibration, ProviderCalibration, Rhythm};
use dsi_anomaly::classify::{Category, Certainty, Features, Finding, Measured, Moment, Verdict, assess};
use dsi_anomaly::config::Config;
use dsi_anomaly::observation::{Basis, Chain, ChainEvent, Draft, Observation};
use dsi_anomaly::robust::Half;
use dsi_anomaly::state::{Bounds, Mark, Source, State};
use dsi_anomaly::synthetic::{BLOCK, Plan, Scenario, TICK};
use dsi_replay::canonical::digest;
use serde_json::json;
use std::cell::Cell;
use std::collections::BTreeSet;

const NET: &str = "net.synthetic";
/// Every record of tick 30 is known by then.
const NOW: i64 = tick(30) + 10_000;
/// A limit that nothing reaches.
const FAR: i64 = 1 << 40;

/// What is known at one moment.
struct Held {
    state: State,
    cal: Calibration,
    config: Config,
    at: i64,
}
impl Held {
    fn new(x: &Scenario, at: i64) -> Self {
        let config = Config::default();
        let mut state = State::default();
        for r in x.records.iter().filter(|r| r.known() <= at) {
            state.apply(&checked(r), Bounds { skew_ms: config.skew_ms, max_subjects: 8, tick_ms: TICK });
        }
        Self { state, cal: calibrated(x, &json!({})), config, at }
    }
    fn at(&self, at: i64) -> Verdict {
        let moment = Moment { at, known_by: at, calibration: &self.cal, config: &self.config, evicted: &Cell::new(false) };
        assess(&self.state.subjects[SUBJECT], &self.state.networks[NET], moment)
    }
    fn say(&self) -> Verdict {
        self.at(self.at)
    }
    fn kinds(&self) -> Vec<String> {
        self.say().all().map(kind).collect()
    }
    fn net(&mut self) -> &mut NetworkCalibration {
        self.cal.networks.get_mut(NET).unwrap()
    }
    fn rhythm(&mut self) -> &mut Rhythm {
        self.net().finality.as_mut().unwrap()
    }
    fn feed(&mut self, name: &str) -> &mut ProviderCalibration {
        self.cal.subjects.get_mut(SUBJECT).unwrap().providers.get_mut(name).unwrap()
    }
    fn measured(&self, name: &str) -> Measured {
        match &self.say().features[name] {
            Features::Present(m) => m.clone(),
            Features::Absent { .. } => panic!("{name} is absent"),
        }
    }
    /// Every node repeats its newest head now, so it is not silent and only the age of the head counts.
    fn poll(&mut self) {
        for s in self.state.networks.get_mut(NET).unwrap().sources.values_mut() {
            s.head.last_mut().unwrap().seen.push(NOW);
        }
    }
    /// The newest reading of `feed.b` names this height.
    fn answered_from(&mut self, number: i64) {
        let slots = &mut self.state.subjects.get_mut(SUBJECT).unwrap().providers.get_mut("feed.b").unwrap().slots;
        slots.iter_mut().rev().find(|s| s.eff <= NOW).unwrap().revs[0].record.block.as_mut().unwrap().number = number;
    }
    fn sources(&self) -> impl Iterator<Item = &Source> {
        self.state.networks[NET].sources.values()
    }
}
fn quiet() -> Held {
    Held::new(&custom(Plan::default()), NOW)
}
fn newest(marks: &[Mark]) -> &Mark {
    marks.last().unwrap()
}
fn named<'a>(v: &'a Verdict, k: &str) -> &'a Finding {
    v.all().find(|f| kind(f) == k).unwrap_or_else(|| panic!("{k} not in {:?}", v.all().map(kind).collect::<Vec<_>>()))
}
fn ids(f: &Finding, role: &str) -> Vec<String> {
    f.evidence.iter().filter(|e| e.role == role).map(|e| e.id.clone()).collect()
}
const NODES: [(&str, &str); 3] = [("node.x", "up.nodes-x"), ("node.y", "up.nodes-y"), ("node.z", "up.nodes-z")];

const HALT: &str = "chain_incident/chain_halt";
#[test]
fn a_head_as_old_as_the_limit_still_advances_and_one_millisecond_more_is_a_halt() {
    let mut h = quiet();
    let ages: Vec<i64> = h.sources().map(|s| h.at - newest(&s.head).rise).collect();
    let (young, old) = (*ages.iter().min().unwrap(), *ages.iter().max().unwrap());
    assert_ne!(young, old);
    for (limit, halted) in [(old, false), (young, false), (young - 1, true)] {
        h.net().stall_ms = Some(limit);
        h.poll();
        assert_eq!(h.kinds().contains(&HALT.to_owned()), halted, "{limit} of {ages:?}");
    }
}
#[test]
fn two_sources_support_a_halt_and_a_third_makes_it_certain() {
    for (n, want) in [(2, Certainty::Limited), (3, Certainty::High)] {
        let mut h = Held::new(&custom(Plan { sources: NODES[..n].to_vec(), ..Plan::default() }), NOW);
        h.net().stall_ms = Some(0);
        h.poll();
        assert_eq!(named(&h.say(), HALT).certainty, Some(want));
    }
}
#[test]
fn a_reading_from_a_block_beyond_the_allowance_contradicts_a_halt() {
    let mut h = quiet();
    let top = h.sources().map(|s| newest(&s.head).top).max().unwrap();
    h.net().stall_ms = Some(0);
    h.poll();
    h.answered_from(top + 10);
    assert_eq!(h.config.lag_floor_blocks, 10);
    assert!(h.kinds().contains(&HALT.to_owned()));
    h.answered_from(top + 11);
    let v = h.say();
    let f = named(&v, "unknown/chain_state_conflict");
    assert_eq!((ids(f, "chain_head").len(), ids(f, "higher_block").len()), (2, 1));
    assert!(!h.kinds().contains(&HALT.to_owned()));
}

const LATE: &str = "chain_incident/finality_stall";
/// Finality with every limit out of reach.
fn relaxed(n: usize) -> Held {
    let mut h = Held::new(&custom(Plan { sources: NODES[..n].to_vec(), ..Plan::default() }), NOW);
    let r = h.rhythm();
    (r.sure, r.wait_ms, r.step_blocks, r.lag) = (true, Half::whole(FAR), Half::whole(FAR), Half::whole(FAR));
    assert!(!h.kinds().contains(&LATE.to_owned()));
    h
}
fn late(h: &Held) -> bool {
    h.kinds().contains(&LATE.to_owned())
}
#[test]
fn a_final_block_as_far_behind_as_the_limit_is_usual_and_half_a_block_more_is_a_stall() {
    let mut h = relaxed(2);
    let behind: BTreeSet<i64> = h.sources().map(|s| newest(&s.head).top - newest(&s.finalized).top).collect();
    let [behind] = behind.into_iter().collect::<Vec<_>>()[..] else { panic!("both nodes report one chain") };
    h.rhythm().lag = Half::whole(behind);
    assert!(!late(&h));
    h.rhythm().lag = Half::halves(2 * behind - 1);
    assert!(late(&h));
}
#[test]
fn a_mark_that_waited_exactly_the_limit_is_usual_and_enough_blocks_must_have_passed() {
    let mut h = relaxed(2);
    // Per source: how long the mark stands, and how many blocks came since.
    let rows: Vec<(i64, i64)> = h
        .sources()
        .map(|s| {
            let f = newest(&s.finalized);
            let asked = *f.seen.iter().rev().find(|t| **t <= NOW).unwrap();
            let top = |t: i64| s.head.iter().rev().find(|m| m.known <= t).unwrap().top;
            (asked - f.rise, top(asked) - top(f.rise))
        })
        .collect();
    let waited = rows.iter().map(|r| r.0).min().unwrap();
    assert!(waited > 0 && rows[0].1 == rows[1].1 && rows[0].1 > 0, "{rows:?}");
    let missed = h.config.finality_missed;
    assert_eq!((missed, rows[0].1 % missed), (2, 0));
    let step = Half::whole(rows[0].1 / missed);
    let mut with = |wait, step| {
        let r = h.rhythm();
        (r.wait_ms, r.step_blocks) = (wait, step);
        late(&h)
    };
    assert!(with(Half::halves(2 * waited - 1), step), "exactly enough blocks");
    assert!(!with(Half::whole(waited), step), "one of the two only waited as long as is usual");
    assert!(!with(Half::halves(2 * waited - 1), Half::halves(step.twice() + 1)), "one block short of two updates");
}
#[test]
fn two_sources_support_a_finality_stall_and_a_third_makes_it_certain() {
    for (n, want) in [(2, Certainty::Limited), (3, Certainty::High)] {
        let mut h = relaxed(n);
        h.rhythm().lag = Half::whole(0);
        let v = h.say();
        let f = named(&v, LATE);
        assert_eq!((f.certainty, ids(f, "chain_head").len(), ids(f, "finalized_mark").len()), (Some(want), n, n));
    }
}

/// `feed.b` answers from a block that is three behind.
fn behind() -> Held {
    let old = |o: Observation, x: &dsi_anomaly::synthetic::Spot<'_>| Observation { block: Some(x.clock.block(x.t - 3 * BLOCK)), ..o };
    let mut h = Held::new(&custom(Plan { reading: edit(|x| x.provider == "feed.b" && x.i == 30, old), ..Plan::default() }), NOW);
    let c = h.feed("feed.b");
    (c.block_lag, c.index_delay_ms, c.source_delay_ms, c.block_skew_ms) = (Some(FAR), Some(FAR), Some(FAR), Some(FAR));
    assert_eq!((h.measured("feed.b").block_lag, h.kinds()), (Some(3), vec!["none/null".to_owned()]));
    h
}
const fn b(cause: &str) -> (&str, &str) {
    ("feed.b", cause)
}
/// Whether a provider alone is named for a cause.
fn blamed(h: &Held, (provider, cause): (&str, &str)) -> bool {
    h.say().all().any(|f| f.category == Category::ProviderIncident && f.cause == Some(cause) && f.providers == [provider])
}
#[test]
fn a_delay_of_exactly_the_limit_is_usual_and_one_more_is_named_by_its_kind() {
    let m = behind().measured("feed.b");
    type Set = fn(&mut ProviderCalibration, i64);
    let cases: [(&str, i64, Set); 3] = [
        ("block_lag", 3, |c, n| c.block_lag = Some(n)),
        ("delayed_indexing", m.index_delay_ms, |c, n| c.index_delay_ms = Some(n)),
        ("source_delay", m.source_delay_ms, |c, n| c.source_delay_ms = Some(n)),
    ];
    for (cause, value, set) in cases {
        let mut h = behind();
        set(h.feed("feed.b"), value);
        assert!(!blamed(&h, b(cause)), "{cause} at the limit");
        set(h.feed("feed.b"), value - 1);
        assert!(blamed(&h, b(cause)), "{cause} above the limit");
    }
}
#[test]
fn a_late_index_explains_the_blocks_behind_and_nothing_else_does() {
    let mut h = behind();
    let index = h.measured("feed.b").index_delay_ms;
    h.feed("feed.b").block_lag = Some(2);
    h.feed("feed.b").index_delay_ms = Some(index);
    assert!(blamed(&h, b("block_lag")));
    h.feed("feed.b").index_delay_ms = Some(index - 1);
    assert!(!blamed(&h, b("block_lag")) && blamed(&h, b("delayed_indexing")));
}
#[test]
fn an_old_answer_from_the_newest_block_is_no_delay_of_the_source() {
    let mut h = quiet();
    let m = h.measured("feed.b");
    assert_eq!(m.block_lag, Some(0));
    h.feed("feed.b").source_delay_ms = Some(m.source_delay_ms - 1);
    assert!(!blamed(&h, b("source_delay")));
}
#[test]
fn a_wrong_clock_hides_the_delay_that_it_would_make_up() {
    let mut h = behind();
    let c = behind().measured("feed.b").source_delay_ms;
    h.feed("feed.b").source_delay_ms = Some(c - 1);
    h.feed("feed.b").block_skew_ms = Some(3 * BLOCK);
    assert!(blamed(&h, b("source_delay")), "36 s from its block is the limit");
    h.feed("feed.b").block_skew_ms = Some(3 * BLOCK - 1);
    let v = h.say();
    let f = named(&v, "provider_incident/timestamp_error");
    assert_eq!((ids(f, "time_disagrees_with_block").len(), ids(f, "old_when_read").len()), (1, 0));
}
#[test]
fn a_source_is_silent_one_millisecond_after_its_limit() {
    let mut h = quiet();
    let since = h.measured("feed.b").since_delivery_ms;
    h.feed("feed.b").silence_ms = Some(since);
    assert_eq!(h.kinds(), ["none/null"]);
    h.feed("feed.b").silence_ms = Some(since - 1);
    // It delivers other subjects at about the same time, so the kind depends on those.
    let last = *h.state.networks[NET].deliveries["feed.b"].iter().rev().find(|t| **t <= NOW).unwrap();
    let cause = if NOW - last < since { "outage_partial" } else { "outage" };
    assert!(blamed(&h, b(cause)), "{:?}", h.kinds());
    h.state.networks.get_mut(NET).unwrap().deliveries.insert("feed.b".into(), vec![NOW - since + 1]);
    assert!(blamed(&h, b("outage_partial")));
    h.state.networks.get_mut(NET).unwrap().deliveries.insert("feed.b".into(), vec![NOW - since]);
    assert!(blamed(&h, b("outage")));
}
#[test]
fn a_bad_clock_stays_the_explanation_until_exactly_the_hold() {
    let ahead = |o: Observation, _: &dsi_anomaly::synthetic::Spot<'_>| Observation { effective_at: o.effective_at.plus(3_600_000), ..o };
    let x = custom(Plan { reading: edit(|x| x.provider == "feed.b" && x.one(20, 80), ahead), ..Plan::default() });
    let only_first = keep(&x, |r| r.reading().is_none_or(|o| o.provider != "feed.b" || o.subject != "market.one" || o.first_known_at.ms <= tick(21)));
    let mut h = Held::new(&only_first, NOW);
    h.feed("feed.b").silence_ms = None;
    let known = h.state.subjects[SUBJECT].providers["feed.b"].suspects.last().unwrap().known;
    let hold = h.config.hold_ticks * TICK;
    let on = |t| h.at(t).all().any(|f| f.cause == Some("timestamp_error"));
    assert_eq!([on(known), on(known + hold), on(known + hold + 1)], [true, true, false]);
}

/// The reorganization of the family, with the readings that it orphaned.
fn forked(basis: Basis) -> (Held, Chain) {
    let x = dev("reorganization");
    let first = mark(&x.records, ChainEvent::Reorg);
    let rest = keep(&x, |r| r.chain().is_none_or(|c| c.event != ChainEvent::Reorg));
    let report = Chain { basis, ..first };
    let two = [("node.x", "up.nodes-x"), ("node.y", "up.nodes-y")].map(|(source, upstream)| {
        Draft::Chain(Chain { id: format!("{}.{source}", report.id), source: source.into(), upstream: Some(upstream.into()), ..report.clone() })
    });
    let x = add(&rest, if basis == Basis::Linked { vec![Draft::Chain(report.clone())] } else { two.to_vec() });
    (Held::new(&x, i64::MAX), report)
}
#[test]
fn a_reorganization_counts_from_the_moment_it_is_known_until_exactly_the_hold() {
    let (h, report) = forked(Basis::Linked);
    let (known, eff, hold) = (report.first_known_at.ms, report.effective_at.ms, h.config.hold_ticks * TICK);
    assert!(eff <= known);
    let on = |t| h.at(t).all().any(|f| f.cause == Some("reorganization"));
    assert_eq!([on(known - 1), on(known), on(eff + hold), on(eff + hold + 1)], [false, true, true, false]);
}
#[test]
fn a_report_dated_ahead_of_the_decision_does_not_count_yet() {
    let (mut h, report) = forked(Basis::Linked);
    let known = report.first_known_at.ms;
    let on = |h: &Held| h.at(known).all().any(|f| f.cause == Some("reorganization"));
    h.state.networks.get_mut(NET).unwrap().reorgs[0].eff = known;
    assert!(on(&h));
    h.state.networks.get_mut(NET).unwrap().reorgs[0].eff = known + 1;
    assert!(!on(&h));
}
#[test]
fn a_linked_reorganization_is_certain_and_two_reports_are_as_much_as_is_needed() {
    for (basis, want, role, n) in
        [(Basis::Linked, Certainty::High, "linked_reorganization", 1), (Basis::Reported, Certainty::Limited, "reported_reorganization", 2)]
    {
        let (h, report) = forked(basis);
        let v = h.at(report.first_known_at.ms);
        let f = named(&v, "chain_incident/reorganization");
        assert_eq!((f.certainty, ids(f, role).len()), (Some(want), n));
        let others = ["linked_reorganization", "reported_reorganization"].map(|r| ids(f, r).len()).iter().sum::<usize>();
        assert_eq!(others, n, "each report has one role");
    }
}
#[test]
fn a_replaced_final_block_is_cited_only_when_the_report_names_it() {
    let (h, report) = forked(Basis::Linked);
    let v = h.at(report.first_known_at.ms);
    assert!(ids(named(&v, "chain_incident/reorganization"), "finalized_mark").is_empty(), "other final blocks exist and were not replaced");
}

#[test]
fn explanations_come_in_a_fixed_order_with_the_most_basic_first() {
    // The chain stops, and one feed is wrong at the same time.
    let far = || edit(|x| x.provider == "feed.b" && x.during(28, 80), |o, _| scaled(o, 40_000));
    let mut h = Held::new(&custom(Plan { reading: far(), ..Plan::default() }), NOW);
    assert_eq!(h.kinds(), ["provider_incident/diverging"]);
    h.net().stall_ms = Some(0);
    h.poll();
    assert_eq!(h.kinds(), [HALT, "provider_incident/diverging"]);

    // An unconfirmed reorganization comes before a faulty feed, and a conflict about the chain after it.
    let x = dev("unconfirmed_reorganization");
    let report = mark(&x.records, ChainEvent::Reorg);
    let at = report.first_known_at.ms;
    let mut h = Held::new(&x, i64::MAX);
    h.at = at;
    let m = h.measured("feed.c");
    h.feed("feed.c").index_delay_ms = Some(m.index_delay_ms - 1);
    assert_eq!(h.kinds(), ["insufficient_evidence/unconfirmed_reorganization", "provider_incident/delayed_indexing"]);

    // One upstream with two feeds comes before one feed, whatever their names say.
    let faults = reading(|o, x| {
        vec![match x.provider {
            _ if x.i < 28 => o,
            "feed.a" | "feed.d" => Observation { unit: "unit.other".into(), ..o },
            "feed.b" => Observation { protocol: None, ..o },
            _ => o,
        }]
    });
    let h = Held::new(&custom(Plan { reading: faults, providers: providers(&["feed.a", "feed.b", "feed.c", "feed.d", "feed.e"]), ..Plan::default() }), NOW);
    assert_eq!(h.kinds(), ["shared_upstream_failure/unit_change", "provider_incident/missing_metadata"]);
}
#[test]
fn a_conflict_about_the_chain_comes_after_a_faulty_feed_and_before_other_open_questions() {
    let mut h =
        Held::new(&custom(Plan { reading: edit(|x| x.provider == "feed.c" && x.i >= 28, |o, _| Observation { protocol: None, ..o }), ..Plan::default() }), NOW);
    let top = h.sources().map(|s| newest(&s.head).top).max().unwrap();
    h.net().stall_ms = Some(0);
    h.poll();
    h.answered_from(top + 11);
    assert_eq!(h.kinds(), ["provider_incident/missing_metadata", "unknown/chain_state_conflict"]);
}

#[test]
fn a_verdict_is_named_by_everything_it_says() {
    let h = quiet();
    let v = h.say();
    assert_eq!(v.digest().unwrap(), digest(&serde_json::to_value(&v).unwrap()).unwrap());
    assert_eq!(v.digest().unwrap().len(), 64);
    assert_ne!(h.at(NOW + 1).digest().unwrap(), v.digest().unwrap());
}
#[test]
fn a_subject_without_calibration_still_cites_the_newest_readings() {
    let mut h = quiet();
    h.cal.subjects.clear();
    let v = h.say();
    let f = named(&v, "insufficient_evidence/no_calibration");
    assert_eq!(ids(f, "reading"), ["a", "b", "c", "d"].map(|p| format!("obs.one.{p}.120")), "tick 30 after 90 of calibration");
}
