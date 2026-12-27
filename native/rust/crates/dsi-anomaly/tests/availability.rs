//! The availability monitor (#229): rhythms, two clocks, time without records, reorganizations and restarts.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::cast_possible_truncation)] // a test may fail loudly
mod sets;
mod tapes;
use dsi_anomaly::availability::{Contrast, Coverage, FeedState, Monitor, Policy, Report, Rhythm, Rhythms, Said};
use dsi_anomaly::observation::{Basis, Chain, ChainEvent, Draft, Observation, Record, Status, Time};
use dsi_anomaly::synthetic::{Frame, Plan, Scenario, TICK, world};
use sets::{ONE, TRIO};
use std::collections::BTreeMap;
use tapes::study::listen;
use tapes::{Reorg, tape};

const START: Time = Time::at(1_768_003_200_000);
const NODES: sets::Names = &[("node.x", "up.nodes-x"), ("node.y", "up.nodes-y")];
fn policy() -> Policy {
    Policy::default()
}
fn quiet_tape(providers: sets::Names) -> Scenario {
    let plan = Plan { providers: providers.to_vec(), sources: NODES.to_vec(), ..Plan::default() };
    world(&Frame { subjects: &[ONE], ..Frame::new("availability", START) }, plan)
}
fn at(i: i64) -> Time {
    Time::at(START.ms + i * TICK)
}
/// Runs changed records. `f` gives what becomes of each record after the start.
fn run(x: &Scenario, f: impl Fn(&Draft) -> Vec<Draft>, until: i64) -> (Vec<Said>, Monitor) {
    let records = x.read().unwrap();
    let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
    m.prime(&records);
    let mut all = vec![];
    for r in x.records.iter().filter(|r| r.known() > x.start.ms).flat_map(&f) {
        m.push(r.read().unwrap());
    }
    m.advance(at(until), |s| all.push(s.clone())).unwrap();
    (all, m)
}
fn feed(s: &Said, name: &str) -> FeedState {
    s.subjects[0].feeds[name]
}
fn tick_of(r: &Draft) -> i64 {
    (r.known() - START.ms).div_euclid(TICK)
}
fn is(r: &Draft, name: &str) -> bool {
    r.reading().is_some_and(|o| o.provider == name) || r.chain().is_some_and(|c| c.source == name)
}
fn same(r: &Draft) -> Vec<Draft> {
    vec![r.clone()]
}
fn code<T>(r: dsi_anomaly::Result<T>) -> &'static str {
    r.err().map_or("accepted", |e| e.code)
}

