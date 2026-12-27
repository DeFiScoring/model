//! Third set: 30 families, four seeds each. What is usual on a tape is apart from what goes wrong, so a tape can be built without its incident.
use super::{
    Case, DUO, FAR, FAR_NODES, Family, Fork, Names, ONE, PAIRED, QUARTET, Set, TRIO, TWO, accept, accepting, all, at, both, corrected, down, dropped, during,
    forks, heads, idle, label, level, mark, model, next, next_epoch, older, on_old, phase, put, reading, recalled, restate, scaled, slot, stop, when,
};
use dsi_anomaly::classify::Category::{
    ChainIncident, InsufficientEvidence, LegitimateChange, ModelRevision, ProviderIncident, Quiet, SharedUpstreamFailure, Unknown,
};
use dsi_anomaly::observation::{Completeness, Observation, Time};
use dsi_anomaly::synthetic::{BLOCK, Plan, Scenario, Spot, TICK};

pub const SET: Set = Set {
    name: "third",
    seeds: &[8117, 8291, 8447, 8623],
    scenario,
    families: &[
        "long_absence_two_returns",
        "small_error_among_five",
        "zero_instead_of_error",
        "one_lagging_replica",
        "two_answers_for_one_time",
        "five_minute_rough_feeds",
        "late_correction_shows_move",
        "failure_spreads_and_shrinks",
        "two_subjects_two_causes",
        "halt_then_mirrors_stay_down",
        "stall_here_outage_there",
        "reorg_leaves_one_behind",
        "half_on_new_model",
        "error_equal_to_new_model",
        "error_near_zero",
        "staircase_move",
        "reopens_at_new_level",
        "true_here_false_there",
        "heads_stop_feeds_go_on",
        "two_against_two",
        "dark_then_mirrors_stay_down",
        "spike_between_slow_readings",
        "second_source_just_joined",
        "rumour_then_confirmed",
        "quiet_constant_offset",
        "quiet_slow_blocks",
        "quiet_uneven_schedule",
        "quiet_routine_corrections",
        "quiet_node_behind",
        "quiet_regular_cycle",
    ],
};
const TICKS: i64 = 110;
fn scenario(family: &str, seed: u32, incident: bool) -> Scenario {
    let key = format!("third.{family}.{seed}");
    let r = super::Draws(key.clone());
    let s = r.get(18, 50, "onset");
    let e = s + r.get(14, 30, "length");
    let start = at("2026-10-02T06:00:00Z") + (slot(&SET, family, seed) * 940 + r.get(0, 500, "start")) * TICK;
    build(family, Case { s, e, r, incident }).build(family, &key, "net.synthetic", Time::at(start), TICKS, incident)
}
const fn fork(source: &'static str, at: i64, depth: i64, heard: i64) -> Fork {
    Fork { source, linked: false, at, depth, heard, waits: [3_000, 4_500] }
}
const FIVE: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.e", "up.four"), ("feed.g", "up.five")];
const MIRRORS: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.d", "up.one"), ("feed.f", "up.one")];

