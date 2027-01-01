//! The availability monitor (#229): rhythms, two clocks, time without records, reorganizations and restarts.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::cast_possible_truncation)] // a test may fail loudly
mod sets;
mod tapes;
use dsi_anomaly::availability::{Contrast, Coverage, FeedState, Monitor, Policy, Report, Rhythm, Rhythms, Said};
use dsi_anomaly::observation::{Basis, Chain, ChainEvent, Draft, Observation, Record, Status, Time};
use dsi_anomaly::synthetic::{Frame, Plan, Scenario, TICK, world};
use sets::{ONE, TRIO};
use std::collections::BTreeMap;
use tapes::study::{challenger, listen, manifest, score};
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

fn gappy_until(n: i64) -> Vec<i64> {
    (0..n).filter(|i| i % 4 != 3).collect()
}
#[test]
fn a_repeated_report_belongs_to_the_observation_rhythm_only() {
    let mut x = quiet_tape(TRIO);
    let mut last = BTreeMap::new();
    for r in &mut x.records {
        let odd = tick_of(r) % 2 != 0;
        if let Draft::Observation(o) = r {
            if odd {
                *o = last.get(&o.provider).map_or_else(|| o.clone(), |past| sets::older(o.clone(), past));
            } else {
                last.insert(o.provider.clone(), o.clone());
            }
        }
    }
    let r = Rhythms::learn(&x.read().unwrap(), x.from, x.start, &policy()).unwrap();
    let f = &r.feeds.values().next().unwrap()["feed.a"];
    assert_eq!([&f.observed, &f.event].map(|x| x.as_ref().unwrap().cadence), [1, 2]);
}
#[test]
fn a_rhythm_allows_as_many_misses_as_the_source_usually_has() {
    let learn = |ticks: &[i64]| Rhythm::learn(ticks, &policy());
    let every = |n: i64, count: i64| (0..count).map(|i| i * n).collect::<Vec<_>>();
    assert_eq!(learn(&every(1, 120)), Some(Rhythm { cadence: 1, expected: 119, missed: 0, limit: 3 }));
    assert_eq!(learn(&every(5, 40)).unwrap().limit, 15, "three readings of its own");
    // A few early readings do not change the usual distance.
    assert_eq!(learn(&[2, 3, 4].into_iter().chain((1..40).map(|i| i * 5)).collect::<Vec<_>>()).unwrap().cadence, 5);
    // The longest usual gap is exactly the limit, so nothing is added to it.
    let edge: Vec<i64> = gappy_until(400).into_iter().filter(|i| !(202..=207).contains(i)).collect();
    assert_eq!((edge.windows(2).map(|w| w[1] - w[0]).max(), learn(&edge).map(|r| r.limit)), (Some(7), Some(7)));
    // Without a miss in n readings the share counts as 1 in n + 2. 21 cubed is below 10,000 and 22 cubed is above it.
    assert_eq!([19, 20].map(|n| learn(&every(1, n + 1)).map(|r| (r.expected, r.limit))), [Some((19, 4)), Some((20, 3))]);
    // One miss in 18 readings counts as 2 in 20: a tenth, and exactly 1 in 10,000 after four.
    let one_gap: Vec<i64> = (0..19).filter(|i| *i != 9).collect();
    assert_eq!(learn(&one_gap).map(|r| (r.expected, r.missed, r.limit)), Some((18, 1, 4)));
    // One of four is missing: 0.25 to the seventh is the first below one in ten thousand.
    let gappy = gappy_until(400);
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
    let least = Policy { tick_ms: 1, least_missed: 1, odds: 2, least_expected: 3, most_missed: 1, blanks: 1, hold_ticks: 1, skew_ms: 0 };
    assert_eq!(code(least.checked()), "accepted");
    assert_eq!(code(Policy { odds: 1 << 30, ..policy() }.checked()), "accepted");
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
fn a_feed_that_was_silent_before_the_start_gets_no_new_credit() {
    let x = quiet_tape(TRIO);
    let kept: Vec<Record> = x.read().unwrap().into_iter().filter(|r| !is(r, "feed.a") || tick_of(r) < -10).collect();
    let rhythms = Rhythms::learn(&kept, x.from, x.start, &policy()).unwrap();
    let first = |prime: bool| {
        let mut m = Monitor::new(rhythms.clone(), policy(), x.start).unwrap();
        if prime {
            m.prime(&kept);
        }
        let mut out = None;
        m.advance(at(1), |s| out = Some(feed(s, "feed.a"))).unwrap();
        out.unwrap()
    };
    assert_eq!((first(true), first(false)), (FeedState::Silent, FeedState::Reporting));
}
#[test]
fn a_record_counts_from_the_tick_at_which_it_was_known() {
    let x = quiet_tape(TRIO);
    let one = x.records.iter().filter_map(Draft::reading).find(|o| o.provider == "feed.a" && o.first_known_at.ms > at(20).ms).unwrap();
    // feed.a says one thing at tick 20 and nothing else, so it is silent from tick 4 to that moment.
    for (known, want) in [(0, FeedState::Reporting), (1, FeedState::Silent)] {
        let moment = at(20).plus(known);
        let r = Draft::Observation(Observation { effective_at: at(20), collected_at: at(20), first_known_at: moment, ..one.clone() });
        let id = one.id.clone();
        let all = run(
            &x,
            move |d| {
                if d.id() == id {
                    vec![r.clone()]
                } else if is(d, "feed.a") {
                    vec![]
                } else {
                    same(d)
                }
            },
            21,
        )
        .0;
        assert_eq!([feed(&all[18], "feed.a"), feed(&all[19], "feed.a"), feed(&all[20], "feed.a")], [FeedState::Silent, want, FeedState::Reporting]);
    }
}
#[test]
fn the_number_of_sources_is_limited() {
    let x = quiet_tape(TRIO);
    let one = x.records.iter().find_map(Draft::reading).unwrap();
    let many = |n: usize| {
        let of = |i: usize| Draft::Observation(Observation { id: format!("o{i}"), provider: format!("feed.n{i}"), ..one.clone() }).read().unwrap();
        code(Rhythms::learn(&(0..n).map(of).collect::<Vec<_>>(), x.from, x.start, &policy()))
    };
    assert_eq!((many(4_096), many(4_097)), ("accepted", "too_many_sources"));
}
/// All feeds stop at the start, and the chain sources do what `f` says. Returns the contrast at each tick from 11 to 16.
fn contrasts(x: &Scenario, f: impl Fn(&Chain) -> Vec<Chain>) -> Vec<Option<Contrast>> {
    let all = run(x, |r| r.chain().map_or(vec![], |c| f(c).into_iter().map(Draft::Chain).collect()), 16).0;
    all[10..].iter().map(|s| s.subjects[0].contrast).collect()
}
#[test]
fn the_chain_is_silent_or_stands_only_after_its_own_limit() {
    let x = quiet_tape(TRIO);
    let last = |source: &str| {
        x.records
            .iter()
            .filter_map(Draft::chain)
            .rfind(|c| c.event == ChainEvent::Head && c.source == source && c.first_known_at.ms <= at(10).ms)
            .unwrap()
            .clone()
    };
    let (moves, nothing, stands) = (Some(Contrast::ChainMoves), Some(Contrast::NothingArrives), Some(Contrast::ChainStands));
    let stop = |c: &Chain| if c.first_known_at.ms <= at(10).ms { vec![c.clone()] } else { vec![] };
    assert_eq!(contrasts(&x, stop), [moves, moves, moves, nothing, nothing, nothing], "last heard at tick 10, limit 3");
    let repeat = |c: &Chain| {
        let old = last(&c.source);
        if c.first_known_at.ms <= at(10).ms { vec![c.clone()] } else { vec![Chain { block: old.block.clone(), effective_at: old.effective_at, ..c.clone() }] }
    };
    assert_eq!(contrasts(&x, repeat), [moves, moves, moves, stands, stands, stands]);
    // A finalized mark arrives and says nothing about the newest block.
    let marks = |c: &Chain| if c.event == ChainEvent::Head { vec![] } else { vec![c.clone()] };
    assert!(x.records.iter().filter_map(Draft::chain).any(|c| c.event == ChainEvent::Finalized && c.first_known_at.ms > START.ms));
    assert_eq!(contrasts(&x, marks), [nothing; 6]);
}
#[test]
fn a_chain_source_without_a_rhythm_leaves_the_cause_open() {
    let mut x = quiet_tape(TRIO);
    let rare: Vec<Draft> = x.records.iter().filter(|r| is(r, "node.x")).take(4).cloned().collect();
    x.records
        .extend(rare.into_iter().filter_map(|r| r.chain().cloned()).map(|c| Draft::Chain(Chain { id: format!("{}.z", c.id), source: "node.z".into(), ..c })));
    assert_eq!(contrasts(&x, |_| vec![]), [Some(Contrast::Unknown); 6]);
}
#[test]
fn a_full_buffer_refuses_new_records_and_takes_repeats() {
    let x = quiet_tape(TRIO);
    let records = x.read().unwrap();
    let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
    let one = x.records.iter().filter_map(Draft::reading).find(|o| o.first_known_at.ms > START.ms).unwrap();
    let nth = |i: usize| Draft::Observation(Observation { id: format!("o{i}"), ..one.clone() }).read().unwrap();
    assert!((0..20_000).all(|i| m.push(nth(i))));
    assert_eq!((m.push(nth(20_000)), m.push(nth(7)), m.held().0, m.refused()["buffer_full"]), (false, true, 20_000, 1));
}
#[test]
fn only_heads_make_a_chain_source() {
    let x = quiet_tape(TRIO);
    let nodes = |keep: fn(&Draft) -> bool| {
        let records: Vec<Record> = x.records.iter().filter(|r| keep(r)).map(|r| r.read().unwrap()).collect();
        Rhythms::learn(&records, x.from, x.start, &policy()).unwrap().nodes
    };
    let heads = nodes(|r| r.chain().is_none_or(|c| c.event == ChainEvent::Head));
    assert_eq!((heads["net.synthetic"].len(), nodes(|_| true) == heads), (2, true));
    assert!(nodes(|r| r.chain().is_none_or(|c| c.event != ChainEvent::Head)).is_empty(), "a finalized mark says nothing about the newest block");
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
fn shadow_quorum_includes_aliases_of_a_silent_relay() {
    let x = quiet_tape(&[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.one")]);
    let (_, m) = run(
        &x,
        |r| match r {
            Draft::Observation(o) if o.provider == "feed.c" => match tick_of(r) {
                1 => vec![Draft::Observation(Observation { upstream: Some("up.two".into()), ..o.clone() })],
                2 => same(r),
                _ => vec![],
            },
            _ => same(r),
        },
        9,
    );
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let shadow = m.shadow(&key).unwrap();
    assert_eq!(shadow.feed_groups, 1);
    assert_eq!(shadow.coverage, Coverage::InsufficientQuorum);
    let relay = shadow.feeds.iter().find(|f| f.source == "feed.c").unwrap();
    assert_eq!(relay.status, FeedState::Silent);
    assert!(relay.last.as_ref().unwrap().known_at.ms < shadow.at.ms);
}

#[test]
fn shadow_withholds_quorum_if_source_lineage_exceeds_the_checkpoint_bound() {
    let x = quiet_tape(TRIO);
    let (_, m) = run(
        &x,
        |r| match r {
            Draft::Observation(o) if o.provider == "feed.a" && tick_of(r) <= 9 => {
                vec![Draft::Observation(Observation { upstream: Some(format!("alternate.{}", tick_of(r))), ..o.clone() })]
            }
            _ => same(r),
        },
        10,
    );
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let observed = m.shadow(&key).unwrap();
    assert_eq!((observed.feed_groups, observed.node_groups, observed.advancing_groups), (0, 0, 0));
    assert!(observed.unresolved.contains(&"more_complete_replay"));
    let rhythms = Rhythms::learn(&x.read().unwrap(), x.from, x.start, &policy()).unwrap();
    let copy = Monitor::restore(rhythms, policy(), &m.snapshot().unwrap()).unwrap();
    assert_eq!(copy.shadow(&key).unwrap(), observed);
}

#[test]
fn a_dated_correction_retracts_evidence_without_counting_as_a_new_poll() {
    let x = quiet_tape(TRIO);
    let (_, mut m) = run(&x, |r| if is(r, "feed.a") && tick_of(r) > 3 { vec![] } else { same(r) }, 4);
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let before = m.shadow(&key).unwrap();
    let feed = &before.feeds[0];
    assert_eq!(feed.status, FeedState::Reporting);
    let original = x.records.iter().filter_map(Draft::reading).find(|o| o.id == feed.progress.as_ref().unwrap().id).unwrap();
    let correction = |id: &str, parent: &str, revision, effective_at, known, retract| {
        let mut o = Observation {
            id: id.into(),
            effective_at,
            collected_at: known,
            first_known_at: known,
            revision,
            correction_of: Some(parent.into()),
            correction_reason: Some("verified_correction".into()),
            ..original.clone()
        };
        if retract {
            o.status = Status::Missing;
            o.value = None;
            o.missing_reason = Some("withdrawn_value".into());
        }
        Draft::Observation(o).read().unwrap()
    };
    assert!(m.push(correction("other-date", &original.id, 1, at(2), at(4).plus(1), true)));
    assert!(m.push(correction("retract", &original.id, 1, original.effective_at, at(6), true)));
    assert!(m.push(correction("repair", "retract", 2, original.effective_at, at(7), false)));
    m.advance(at(5), |_| {}).unwrap();
    assert_eq!(m.shadow(&key).unwrap().feeds[0], *feed);
    m.advance(at(6), |_| {}).unwrap();
    let withdrawn = m.shadow(&key).unwrap();
    let feed = &withdrawn.feeds[0];
    assert_eq!(feed.status, FeedState::MissingObservation);
    let proof = feed.progress.as_ref().unwrap();
    assert_eq!((proof.id.as_str(), proof.event_at, proof.known_at), ("retract", original.effective_at, at(6)));

    let rhythms = Rhythms::learn(&x.read().unwrap(), x.from, x.start, &policy()).unwrap();
    let mut restored = Monitor::restore(rhythms, policy(), &m.snapshot().unwrap()).unwrap();
    m.advance(at(9), |_| {}).unwrap();
    restored.advance(at(9), |_| {}).unwrap();
    let repaired = m.shadow(&key).unwrap();
    assert_eq!(restored.shadow(&key).unwrap(), repaired);
    assert_eq!(repaired.feeds[0].status, FeedState::StaleReport);
    assert_eq!(repaired.feeds[0].progress.as_ref().unwrap().id, "repair");
    m.advance(at(14), |_| {}).unwrap();
    assert_eq!(m.shadow(&key).unwrap().feeds[0].status, FeedState::Silent);
}

#[test]
fn simultaneous_mirrored_outage_and_empty_feed_are_scoped_until_recovery() {
    let x = quiet_tape(sets::PAIRED);
    let (_, mut m) = run(
        &x,
        |r| match r {
            Draft::Observation(o) if (8..=15).contains(&tick_of(r)) => match o.provider.as_str() {
                "feed.a" | "feed.d" => vec![],
                "feed.b" => {
                    vec![Draft::Observation(Observation { status: Status::Missing, value: None, missing_reason: Some("source_missing".into()), ..o.clone() })]
                }
                _ => same(r),
            },
            _ => same(r),
        },
        14,
    );
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let outage = m.shadow(&key).unwrap();
    assert_eq!(
        outage.feeds.iter().map(|s| s.status).collect::<Vec<_>>(),
        [FeedState::Silent, FeedState::MissingObservation, FeedState::Reporting, FeedState::Silent,]
    );
    assert_eq!((outage.coverage, outage.feed_groups, outage.chain_progress), (Coverage::InsufficientQuorum, 1, "progress_observed"));
    assert_eq!(outage.shared_failure_groups, [vec!["feed:feed.a".to_owned(), "feed:feed.d".to_owned()]]);
    m.advance(at(18), |_| {}).unwrap();
    let recovered = m.shadow(&key).unwrap();
    assert_eq!((recovered.coverage, recovered.feed_groups), (Coverage::Covered, 3));
    assert!(recovered.unresolved.is_empty());
}

#[test]
fn delayed_observations_and_future_dated_heads_cannot_show_current_progress() {
    let x = quiet_tape(TRIO);
    let (_, mut m) = run(
        &x,
        |r| match r {
            Draft::Observation(o) if o.provider == "feed.a" && tick_of(r) > 3 => {
                vec![Draft::Observation(Observation { effective_at: o.effective_at.plus(-6 * TICK), ..o.clone() })]
            }
            Draft::Chain(c) if c.source == "node.x" && c.event == ChainEvent::Head && (4..=13).contains(&tick_of(r)) => {
                let mut future = c.clone();
                future.block.time = c.first_known_at.plus(TICK);
                vec![Draft::Chain(future)]
            }
            _ => same(r),
        },
        13,
    );
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let aged = m.shadow(&key).unwrap();
    assert_eq!(aged.feeds[0].status, FeedState::StaleReport);
    assert_eq!(aged.nodes[0].status, FeedState::Silent);
    assert_eq!(aged.chain_progress, "insufficient_quorum");
    assert!(aged.nodes[0].last.as_ref().unwrap().known_at.ms < at(4).ms);
    m.advance(at(16), |_| {}).unwrap();
    assert_eq!(m.shadow(&key).unwrap().chain_progress, "progress_observed");
}

#[test]
fn shadow_classifies_distinct_empty_polls_even_when_their_event_time_repeats() {
    let x = quiet_tape(TRIO);
    let missing = |r: &Draft| match r {
        _ if tick_of(r) > 4 => vec![],
        Draft::Observation(o) if o.provider == "feed.a" && (3..=4).contains(&tick_of(r)) => {
            let mut o = o.clone();
            o.effective_at = at(2);
            o.status = Status::Missing;
            o.value = None;
            o.missing_reason = Some("source_missing".into());
            vec![Draft::Observation(o)]
        }
        _ => same(r),
    };
    let (_, m) = run(&x, missing, 5);
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let before = m.shadow(&key).unwrap();
    assert_eq!(before.feeds[0].status, FeedState::MissingObservation);
    let rhythms = Rhythms::learn(&x.read().unwrap(), x.from, x.start, &policy()).unwrap();
    let mut restarted = Monitor::restore(rhythms, policy(), &m.snapshot().unwrap()).unwrap();
    assert_eq!(restarted.shadow(&key).unwrap(), before);
    restarted.advance(at(12), |_| {}).unwrap();
    let after = restarted.shadow(&key).unwrap();
    assert_eq!(after.feeds[0].status, FeedState::Silent);
    assert_eq!(after.chain_progress, "insufficient_quorum");
}

#[test]
fn shadow_carries_refusals_and_cannot_reprime_a_completed_tick() {
    let x = quiet_tape(TRIO);
    let (_, mut m) = run(&x, same, 5);
    let key = x.records.iter().find_map(Draft::reading).unwrap().subject_key();
    let before = m.shadow(&key).unwrap();
    m.prime(&x.read().unwrap());
    assert!(!m.push_value(&serde_json::json!({"type": "observation"})));
    let after = m.shadow(&key).unwrap();
    assert_eq!(after.availability_digest, before.availability_digest);
    assert_eq!(after.refusals["replay_already_started"], 1);
    assert_eq!(after.refusals["malformed"], 1);
    assert!(after.unresolved.contains(&"more_complete_replay"));
}

#[test]
fn shadow_distinguishes_corroboration_from_a_report_claiming_a_linked_replay() {
    let x = quiet_tape(TRIO);
    let records = x.read().unwrap();
    let mut m = Monitor::new(Rhythms::learn(&records, x.from, x.start, &policy()).unwrap(), policy(), x.start).unwrap();
    let claimed = reorg(&x, "claimed", "replay.local", "up.self", &["orphan"], 3);
    let a = reorg(&x, "a", "node.x", "up.nodes-x", &["orphan"], 3);
    let b = reorg(&x, "b", "node.y", "up.nodes-y", &["orphan"], 3);
    let key = records.iter().find_map(|r| r.reading()).unwrap().subject_key();
    assert!(m.push(claimed));
    m.advance(at(4), |_| {}).unwrap();
    let first = m.shadow(&key).unwrap();
    assert_eq!((first.removals[0].status, first.removals[0].groups), ("evidence_requested", 0));
    let offer = |m: &mut Monitor, record: &Record, i, replacement: Option<&str>| {
        let mut c = record.chain().unwrap().clone();
        c.first_known_at = at(i);
        c.collected_at = at(i);
        if let Some(h) = replacement {
            c.block.hash = dsi_anomaly::synthetic::hash(h);
        }
        assert!(m.push(Draft::Chain(c).read().unwrap()));
    };
    offer(&mut m, &a, 5, None);
    offer(&mut m, &b, 6, None);
    m.advance(at(6), |_| {}).unwrap();
    let later = m.shadow(&key).unwrap();
    assert_eq!((later.removals[0].status, later.removals[0].groups), ("corroborated_report", 2));
    assert!(later.unresolved.contains(&"verified_hash_linked_replay"));
    let claim = reorg(&x, "linked-conflict", "replay.local", "up.self", &["orphan"], 3);
    offer(&mut m, &claim, 7, Some("another-head"));
    m.advance(at(7), |_| {}).unwrap();
    assert_eq!(m.shadow(&key).unwrap().removals[0].status, "conflicting_reports");
    assert_eq!(first.removals[0].status, "evidence_requested");
}
#[test]
fn shadow_quorum_requires_consistent_replacement_header_coordinates() {
    let x = quiet_tape(TRIO);
    let records = x.read().unwrap();
    let rhythms = Rhythms::learn(&records, x.from, x.start, &policy()).unwrap();
    let key = records.iter().find_map(|r| r.reading()).unwrap().subject_key();
    let a = reorg(&x, "a", "node.x", "up.nodes-x", &["orphan"], 3);
    let b = reorg(&x, "b", "node.y", "up.nodes-y", &["orphan"], 3);
    let second = b.chain().unwrap();
    let replay = |second: Chain| {
        let mut m = Monitor::new(rhythms.clone(), policy(), x.start).unwrap();
        assert!(m.push(a.clone()));
        assert!(m.push(Draft::Chain(second).read().unwrap()));
        m.advance(at(4), |_| {}).unwrap();
        m
    };
    let consistent = replay(second.clone());
    assert_eq!(consistent.shadow(&key).unwrap().removals[0].status, "corroborated_report");

    let [_, state]: [String; 2] = serde_json::from_str(&consistent.snapshot().unwrap()).unwrap();
    let mut state: serde_json::Value = serde_json::from_str(&state).unwrap();
    for report in state["removals"].as_array_mut().unwrap() {
        report.as_object_mut().unwrap().remove("replacement_coordinates");
    }
    let old_text = serde_json::to_string(&state).unwrap();
    let old = serde_json::to_string(&[dsi_replay::canonical::sha256(old_text.as_bytes()), old_text]).unwrap();
    let legacy = Monitor::restore(rhythms.clone(), policy(), &old).unwrap();
    let old_view = legacy.shadow(&key).unwrap();
    let old_report = &old_view.removals[0];
    assert_eq!((old_report.status, old_report.groups, old_report.evidence.len()), ("evidence_requested", 0, 2));

    let mut height_conflict = second.clone();
    height_conflict.block.number += 1;
    let mut time_conflict = second.clone();
    time_conflict.block.time = time_conflict.block.time.plus(-1);
    for conflict in [height_conflict, time_conflict] {
        let m = replay(conflict);
        let restored = Monitor::restore(rhythms.clone(), policy(), &m.snapshot().unwrap()).unwrap();
        let view = m.shadow(&key).unwrap();
        assert_eq!(restored.shadow(&key).unwrap(), view);
        let removal = &view.removals[0];
        assert_eq!((removal.status, removal.groups, removal.evidence.len()), ("conflicting_reports", 1, 2));
        assert!(view.unresolved.contains(&"verified_hash_linked_replay"));
    }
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
    let mut digests = std::collections::BTreeSet::new();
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
            for i in (0..=120 / step).map(|n| (n + 1) * step) {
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
            assert!(digests.insert(m.digest().to_owned()) == (step == 1) && m.digest().len() == 64, "each tape has its own digest");
        }
    }
}
#[test]
fn a_restart_keeps_the_records_that_wait() {
    let t = tape("random_gaps_outage", 13);
    let want = listen(&t, &policy(), |_| {});
    let records = t.scenario.read().unwrap();
    let rhythms = Rhythms::learn(&records, t.scenario.from, t.scenario.start, &policy()).unwrap();
    let mut m = Monitor::new(rhythms.clone(), policy(), t.scenario.start).unwrap();
    m.prime(&records);
    records.into_iter().for_each(|r| {
        m.push(r);
    });
    let mut m = Monitor::restore(rhythms, policy(), &m.snapshot().unwrap()).unwrap();
    assert!(m.held().0 > 500);
    m.advance(t.scenario.end, |_| {}).unwrap();
    assert_eq!(m.digest(), want.digest());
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
    for version in ["availability-state/1", "availability-state/2"] {
        assert_eq!(restore(&rhythms, policy(), &sealed("availability-state/3", version)), "snapshot_version");
    }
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
    println!("5,000-tick monitor checkpoint samples (tick: ((waiting, removals), bytes)): {sizes:?}");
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

/// The frozen result of the study. The tapes were named before they were scored; see `availability.md`.
/// A debug build takes the first seed of each family and says so. The workflow `native-anomaly.yml` makes a release build.
#[test]
fn the_held_out_tapes_and_what_the_monitor_says_about_them_are_frozen() {
    let whole = !cfg!(debug_assertions);
    let seeds = if whole { &tapes::FRESH_SEEDS[..] } else { &tapes::FRESH_SEEDS[..1] };
    println!("held-out tapes checked: {} of {}", seeds.len() * tapes::HELD_OUT.len(), tapes::FRESH_SEEDS.len() * tapes::HELD_OUT.len());
    if whole {
        assert_eq!(manifest(tapes::DEVELOPMENT, &tapes::DEV_SEEDS), "60a3b6a97c4d9bb7a9a2da864f322e0a6f7c712e40aec0a73de1a4982f8e629a");
        assert_eq!(manifest(tapes::HELD_OUT, seeds), "8a3a3ce7f64851729af12a72e747062ef318e9d237243905ec8252e2613a6fb0");
    }
    let n = i64::try_from(seeds.len()).unwrap();
    let all = score(tapes::HELD_OUT, seeds, |t| challenger(t, &policy()));
    let s = &all["all"];
    assert_eq!((s.incidents, s.found, s.alarms, s.right, s.false_ticks, s.median()), (38 * n, 38 * n, 38 * n, 38 * n, 0, Some(4)));
    assert_eq!((s.unconfirmed, s.confirmed), ([2 * n, 2 * n, 0], [n, n]), "asked each time, confirmed only with two independent sources");
}
/// The two published families that the classifier was reported to miss.
#[test]
fn the_published_missed_cases_get_a_named_reason() {
    for (family, want_dark) in [("every_feed_dark", true), ("reorg_one_report", false)] {
        let set = sets::SETS.iter().find(|s| s.families.contains(&family)).unwrap();
        for seed in &set.seeds[..if cfg!(debug_assertions) { 2 } else { set.seeds.len() }] {
            let x = (set.scenario)(family, *seed, true);
            let t = tapes::Tape { scenario: x, gone: vec![], fork: Reorg::None, heard: 0 };
            let (mut dark, mut asked, mut confirmed) = (0, 0, 0);
            listen(&t, &policy(), |s| {
                dark += s.subjects.iter().filter(|x| x.coverage == Coverage::Dark).count();
                asked += s.reorganizations.iter().filter(|r| r.state == "evidence_requested").count();
                confirmed += s.reorganizations.iter().filter(|r| r.state == "confirmed").count();
            });
            assert_eq!((dark > 0, asked > 0, confirmed), (want_dark, !want_dark, 0), "{family} {seed}");
        }
    }
}
