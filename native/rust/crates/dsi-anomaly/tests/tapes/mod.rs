//! Tapes for the availability monitor, with the truth about each feed (#229).
//!
//! The author of the monitor wrote them too, so they are no blind test. They
//! were written before the operating point was scored on them, and
//! `HELD_OUT` was not looked at while it was chosen. See
//! `migration/domain/monitoring/availability.md`.
#![allow(dead_code)] // each user takes some of it
pub mod study;

use super::sets::{Draws, Family, Fork, Names, ONE, TRIO, TWO, blank, during, forks, idle, level, older, phase, reading, recalled, stop, when};
use dsi_anomaly::observation::{Chain, Draft, Observation, Status, Time};
use dsi_anomaly::synthetic::{BLOCK, Clock, Plan, Scenario, Spot, TICK};

pub const TICKS: i64 = 120;
const NODES: Names = &[("node.x", "up.nodes-x"), ("node.y", "up.nodes-y")];
const FOUR: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.d", "up.one")];

/// One feed that was not available on one subject, from tick `from` to before `to`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Gone {
    pub subject: &'static str,
    pub feed: &'static str,
    pub from: i64,
    pub to: i64,
    pub kind: Kind,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Kind {
    Silent,
    NoValue,
    Stale,
}
/// What really happened to the chain.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reorg {
    None,
    /// Reported by one source, or by several that are not independent, or for different blocks.
    Unconfirmed,
    /// Reported by two independent sources for the same blocks.
    Confirmed,
}
pub struct Tape {
    pub scenario: Scenario,
    pub gone: Vec<Gone>,
    pub fork: Reorg,
    /// Tick of the first report.
    pub heard: i64,
}

/// Looked at while the operating point was chosen.
pub const DEVELOPMENT: &[&str] =
    &["steady_quiet", "steady_outage", "random_gaps_quiet", "random_gaps_outage", "slow_mixed_outage", "repeats_only", "one_reorg_report"];
/// First scored after the policy and the guardrails were committed.
pub const HELD_OUT: &[&str] = &[
    "asynchronous_quiet",
    "asynchronous_outage",
    "short_resets",
    "quiet_hours",
    "outage_in_quiet_hours",
    "no_value_answers",
    "corrections_while_silent",
    "mirrors_dark",
    "all_feeds_dark",
    "total_silence",
    "chain_stands_feeds_dark",
    "level_jump",
    "two_outages_and_recovery",
    "removed_source",
    "late_and_out_of_order",
    "burst_gaps_quiet",
    "outage_in_the_window",
    "mirrored_reorg_reports",
    "reorg_reports_of_other_blocks",
    "two_reorg_reports",
];
pub const DEV_SEEDS: [u32; 6] = [11, 12, 13, 14, 15, 16];
pub const FRESH_SEEDS: [u32; 10] = [70_001, 70_002, 70_003, 70_004, 70_005, 70_006, 70_007, 70_008, 70_009, 70_010];