#[allow(clippy::too_many_lines)] // one arm per family
fn build(family: &str, Case { s, e, r, .. }: Case) -> Family {
    let one = |from, to, category, causes| vec![label(ONE, from, to, category, causes)];
    let two = |from, to, category, causes| vec![label(TWO, from, to, category, causes)];
    let with = |providers: Names| Plan { providers: providers.to_vec(), ..Plan::default() };
    let far = |plan| Some(Box::new(("net.second", Family { subjects: &[FAR], plan, ..Family::default() })));
    let usual = Family::default;
    let mut habit = None;
    let plan = match family {
        "long_absence_two_returns" => {
            let e = s + r.get(34, 40, "away");
            let cached = e + r.get(6, 12, "cached");
            let mut past = super::Memory::default();
            let reading = reading(move |o, x| {
                past.save(&o, x);
                if x.provider != "feed.c" {
                    return vec![o];
                }
                if x.during(s, e) {
                    return vec![];
                }
                vec![if x.si == 1 && x.during(e, cached) { Observation { value: past.at(x, s - 1).value.clone(), ..o } } else { o }]
            });
            let labels = [one(s, e, ProviderIncident, &["outage", "market_move"]), two(s, cached, ProviderIncident, &["outage", "stale_feed", "market_move"])];
            Plan { level: level(move |i, _| 1_000 * (i - s + 1).clamp(0, 20)), reading, labels: labels.concat(), ..with(TRIO) }
        }
        "small_error_among_five" => {
            let off = r.get(3_500, 5_500, "off");
            let reading = when(move |x| x.provider == "feed.g" && x.si == 1 && x.during(s, e), move |o, x| put(o, scaled(x.n, off)));
            Plan { reading, labels: two(s, e, ProviderIncident, &["wrong_value"]), ..with(FIVE) }
        }
        "zero_instead_of_error" => {
            let fails = move |i: i64| i == s || i == e - 1 || r.get(0, 9, format!("fails|{i}")) < 7;
            let reading = when(move |x| x.provider == "feed.a" && x.one(s, e) && fails(x.i), |o, _| put(o, 0));
            Plan { reading, labels: one(s, e, ProviderIncident, &["wrong_value"]), ..with(QUARTET) }
        }
        "one_lagging_replica" => {
            // Every second request reaches a replica that is several ticks behind.
            let e = s + 2 * r.get(6, 13, "pairs") + 1;
            let behind = r.get(7, 11, "behind");
            let lag = move |x: &Spot<'_>| x.provider == "feed.b" && x.during(s, e) && (x.i - s) % 2 == 0;
            let reading = recalled(move |o, x, past| if lag(x) { older(o, past.at(x, x.i - behind)) } else { o });
            Plan { reading, labels: both(s, e, ProviderIncident, &["rpc_lag"]), ..with(TRIO) }
        }
        "two_answers_for_one_time" => {
            let off = -r.get(9_000, 20_000, "off");
            let reading = reading(move |o, x| {
                if x.provider != "feed.c" || !x.one(s, e) {
                    return vec![o];
                }
                let (id, collected_at, first_known_at) = (format!("{}.alt", o.id), o.collected_at.plus(4_000), o.first_known_at.plus(4_000));
                vec![o.clone(), Observation { id, collected_at, first_known_at, ..put(o, scaled(x.n, off)) }]
            });
            Plan { reading, labels: one(s, e, ProviderIncident, &["inconsistent"]), ..with(TRIO) }
        }
        "five_minute_rough_feeds" => {
            let from = next(s, 5);
            let to = from + 5 * r.get(4, 7, "readings");
            let off = -r.get(45_000, 70_000, "off");
            let rough = move |x: &Spot<'_>| scaled(x.n, r.get(-1_800, 1_800, format!("rough|{}|{}|{}", x.subject, x.upstream, x.i)));
            let also = rough.clone();
            habit = reading(move |o, x| if phase(x.i, 5) == 0 { vec![put(o, rough(x))] } else { vec![] });
            let reading = when(move |x| x.provider == "feed.a" && x.si == 1 && x.during(from, to), move |o, x| put(o, scaled(also(x), off)));
            Plan { calibration: 300, reading, labels: two(from, to, ProviderIncident, &["wrong_value"]), ..with(TRIO) }
        }
        "late_correction_shows_move" => {
            let e = s + r.get(12, 18, "wrong");
            let fixed = e + r.get(20, 30, "fix");
            let off = -r.get(40_000, 60_000, "off");
            let reading = reading(move |o, x| {
                if x.provider != "feed.c" || !x.one(s, e) {
                    return vec![o];
                }
                let fix = restate(put(o.clone(), x.n), &o, 1, x.clock.tick(fixed) + 2_000 + (x.i - s) * 150);
                vec![put(o, scaled(x.n, off)), fix]
            });
            let labels = vec![
                corrected(label(ONE, s, s + 6, ProviderIncident, &["wrong_value", "market_move"]), fixed, LegitimateChange),
                corrected(label(ONE, s + 6, e, ProviderIncident, &["wrong_value"]), fixed, Quiet),
            ];
            Plan { level: level(move |i, si| if si == 0 && i >= s { 30_000 } else { 0 }), reading, labels, ..with(TRIO) }
        }
        "failure_spreads_and_shrinks" => {
            let p = s + r.get(7, 12, "first");
            let q = p + r.get(8, 14, "all");
            let z = q + r.get(7, 12, "last");
            let broken = move |x: &Spot<'_>| x.during(p, q) || (x.provider == "feed.d" && x.during(s, p)) || (x.provider == "feed.f" && x.during(q, z));
            let reading = when(move |x| x.upstream == "up.one" && broken(x), |o, _| down(o));
            let labels = [
                both(s, p, ProviderIncident, &["outage"]),
                both(p, q, SharedUpstreamFailure, &["shared_upstream", "outage"]),
                both(q, z, ProviderIncident, &["outage"]),
            ];
            Plan { reading, labels: labels.concat(), ..with(MIRRORS) }
        }
        "two_subjects_two_causes" => {
            let off = r.get(6_000, 12_000, "off");
            let reading = all(move |o, x| {
                if x.si == 0 {
                    if x.upstream == "up.one" && x.during(s, e) { put(o, scaled(x.n, off)) } else { o }
                } else if x.provider == "feed.b" && x.during(s + 5, e + 7) {
                    Observation { completeness: Some(Completeness { received: r.get(35, 60, format!("part|{}", x.i)), expected: 100 }), ..o }
                } else {
                    o
                }
            });
            let labels = [one(s, e, SharedUpstreamFailure, &["shared_upstream"]), two(s + 5, e + 7, ProviderIncident, &["partial_outage"])];
            Plan { reading, labels: labels.concat(), ..with(PAIRED) }
        }
        "halt_then_mirrors_stay_down" => {
            let p = s + r.get(12, 20, "halt");
            let q = p + r.get(9, 18, "after");
            let reading = recalled(move |o, x, past| {
                if x.during(s, p) {
                    older(o, past.at(x, s - 1))
                } else if x.upstream == "up.one" && x.during(p, q) {
                    down(o)
                } else {
                    o
                }
            });
            let labels = [both(s, p, ChainIncident, &["halt"]), both(p, q, SharedUpstreamFailure, &["shared_upstream", "outage"])];
            Plan { heads: stop(s, p, None), finals: stop(s, p, None), reading, labels: labels.concat(), ..with(PAIRED) }
        }
        "stall_here_outage_there" => {
            let e = s + r.get(32, 40, "stall");
            let reading = when(move |x| x.provider == "feed.b" && x.during(s + 8, s + 26), |o, _| down(o));
            let there = Plan {
                calibration: 130,
                sources: FAR_NODES.to_vec(),
                reading,
                labels: vec![label(FAR, s + 8, s + 26, ProviderIncident, &["outage"])],
                ..with(TRIO)
            };
            let labels = one(next_epoch(s, 130), e, ChainIncident, &["finality_stall"]);
            let plan = Plan { calibration: 130, finals: stop(s, e, None), labels, ..with(TRIO) };
            return Family { subjects: &[ONE], plan, second: far(there), ..usual() };
        }
        "reorg_leaves_one_behind" => {
            // One provider keeps reading the abandoned branch, with values that no longer hold.
            let depth = r.get(1, 3, "depth");
            let e = s + r.get(18, 28, "behind");
            let off = r.get(12_000, 20_000, "off");
            let old = |o, x: &Spot<'_>| Observation { block: Some(x.clock.fork(x.t, "old")), ..o };
            let reading = all(move |o, x| {
                if x.during(s - depth, s) {
                    old(o, x)
                } else if x.provider == "feed.c" && x.during(s, e) {
                    old(put(o, scaled(x.n, off)), x)
                } else {
                    o
                }
            });
            let extra = forks(vec![fork("node.x", s, depth * 5, s), fork("node.y", s, depth * 5, s)]);
            let labels = [both(s, s + 10, ChainIncident, &["reorg", "wrong_value"]), both(s + 10, e, ProviderIncident, &["wrong_value"])];
            Plan { reading, heads: on_old(move |i| during(i, s - depth, s)).1, extra, labels: labels.concat(), ..with(TRIO) }
        }
        "half_on_new_model" => {
            let off = r.get(5_000, 9_000, "off");
            habit = all(|o, _| model(o, "model.v5"));
            let new = move |x: &Spot<'_>| ["feed.b", "feed.e"].contains(&x.provider) && x.during(s, [e, TICKS][x.si]);
            let labels = [one(s, e, ModelRevision, &["model_revision"]), two(s, TICKS, ModelRevision, &["model_revision"])];
            Plan { reading: when(new, move |o, x| model(put(o, scaled(x.n, off)), "model.v6")), labels: labels.concat(), ..with(QUARTET) }
        }
        "error_equal_to_new_model" => {
            // Two against two, but one of the two that moved has a new model and no vote.
            let p = s + r.get(8, 14, "gap");
            let q = p + r.get(9, 16, "fault");
            let off = r.get(14_000, 26_000, "off");
            habit = all(|o, _| model(o, "model.v2"));
            let reading = all(move |o, x| {
                if x.si == 0 && x.provider == "feed.c" && x.i >= s {
                    model(put(o, scaled(x.n, off)), "model.v3")
                } else if x.provider == "feed.b" && x.one(p, q) {
                    put(o, scaled(x.n, off))
                } else {
                    o
                }
            });
            let labels = [
                one(s, p, ModelRevision, &["model_revision"]),
                one(p, q, ProviderIncident, &["wrong_value", "model_revision"]),
                one(q, TICKS, ModelRevision, &["model_revision"]),
            ];
            Plan { reading, labels: labels.concat(), ..with(QUARTET) }
        }
        "error_near_zero" => {
            let off = i128::from(r.get(3_000, 5_000, "off"));
            habit = all(|o, x| put(o, x.n - x.level));
            let wrong = move |o, x: &Spot<'_>| put(o, x.n - x.level + (x.level * off) / 1_000_000);
            let reading = when(move |x| x.provider == "feed.b" && x.si == 1 && x.during(s, e), wrong);
            Plan { reading, labels: two(s, e, ProviderIncident, &["wrong_value"]), ..with(TRIO) }
        }
        "staircase_move" => {
            let step = r.get(9_000, 14_000, "step");
            let level = level(move |i, si| if si == 0 && i >= s { step * 3.min(1 + (i - s) / 4) } else { 0 });
            Plan { level, labels: one(s, s + 14, LegitimateChange, &["market_move"]), ..with(QUARTET) }
        }
        "reopens_at_new_level" => {
            let p = s + r.get(14, 22, "idle");
            let jump = r.get(25_000, 45_000, "jump");
            let reading = when(move |x| x.si == 1 && x.during(s, p), |o, _| idle(o));
            let level = level(move |i, si| if si == 1 && i >= s { jump } else { 0 });
            Plan { level, reading, labels: two(p, p + 6, LegitimateChange, &["market_move"]), ..with(TRIO) }
        }
        "true_here_false_there" => {
            let jump = -r.get(4_000, 6_500, "jump");
            let reading = when(move |x| x.provider == "feed.b" && x.during(s, e), move |o, x| put(o, scaled(x.n, jump)));
            let there = Plan { sources: FAR_NODES.to_vec(), reading, labels: vec![label(FAR, s, e, ProviderIncident, &["wrong_value"])], ..with(TRIO) };
            let level = level(move |i, _| if i >= s { jump } else { 0 });
            let plan = Plan { level, labels: one(s, s + 6, LegitimateChange, &["market_move"]), ..with(QUARTET) };
            return Family { subjects: &[ONE], plan, second: far(there), ..usual() };
        }
        "heads_stop_feeds_go_on" => Plan { heads: stop(s, e, None), finals: stop(s, e, None), labels: both(s, e, Unknown, &["halt_conflict"]), ..with(TRIO) },
        "two_against_two" => {
            let off = r.get(15_000, 30_000, "off");
            let moved = move |x: &Spot<'_>| ["feed.b", "feed.e"].contains(&x.provider) && x.si == 1 && x.during(s, e);
            Plan { reading: when(moved, move |o, x| put(o, scaled(x.n, off))), labels: two(s, e, Unknown, &["conflict"]), ..with(QUARTET) }
        }
        "dark_then_mirrors_stay_down" => {
            let p = s + r.get(5, 9, "dark");
            let q = p + r.get(10, 18, "after");
            let reading = reading(move |o, x| if x.during(s, p) { vec![] } else { vec![if x.upstream == "up.one" && x.during(p, q) { down(o) } else { o }] });
            let labels = [both(s, p, Unknown, &["no_source_left"]), both(p, q, SharedUpstreamFailure, &["shared_upstream", "outage"])];
            Plan { reading, labels: labels.concat(), ..with(PAIRED) }
        }
        "spike_between_slow_readings" => {
            // Two of three sources report every sixth tick. The third shows a spike that ends before they report again.
            let from = next(s, 6) + 1;
            let off = r.get(20_000, 40_000, "off");
            habit = dropped(|x| x.provider != "feed.a" && phase(x.i, 6) != 0);
            let labels = vec![
                label(TWO, from, from + 4, InsufficientEvidence, &["move_unconfirmed"]),
                accept(label(TWO, from + 4, from + 5, InsufficientEvidence, &["move_unconfirmed"]), Quiet),
            ];
            Plan { calibration: 270, level: level(move |i, si| if si == 1 && during(i, from, from + 4) { off } else { 0 }), labels, ..with(TRIO) }
        }
        "second_source_just_joined" => {
            let reading = dropped(|x| x.provider == "feed.b" && x.si == 1 && x.i < -8);
            Plan { reading, labels: two(0, TICKS, InsufficientEvidence, &["no_calibration"]), ..with(DUO) }
        }
        "rumour_then_confirmed" => {
            let depth = r.get(1, 3, "depth");
            let (reading, heads) = on_old(move |i| during(i, s - depth, s));
            let extra = forks(vec![fork("node.y", s, depth * 5, s), fork("node.x", s, depth * 5, s + 4)]);
            let labels = [
                both(s, s + 4, InsufficientEvidence, &["reorg_unconfirmed"]),
                both(s + 4, s + 10, ChainIncident, &["reorg"]),
                accepting(both(s + 10, s + 14, ChainIncident, &["reorg"]), Quiet),
            ];
            Plan { reading, heads, extra, labels: labels.concat(), ..with(TRIO) }
        }
        "quiet_constant_offset" => {
            habit = when(|x| x.provider == "feed.b", |o, x| put(o, scaled(x.n, 8_000)));
            with(TRIO)
        }
        "quiet_slow_blocks" => {
            // One block every four ticks, so three of four requests can only repeat the last answer.
            let head_habit = heads(|h, x| vec![mark(h, x.clock.block(x.t - phase(x.i, 4) * TICK))]);
            let habit = recalled(|o, x, past| older(o, past.at(x, x.i - phase(x.i, 4))));
            return Family { plan: Plan { calibration: 240, ..with(TRIO) }, habit, head_habit, ..usual() };
        }
        "quiet_uneven_schedule" => {
            // Sources read 14 and 27 seconds after the first one, and one of them is slow to deliver.
            habit = all(move |o, x| {
                let late = if x.provider == "feed.b" {
                    14_000
                } else if x.provider == "feed.c" {
                    27_000
                } else {
                    0
                };
                let wait = if x.provider == "feed.c" { r.get(8_000, 20_000, format!("wait|{}|{}", x.subject, x.i)) } else { 0 };
                Observation {
                    block: Some(x.clock.block(x.t + late)),
                    effective_at: Time::at(x.t + late),
                    collected_at: o.collected_at.plus(late),
                    first_known_at: o.first_known_at.plus(late + wait),
                    ..o
                }
            });
            with(TRIO)
        }
        "quiet_routine_corrections" => {
            // One source restates every reading 20 ticks later by a few hundred parts per million.
            habit = reading(move |o, x| {
                if x.provider != "feed.b" || x.i + 20 >= TICKS {
                    return vec![o];
                }
                let polished = put(o.clone(), scaled(x.n, r.get(-300, 300, format!("polish|{}|{}", x.subject, x.i))));
                let fix = restate(polished, &o, 1, x.clock.tick(x.i + 20) + 7_000);
                vec![o, fix]
            });
            Plan { calibration: 120, ..with(TRIO) }
        }
        "quiet_node_behind" => {
            let behind = move |i| r.get(3, 6, format!("behind|{i}")) * BLOCK;
            let head_habit = heads(move |h, x| vec![if x.source == "node.y" { mark(h, x.clock.block(x.t - behind(x.i))) } else { h }]);
            return Family { plan: with(TRIO), head_habit, ..usual() };
        }
        "quiet_regular_cycle" => {
            // A triangle wave of 6,000 parts per million each way, 48 ticks long, on the whole tape.
            habit = all(|o, x| put(o, scaled(x.n, 500 * ((phase(x.i, 48) - 24).abs() - 12))));
            Plan { calibration: 240, ..with(QUARTET) }
        }
        _ => panic!("unknown family"),
    };
    Family { plan, habit, ..usual() }
}