#[test]
fn a_rhythm_allows_as_many_misses_as_the_source_usually_has() {
    let learn = |ticks: &[i64]| Rhythm::learn(ticks, &policy());
    let every = |n: i64, count: i64| (0..count).map(|i| i * n).collect::<Vec<_>>();
    assert_eq!(learn(&every(1, 120)), Some(Rhythm { cadence: 1, expected: 119, missed: 0, limit: 3 }));
    assert_eq!(learn(&every(5, 40)).unwrap().limit, 15, "three readings of its own");
    // One of four is missing: 0.25 to the seventh is the first below one in ten thousand.
    let gappy: Vec<i64> = (0..400).filter(|i| i % 4 != 3).collect();
    assert_eq!(learn(&gappy).map(|r| (r.cadence, r.missed > 90, r.limit)), Some((1, true, 7)));
    for few in [0, 1, 2, 3, 13, 14] {
        assert_eq!(learn(&every(1, few)), None, "{few} readings are no rhythm");
    }
    assert!(learn(&every(1, 15)).is_some());
    // Two faults in the window are not learned, and three long gaps are.
    let without = |gaps: &[(i64, i64)]| (0..300).filter(|i| !gaps.iter().any(|(a, b)| i >= a && i < b)).collect::<Vec<i64>>();
    assert_eq!(learn(&without(&[(40, 65), (100, 120)])).unwrap().limit, 3);
    assert_eq!(learn(&without(&[(40, 50), (100, 109), (200, 208)])).unwrap().limit, 10, "longer than any gap that belongs to the pattern");
    // A source that is nearly always away cannot be judged.
    let rare: Vec<i64> = (0..60).flat_map(|i| [i * 40, i * 40 + 1, i * 40 + 2]).collect();
    assert_eq!(learn(&rare).map(|r| r.limit), None);
}
#[test]
fn a_setting_outside_its_range_is_refused() {
    let bad = [
        Policy { tick_ms: 0, ..policy() },
        Policy { least_missed: 0, ..policy() },
        Policy { odds: 1, ..policy() },
        Policy { least_expected: 2, ..policy() },
        Policy { most_missed: 2, ..policy() },
        Policy { blanks: 0, ..policy() },
        Policy { hold_ticks: 0, ..policy() },
        Policy { skew_ms: -1, ..policy() },
        Policy { odds: (1 << 30) + 1, ..policy() },
    ];
    for p in bad {
        assert_eq!(code(p.clone().checked()), "bad_setting", "{p:?}");
    }
    assert_eq!(code(policy().checked()), "accepted");
    assert!(serde_json::from_str::<Policy>(r#"{"od": 3}"#).is_err());
}
#[test]
fn each_state_of_a_feed_has_its_own_evidence() {
    let x = quiet_tape(TRIO);
    let from = |r: &Draft| is(r, "feed.c") && tick_of(r) >= 20;
    let (all, _) = run(&x, |r| if from(r) { vec![] } else { same(r) }, 40);
    let states: Vec<_> = all.iter().map(|s| feed(s, "feed.c")).collect();
    let first = states.iter().position(|s| *s == FeedState::Silent).unwrap();
    assert_eq!(first, 23, "tick 24 is the fourth without a reading: the last one was known at tick 20");
    assert!(states[..first].iter().all(|s| *s == FeedState::Reporting) && states[first..].iter().all(|s| *s == FeedState::Silent));
    assert_eq!((all[30].subjects[0].coverage, all[30].subjects[0].groups, all[30].subjects[0].contrast), (Coverage::Degraded, 2, None));

    let blank = |r: &Draft| match r {
        Draft::Observation(o) if from(r) => vec![Draft::Observation(sets::blank(o.clone(), Status::Missing, "row_not_found"))],
        _ => same(r),
    };
    let (all, _) = run(&x, blank, 30);
    assert_eq!([feed(&all[20], "feed.c"), feed(&all[21], "feed.c")], [FeedState::Reporting, FeedState::MissingObservation], "one empty answer is none");

    let idle = |r: &Draft| match r {
        Draft::Observation(o) if from(r) => vec![Draft::Observation(sets::idle(o.clone()))],
        _ => same(r),
    };
    let (all, _) = run(&x, idle, 60);
    assert!(all[25..].iter().all(|s| feed(s, "feed.c") == FeedState::NoActivity && s.subjects[0].coverage == Coverage::Covered), "quiet is no outage");
}
#[test]
fn a_feed_that_repeats_itself_moves_only_the_observation_clock() {
    let x = quiet_tape(TRIO);
    let last = x.records.iter().rfind(|r| is(r, "feed.b") && tick_of(r) < 20).unwrap().reading().unwrap().clone();
    let old = |r: &Draft| match r {
        Draft::Observation(o) if is(r, "feed.b") && tick_of(r) >= 20 => vec![Draft::Observation(sets::older(o.clone(), &last))],
        _ => same(r),
    };
    let (all, _) = run(&x, old, 40);
    assert_eq!([feed(&all[22], "feed.b"), feed(&all[23], "feed.b")], [FeedState::Reporting, FeedState::StaleReport]);
    // A time far ahead of its own collection does not move the event clock either.
    let ahead = |r: &Draft| match r {
        Draft::Observation(o) if is(r, "feed.b") && tick_of(r) >= 20 => {
            vec![Draft::Observation(Observation { effective_at: o.collected_at.plus(5_001), ..o.clone() })]
        }
        _ => same(r),
    };
    assert_eq!(feed(&run(&x, ahead, 40).0[23], "feed.b"), FeedState::StaleReport);
}
#[test]
fn time_moves_without_any_record_and_total_silence_names_no_culprit() {
    let x = quiet_tape(TRIO);
    let (all, _) = run(&x, |_| vec![], 30);
    assert_eq!(all.len(), 30, "one answer for each tick");
    assert_eq!(all.iter().map(|s| s.at).collect::<Vec<_>>(), (1..=30).map(at).collect::<Vec<_>>());
    assert_eq!(all[1].subjects[0].coverage, Coverage::Covered);
    let end = &all[29].subjects[0];
    assert_eq!((end.coverage, end.contrast, end.groups), (Coverage::Dark, Some(Contrast::NothingArrives), 0));
    // The same with a chain that moves, that stands, and with one node only.
    let nodes = |keep: fn(&str) -> bool| move |r: &Draft| if r.chain().is_some_and(|c| keep(&c.source)) { same(r) } else { vec![] };
    let contrast = |all: &[Said]| all[29].subjects[0].contrast.unwrap();
    assert_eq!(contrast(&run(&x, nodes(|_| true), 30).0), Contrast::ChainMoves);
    assert_eq!(contrast(&run(&x, nodes(|s| s == "node.x"), 30).0), Contrast::ChainMoves);
    let stuck = |only: Option<&'static str>| {
        let head = x.records.iter().filter_map(Draft::chain).rfind(|c| c.event == ChainEvent::Head && c.first_known_at.ms <= START.ms).unwrap().clone();
        move |r: &Draft| match r {
            Draft::Chain(c) if c.event == ChainEvent::Head && only.is_none_or(|o| o == c.source) => {
                vec![Draft::Chain(Chain { block: head.block.clone(), effective_at: head.effective_at, ..c.clone() })]
            }
            _ => vec![],
        }
    };
    assert_eq!(contrast(&run(&x, stuck(None), 30).0), Contrast::ChainStands);
    assert_eq!(contrast(&run(&x, stuck(Some("node.x")), 30).0), Contrast::Unknown, "one node is no quorum");
}
#[test]
fn a_quorum_counts_upstreams_and_a_claim_never_adds_one() {
    let coverage = |providers: sets::Names, f: &dyn Fn(&Draft) -> Vec<Draft>| {
        let (all, _) = run(&quiet_tape(providers), f, 30);
        (all[29].subjects[0].coverage, all[29].subjects[0].groups)
    };
    assert_eq!(coverage(&[("feed.a", "up.one"), ("feed.d", "up.one")], &same), (Coverage::InsufficientQuorum, 1), "mirrors");
    assert_eq!(coverage(&[("feed.a", "up.one"), ("feed.m", "")], &same), (Coverage::InsufficientQuorum, 1), "nobody knows who is behind one");
    assert_eq!(coverage(TRIO, &same), (Coverage::Covered, 3));
    let claims = |name: &'static str, up: &'static str| {
        move |r: &Draft| match r {
            Draft::Observation(o) if o.provider == name && tick_of(r) >= 5 => vec![Draft::Observation(Observation { upstream: Some(up.into()), ..o.clone() })],
            _ => same(r),
        }
    };
    assert_eq!(coverage(TRIO, &claims("feed.c", "up.one")).1, 2, "now a mirror");
    assert_eq!(coverage(TRIO, &claims("feed.c", "up.new")).1, 3, "a new name joins nobody and adds nothing");
    assert_eq!(coverage(&[("feed.a", "up.one"), ("feed.d", "up.one")], &claims("feed.d", "up.new")).1, 1);
}

fn reorg(x: &Scenario, id: &str, source: &str, upstream: &str, blocks: &[&str], tick: i64) -> Record {
    let head = x.records.iter().filter_map(Draft::chain).find(|c| c.source == "node.x" && c.first_known_at.ms > at(tick).ms).unwrap();
    let c = Chain {
        id: id.into(),
        event: ChainEvent::Reorg,
        source: source.into(),
        upstream: Some(upstream.into()),
        basis: if source == "replay.local" { Basis::Linked } else { Basis::Reported },
        ancestor: Some(head.block.number - 3),
        orphaned: blocks.iter().map(|b| dsi_anomaly::synthetic::hash(b)).collect(),
        ..head.clone()
    };
    Draft::Chain(c).read().unwrap()
}
#[test]
fn one_report_asks_for_evidence_and_never_confirms_a_reorganization() {
    let x = quiet_tape(TRIO);
    let after = |reports: &[(&str, &str, &str, &[&str])], until: i64| -> Vec<Report> {
        let records = x.read().unwrap();
        let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
        for (i, (id, source, up, blocks)) in reports.iter().enumerate() {
            m.push(reorg(&x, id, source, up, blocks, 3 + i64::try_from(i).unwrap()));
        }
        let mut last = vec![];
        m.advance(at(until), |s| last.clone_from(&s.reorganizations)).unwrap();
        last
    };
    let states = |r: &[Report]| r.iter().map(|x| x.state).collect::<Vec<_>>();
    let x1 = ("r1", "node.x", "up.nodes-x", &["b1"][..]);
    let one = after(&[x1], 8);
    assert_eq!((states(&one), &one[0].sources[..]), (vec!["evidence_requested"], &["node.x".to_owned()][..]));
    assert_eq!(states(&after(&[x1, ("r2", "node.x", "up.nodes-x", &["b1"]), ("r3", "node.x", "up.nodes-x", &["b1"])], 8)), ["evidence_requested"], "again");
    assert_eq!(states(&after(&[x1, ("r2", "node.x", "up.other", &["b1"])], 8)), ["evidence_requested"], "one source under two names");
    assert_eq!(states(&after(&[x1, ("r2", "node.y", "up.nodes-x", &["b1"])], 8)), ["evidence_requested"], "it names the same upstream");
    assert_eq!(states(&after(&[x1, ("r2", "node.y", "up.nodes-y", &["b2"])], 8)), ["evidence_requested"; 2], "another block");
    assert!(after(&[("r2", "node.unknown", "up.z", &["b1"])], 8).is_empty(), "a source that nobody calibrated");
    assert_eq!(
        states(&after(&[x1, ("r2", "node.y", "up.nodes-y", &["b1", "b2"])], 8)).iter().filter(|s| **s == "confirmed").count(),
        1,
        "only the shared block"
    );
    assert_eq!(states(&after(&[("r1", "replay.local", "up.self", &["b1"])], 8)), ["confirmed"], "our own replay of the headers");
    assert_eq!(after(&[x1], 13).len(), 1);
    assert!(after(&[x1], 15).is_empty(), "a report is closed after the hold");
}
#[test]
fn a_noisy_source_cannot_fill_the_memory_or_push_out_another_report() {
    let x = quiet_tape(TRIO);
    let records = x.read().unwrap();
    let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
    for i in 0..100 {
        m.push(reorg(&x, &format!("n{i:03}"), "node.x", "up.nodes-x", &[&format!("b{i}")], 3));
    }
    m.push(reorg(&x, "z", "node.y", "up.nodes-y", &["b0"], 3));
    let mut last = vec![];
    m.advance(at(6), |s| last.clone_from(&s.reorganizations)).unwrap();
    assert_eq!((m.held(), m.refused()["too_many_reports"], last.len()), ((0, 33), 68, 32));
    assert_eq!(last.iter().filter(|r| r.state == "confirmed").count(), 1);
}
#[test]
fn a_record_without_a_time_is_refused_and_gives_its_source_no_credit() {
    let x = quiet_tape(TRIO);
    let records = x.read().unwrap();
    let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
    m.prime(&records);
    for r in x.records.iter().filter(|r| r.known() > x.start.ms) {
        let mut v = r.to_value();
        if is(r, "feed.a") {
            v.as_object_mut().unwrap().remove("first_known_at");
        }
        assert_eq!(m.push_value(&v), !is(r, "feed.a"));
    }
    let mut last = None;
    m.advance(at(10), |s| last = Some(feed(s, "feed.a"))).unwrap();
    assert_eq!((last, m.refused()["malformed"]), (Some(FeedState::Silent), 80));
}

#[test]
fn the_order_of_arrival_repeats_and_restarts_do_not_change_what_is_said() {
    for family in ["random_gaps_outage", "repeats_only", "one_reorg_report"] {
        let t = tape(family, 11);
        let want = listen(&t, &policy(), |_| {});
        let records = t.scenario.read().unwrap();
        let rhythms = Rhythms::learn(&records, t.scenario.from, t.scenario.start, &policy()).unwrap();
        let mut late: Vec<Record> = records.iter().filter(|r| r.known() > t.scenario.start.ms).cloned().collect();
        for step in [1, 7, 60] {
            let mut m = Monitor::new(rhythms.clone(), policy(), t.scenario.start).unwrap();
            m.prime(&records);
            late.reverse();
            let mut i = 0;
            while m.digest() != want.digest() && i < 120 {
                i += step;
                // Everything is offered again in each round. What is decided is refused, and what waits is a repeat.
                late.iter().filter(|r| r.known() <= t.scenario.start.ms + (i + 9) * TICK).for_each(|r| {
                    m.push(r.clone());
                });
                m.advance(Time::at((t.scenario.start.ms + i * TICK).min(t.scenario.end.ms)), |_| {}).unwrap();
                let saved = m.snapshot().unwrap();
                m = Monitor::restore(rhythms.clone(), policy(), &saved).unwrap();
                assert_eq!(m.snapshot().unwrap(), saved, "a restart alone changes nothing");
            }
            assert_eq!(m.digest(), want.digest(), "{family}, restart every {step} ticks");
        }
    }
}
#[test]
fn a_later_record_never_changes_an_earlier_answer() {
    let t = tape("random_gaps_outage", 12);
    let mut all = vec![];
    listen(&t, &policy(), |s| all.push(s.clone()));
    let records = t.scenario.read().unwrap();
    for cut in [1, 30, 77] {
        let end = Time::at(t.scenario.start.ms + cut * TICK);
        let known: Vec<Record> = records.iter().filter(|r| r.known() <= end.ms).cloned().collect();
        let mut m = Monitor::new(Rhythms::learn(&known, t.scenario.from, t.scenario.start, &policy()).unwrap(), policy(), t.scenario.start).unwrap();
        m.prime(&known);
        known.into_iter().for_each(|r| {
            m.push(r);
        });
        let mut got = vec![];
        m.advance(end, |s| got.push(s.clone())).unwrap();
        assert_eq!(got[..], all[..usize::try_from(cut).unwrap()]);
    }
}
#[test]
fn an_altered_or_foreign_state_is_refused() {
    let t = tape("steady_quiet", 11);
    let records = t.scenario.read().unwrap();
    let (from, start) = (t.scenario.from, t.scenario.start);
    let rhythms = Rhythms::learn(&records, from, start, &policy()).unwrap();
    let m = Monitor::new(rhythms.clone(), policy(), start).unwrap();
    let saved = m.snapshot().unwrap();
    let restore = |r: &Rhythms, p: Policy, s: &str| code(Monitor::restore(r.clone(), p, s));
    let sealed = |from: &str, to: &str| {
        let [_, text]: [String; 2] = serde_json::from_str(&saved).unwrap();
        let text = text.replacen(from, to, 1);
        serde_json::to_string(&[dsi_replay::canonical::sha256(text.as_bytes()), text]).unwrap()
    };
    assert_eq!(restore(&rhythms, policy(), &saved), "accepted");
    assert_eq!(restore(&rhythms, policy(), &saved.replacen("\\\"decided\\\":", "\\\"decided\\\":1", 1)), "snapshot_damaged");
    assert_eq!(restore(&rhythms, policy(), "{}"), "snapshot_damaged");
    assert_eq!(restore(&rhythms, policy(), &sealed("availability-state/1", "availability-state/2")), "snapshot_version");
    let slower = Policy { odds: 100, ..policy() };
    assert_eq!(restore(&rhythms, slower.clone(), &saved), "rhythms_of_other_policy");
    let other = Rhythms::learn(&records[..records.len() / 2], from, start, &policy()).unwrap();
    assert_eq!(restore(&other, policy(), &saved), if other.digest == rhythms.digest { "accepted" } else { "snapshot_of_other_rhythms" });
    let mut altered = rhythms.clone();
    altered.feeds.values_mut().next().unwrap().values_mut().next().unwrap().observed = None;
    let new = |r: Rhythms, at: Time| code(Monitor::new(r, policy(), at));
    assert_eq!(new(altered, start), "rhythms_altered");
    assert_eq!(new(rhythms.clone(), start.plus(1)), "bad_start");
    assert_eq!(new(rhythms, start.plus(-TICK)), "replay_overlaps_calibration");
    assert_eq!(code(Rhythms::learn(&records, start, start, &policy())), "bad_calibration_window");
}
#[test]
fn memory_stays_the_same_over_a_long_replay() {
    let x = quiet_tape(TRIO);
    let records = x.read().unwrap();
    let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
    let rows: Vec<&Draft> = x.records.iter().filter(|r| tick_of(r) == 1).collect();
    let mut sizes = BTreeMap::new();
    for i in 0..5_000_i64 {
        for r in &rows {
            let by = i * TICK;
            let moved = match r {
                Draft::Observation(o) => Draft::Observation(Observation {
                    id: format!("{}.{i}", o.id),
                    effective_at: o.effective_at.plus(by),
                    collected_at: o.collected_at.plus(by),
                    first_known_at: o.first_known_at.plus(by),
                    ..o.clone()
                }),
                Draft::Chain(c) => Draft::Chain(Chain {
                    id: format!("{}.{i}", c.id),
                    block: dsi_anomaly::observation::Block { number: c.block.number + i * 5, ..c.block.clone() },
                    collected_at: c.collected_at.plus(by),
                    first_known_at: c.first_known_at.plus(by),
                    ..c.clone()
                }),
            };
            m.push(moved.read().unwrap());
        }
        m.advance(at(i + 2), |s| {
            assert!(i < 1 || s.subjects[0].coverage == Coverage::Covered, "{i}");
        })
        .unwrap();
        if i % 1_000 == 999 {
            sizes.insert(i, (m.held(), m.snapshot().unwrap().len()));
        }
    }
    let (least, most) = (sizes.values().map(|s| s.1).min().unwrap(), sizes.values().map(|s| s.1).max().unwrap());
    assert!(most - least < 100, "{sizes:?}");
}
#[test]
fn the_tapes_say_what_they_claim() {
    for f in tapes::DEVELOPMENT.iter().chain(tapes::HELD_OUT) {
        let t = tape(f, 1);
        assert!(!t.scenario.read().unwrap().is_empty(), "{f}: every record is well formed");
        assert_eq!(t.fork != Reorg::None, f.contains("reorg"), "{f}");
        for g in t.gone.iter().filter(|g| g.kind == tapes::Kind::Silent) {
            let here = |o: &&Observation| {
                o.subject == g.subject && o.provider == g.feed && !(o.effective_at.ms < at_of(&t, g.from) || o.effective_at.ms >= at_of(&t, g.to))
            };
            assert_eq!(t.scenario.records.iter().filter_map(Draft::reading).filter(here).count(), 0, "{f} {g:?}");
        }
    }
}
fn at_of(t: &tapes::Tape, i: i64) -> i64 {
    t.scenario.start.ms + i * TICK
}