fn gone(subjects: &[&'static str], feeds: &[&'static str], from: i64, to: i64, kind: Kind) -> Vec<Gone> {
    subjects.iter().flat_map(|s| feeds.iter().map(move |f| Gone { subject: s, feed: f, from, to, kind })).collect()
}
/// Drops a share of the readings at random. The share is drawn for each feed.
fn thin(r: &Draws, lo: i64, hi: i64) -> impl Fn(&Spot<'_>) -> bool + 'static {
    let r = Draws(r.0.clone());
    move |x| r.get(0, 99, format!("thin|{}|{}|{}", x.subject, x.provider, x.i)) < r.get(lo, hi, format!("share|{}", x.provider))
}
fn keep_when(f: impl Fn(&Spot<'_>) -> bool + 'static) -> Option<dsi_anomaly::synthetic::OnReading<'static>> {
    reading(move |o, x| if f(x) { vec![o] } else { vec![] })
}
fn silent_heads(s: i64, e: i64) -> Option<dsi_anomaly::synthetic::OnChain<'static>> {
    super::sets::heads(move |h, x| if during(x.i, s, e) { vec![] } else { vec![h] })
}
fn report(source: &'static str, upstream: &str, at: i64, heard: i64, fork: &str) -> impl Fn(&Clock) -> Draft + 'static {
    let (upstream, fork) = (upstream.to_owned(), fork.to_owned());
    move |clock| {
        let Draft::Chain(c) = (Fork { source, linked: false, at, depth: 4, heard, waits: [3_000, 4_000] }).report(clock, "net.synthetic") else {
            unreachable!()
        };
        let orphaned = (0..4).map(|k| clock.fork(clock.tick(at) - (4 - k) * BLOCK, &fork).hash).collect();
        Draft::Chain(Chain { upstream: Some(upstream.clone()), orphaned, ..c })
    }
}

/// Builds one tape. `seed` decides every number, and the family only the kind of trouble.
#[allow(clippy::too_many_lines)] // one arm for each family
pub fn tape(family: &'static str, seed: u32) -> Tape {
    let key = format!("availability|{family}|{seed}");
    let r = Draws(key.clone());
    let s = r.get(25, 45, "start");
    let e = s + r.get(15, 30, "length");
    let (mut lost, mut fork, mut heard) = (vec![], Reorg::None, 0);
    let mut habit = None;
    let mut head_habit = None;
    let with = |calibration, providers: Names| Plan { calibration, providers: providers.to_vec(), sources: NODES.to_vec(), ..Plan::default() };
    let hit = ["feed.a", "feed.b", "feed.c"][usize::try_from(r.get(0, 2, "who")).unwrap()];
    let cut = move |x: &Spot<'_>| x.provider == hit && x.during(s, e);
    let everybody = [ONE, TWO];
    let plan = match family {
        "steady_quiet" => with(120, FOUR),
        "steady_outage" => {
            lost = gone(&everybody, &[hit], s, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !cut(x)), ..with(120, TRIO) }
        }
        "random_gaps_quiet" => {
            let thin = thin(&r, 5, 45);
            habit = keep_when(move |x| !thin(x));
            with(240, TRIO)
        }
        "random_gaps_outage" => {
            let thin = thin(&r, 5, 45);
            habit = keep_when(move |x| !thin(x));
            lost = gone(&everybody, &[hit], s, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !cut(x)), ..with(240, TRIO) }
        }
        "slow_mixed_outage" => {
            let every = r.get(2, 4, "every");
            habit = keep_when(move |x| x.provider != hit || phase(x.i, every) == 0);
            // A reading that was never due is not missing: the outage begins with the first one that was.
            let first = (s..).find(|i| phase(*i, every) == 0).unwrap();
            let e = first + 8 * every;
            lost = gone(&everybody, &[hit], first, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !(x.provider == hit && x.during(first, e))), ..with(240, TRIO) }
        }
        "repeats_only" => {
            lost = gone(&everybody, &[hit], s, e, Kind::Stale);
            Plan { reading: recalled(move |o, x, past| if cut(x) { older(o, past.at(x, s - 1)) } else { o }), ..with(120, TRIO) }
        }
        "one_reorg_report" => {
            (fork, heard) = (Reorg::Unconfirmed, s);
            Plan { extra: forks(vec![Fork { source: "node.x", linked: false, at: s, depth: 4, heard: s, waits: [3_000, 4_000] }]), ..with(120, TRIO) }
        }
        "asynchronous_quiet" | "asynchronous_outage" => {
            let every: Vec<(i64, i64)> = (0..3).map(|k| (r.get(1, 5, format!("every|{k}")), r.get(0, 4, format!("phase|{k}")))).collect();
            let of = move |p: &str| every[["feed.a", "feed.b", "feed.c"].iter().position(|x| *x == p).unwrap()];
            let (n, at) = of(hit);
            habit = keep_when(move |x| phase(x.i - of(x.provider).1, of(x.provider).0) == 0);
            if family == "asynchronous_outage" {
                let first = (s..).find(|i| phase(*i - at, n) == 0).unwrap();
                let e = first + 9 * n;
                lost = gone(&everybody, &[hit], first, e, Kind::Silent);
                Plan { reading: keep_when(move |x| !(x.provider == hit && x.during(first, e))), ..with(300, TRIO) }
            } else {
                with(300, TRIO)
            }
        }
        "short_resets" => {
            // One or two readings are lost now and then, before the start and after it.
            let r = Draws(key.clone());
            habit = keep_when(move |x| {
                let block = x.i.div_euclid(20);
                let from = r.get(0, 16, format!("at|{}|{block}", x.provider));
                !during(phase(x.i, 20), from, from + r.get(1, 2, format!("long|{}|{block}", x.provider)))
            });
            with(240, TRIO)
        }
        "quiet_hours" => Plan { reading: when(move |x| x.during(s, e), |o, _| idle(o)), ..with(120, TRIO) },
        "outage_in_quiet_hours" => {
            let (from, to) = (s + 5, s + 20);
            lost = gone(&everybody, &[hit], from, to, Kind::Silent);
            let reading = reading(move |o, x| {
                if x.provider == hit && x.during(from, to) {
                    vec![]
                } else if x.during(s, s + 40) {
                    vec![idle(o)]
                } else {
                    vec![o]
                }
            });
            Plan { reading, ..with(120, TRIO) }
        }
        "no_value_answers" => {
            lost = gone(&everybody, &[hit], s, e, Kind::NoValue);
            Plan { reading: when(cut, |o, _| blank(o, Status::Unavailable, "endpoint_down")), ..with(120, TRIO) }
        }
        "corrections_while_silent" => {
            lost = gone(&everybody, &[hit], s, e, Kind::Stale);
            // The feed says nothing new and sends corrections of old readings.
            let reading = recalled(move |o, x, past| {
                if !cut(x) {
                    return o;
                }
                let old = past.at(x, s - 1 - phase(x.i, 4));
                let nth = x.i - s + 1;
                let earlier = if nth <= 4 { old.id.clone() } else { format!("{}.r{}", old.id, nth - 4) };
                Observation {
                    id: format!("{}.r{nth}", old.id),
                    revision: nth,
                    correction_of: Some(earlier),
                    correction_reason: Some("source_restatement".into()),
                    collected_at: o.collected_at,
                    first_known_at: o.first_known_at,
                    ..old.clone()
                }
            });
            Plan { reading, ..with(120, TRIO) }
        }
        "mirrors_dark" => {
            lost = gone(&everybody, &["feed.a", "feed.d"], s, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !(x.upstream == "up.one" && x.during(s, e))), ..with(120, FOUR) }
        }
        "all_feeds_dark" => {
            lost = gone(&everybody, &["feed.a", "feed.b", "feed.c"], s, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !x.during(s, e)), ..with(120, TRIO) }
        }
        "total_silence" => {
            lost = gone(&everybody, &["feed.a", "feed.b", "feed.c"], s, e, Kind::Silent);
            head_habit = silent_heads(s, e);
            Plan { reading: keep_when(move |x| !x.during(s, e)), ..with(120, TRIO) }
        }
        "chain_stands_feeds_dark" => {
            lost = gone(&everybody, &["feed.a", "feed.b", "feed.c"], s, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !x.during(s, e)), heads: stop(s, e, None), ..with(120, TRIO) }
        }
        "level_jump" => {
            let jump = r.get(30_000, 90_000, "jump");
            Plan { level: level(move |i, _| if i >= s { jump } else { 0 }), ..with(120, TRIO) }
        }
        "two_outages_and_recovery" => {
            let (a, b) = ((s, s + 10), (s + 30, s + 45));
            lost = [gone(&everybody, &[hit], a.0, a.1, Kind::Silent), gone(&everybody, &[hit], b.0, b.1, Kind::Silent)].concat();
            Plan { reading: keep_when(move |x| !(x.provider == hit && (x.during(a.0, a.1) || x.during(b.0, b.1)))), ..with(120, TRIO) }
        }
        "removed_source" => {
            lost = gone(&everybody, &[hit], s, TICKS, Kind::Silent);
            Plan { reading: keep_when(move |x| !(x.provider == hit && x.i >= s)), ..with(120, TRIO) }
        }
        "late_and_out_of_order" => {
            // Every reading comes, and some come after younger ones.
            let r = Draws(key.clone());
            habit = when(
                |_| true,
                move |o, x| {
                    let late = if r.get(0, 9, format!("is|{}|{}|{}", x.subject, x.provider, x.i)) < 2 {
                        r.get(60, 170, format!("by|{}|{}|{}", x.subject, x.provider, x.i))
                    } else {
                        0
                    };
                    Observation { first_known_at: o.first_known_at.plus(late * 1_000), ..o }
                },
            );
            with(240, TRIO)
        }
        "burst_gaps_quiet" => {
            // Gaps of 6 to 9 readings now and then. No share of single misses explains them.
            let r = Draws(key.clone());
            habit = keep_when(move |x| {
                let block = x.i.div_euclid(40);
                let from = r.get(0, 28, format!("at|{}|{block}", x.provider));
                !during(phase(x.i, 40), from, from + r.get(6, 9, format!("long|{}|{block}", x.provider)))
            });
            with(400, TRIO)
        }
        "outage_in_the_window" => {
            habit = keep_when(move |x| !(x.provider == hit && x.during(-80, -55)));
            lost = gone(&everybody, &[hit], s, e, Kind::Silent);
            Plan { reading: keep_when(move |x| !cut(x)), ..with(120, TRIO) }
        }
        "mirrored_reorg_reports" | "reorg_reports_of_other_blocks" | "two_reorg_reports" => {
            heard = s;
            fork = if family == "two_reorg_reports" { Reorg::Confirmed } else { Reorg::Unconfirmed };
            let second = match family {
                // The second node says itself that it asks the first one's upstream.
                "mirrored_reorg_reports" => report("node.y", "up.nodes-x", s, s + 1, "old"),
                "two_reorg_reports" => report("node.y", "up.nodes-y", s, s + 1, "old"),
                _ => report("node.y", "up.nodes-y", s, s + 1, "third"),
            };
            let first = report("node.x", "up.nodes-x", s, s, "old");
            Plan { extra: Some(Box::new(move |clock| vec![first(clock), second(clock)])), ..with(120, TRIO) }
        }
        other => panic!("{other}"),
    };
    let start = Time::at(super::sets::at("2026-06-01T00:00:00Z") + i64::from(seed % 1_000) * 1_440 * TICK);
    let whole = Family { subjects: &[ONE, TWO], plan, habit, head_habit, ..Family::default() };
    Tape { scenario: whole.build(family, &key, "net.synthetic", start, TICKS, true), gone: lost, fork, heard }
}
