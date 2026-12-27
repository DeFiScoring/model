//! First set: 34 families, five seeds each.
use super::{
    Case, FAR, FAR_NODES, Family, Fork, Names, ONE, QUARTET, Set, TRIO, TWO, accept, accepting, all, at, blank, both, corrected, dropped, during, forks, heads,
    idle, known, label, level, model, next_epoch, older, put, reading, recalled, scaled, stop, trim, when,
};
use dsi_anomaly::classify::Category::{
    ChainIncident, InsufficientEvidence, LegitimateChange, ModelRevision, ProviderIncident, Quiet, SharedUpstreamFailure, Unknown,
};
use dsi_anomaly::observation::{Completeness, Observation, Status, Time};
use dsi_anomaly::synthetic::{Plan, Scenario, Spot, TICK};

pub const SET: Set = Set {
    name: "evaluation",
    seeds: &[4101, 4202, 4303, 4404, 4505],
    scenario,
    families: &[
        "silent_provider",
        "thin_provider",
        "growing_block_lag",
        "late_index",
        "stuck_value_fresh_stamp",
        "sporadic_missing_rows",
        "repeated_rows",
        "schema_rescaled",
        "clock_ahead",
        "corrected_history",
        "outage_then_backfill",
        "two_providers_fail",
        "jump_inside_outage",
        "three_mirrors_jump",
        "claimed_new_upstream",
        "market_drop",
        "staggered_jump",
        "flash_crash",
        "volatility_regime",
        "reorg_two_reports",
        "reorg_between_readings",
        "reorg_one_report",
        "finality_stall",
        "other_network_halts",
        "model_restated",
        "every_feed_dark",
        "three_way_split",
        "unknown_lineage_votes",
        "protocol_identity_lost",
        "quiet_no_activity",
        "quiet_format_change",
        "quiet_rough_noise",
        "quiet_slow_and_small",
        "quiet_one_node_silent",
    ],
};
fn scenario(family: &str, seed: u32, incident: bool) -> Scenario {
    let key = format!("evaluation.{family}.{seed}");
    let r = super::Draws(key.clone());
    let s = r.get(12, 46, "onset");
    let e = s + r.get(12, 31, "length");
    let start = at("2026-04-02T00:00:00Z") + r.get(0, 88 * 1_440 - 1, "start") * TICK;
    build(family, Case { s, e, r, incident }).build(family, &key, "net.synthetic", Time::at(start), 90, incident)
}
fn correct(o: &Observation, n: i128, ms: i64, reason: &str) -> Observation {
    let fix = Observation { id: format!("{}.r1", o.id), revision: 1, correction_of: Some(o.id.clone()), correction_reason: Some(reason.into()), ..o.clone() };
    known(put(fix, n), ms, 1_000)
}
/// One provider while the fault lasts, on one subject or on all.
fn fault(provider: &'static str, s: i64, e: i64, subject: Option<&'static str>) -> impl Fn(&Spot<'_>) -> bool {
    move |x| x.provider == provider && x.during(s, e) && subject.is_none_or(|y| y == x.subject)
}
fn fork(source: &'static str, linked: bool, s: i64, depth: i64) -> Fork {
    Fork { source, linked, at: s, depth, heard: s, waits: [4_000, 5_000] }
}
const FIVE: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.d", "up.one"), ("feed.e", "up.one")];
const HALF_KNOWN: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.m", ""), ("feed.n", "")];

#[allow(clippy::too_many_lines)] // one arm per family
fn build(family: &str, Case { s, e, r, .. }: Case) -> Family {
    let one = |from, to, category, causes| vec![label(ONE, from, to, category, causes)];
    let two = |from, to, category, causes| vec![label(TWO, from, to, category, causes)];
    let usual = Plan::default;
    let trio = || Plan { providers: TRIO.to_vec(), ..Plan::default() };
    let plan = match family {
        "silent_provider" => Plan { reading: dropped(fault("feed.c", s, e, None)), labels: both(s, e, ProviderIncident, &["outage"]), ..usual() },
        "thin_provider" => {
            let thin = fault("feed.b", s, e, Some(TWO));
            let reading = reading(move |o, x| {
                if !thin(x) {
                    return vec![o];
                }
                if (x.i - s) % 3 == 1 && x.i != e - 1 {
                    return vec![];
                }
                vec![Observation { completeness: Some(Completeness { received: r.get(20, 55, format!("part|{}", x.i)), expected: 100 }), ..o }]
            });
            Plan { reading, labels: two(s, e, ProviderIncident, &["partial_outage"]), ..usual() }
        }
        "growing_block_lag" => {
            let lag = fault("feed.c", s, e, None);
            let reading = recalled(move |o, x, past| if lag(x) { older(o, past.at(x, x.i - 14.min(3 + (x.i - s) / 2))) } else { o });
            Plan { reading, labels: both(s, e, ProviderIncident, &["rpc_lag"]), ..usual() }
        }
        "late_index" => {
            let late = move |o: Observation, x: &Spot<'_>| Observation {
                first_known_at: o.first_known_at.plus(r.get(240, 540, format!("late|{}", x.i)) * 1_000),
                ..o
            };
            Plan { reading: when(fault("feed.b", s, e, None), late), labels: both(s, e, ProviderIncident, &["delayed_indexing"]), ..usual() }
        }
        "stuck_value_fresh_stamp" => {
            let e = s + 24;
            let stuck = fault("feed.b", s, e, Some(ONE));
            let reading = recalled(move |o, x, past| if stuck(x) { Observation { value: past.at(x, s - 1).value.clone(), ..o } } else { o });
            let level = level(move |i, si| if si == 0 { 120 * (i.min(e) - s).max(0) } else { 0 });
            Plan { level, reading, labels: one(s, e, ProviderIncident, &["stale_feed"]), ..usual() }
        }
        "sporadic_missing_rows" => {
            let gone = |x: &Spot<'_>, s, e| !((x.i - s) % 4 == 2 && x.i != e - 1);
            let feed = fault("feed.c", s, e, Some(ONE));
            let reading = when(move |x| feed(x) && gone(x, s, e), |o, _| blank(o, Status::Missing, "row_not_found"));
            Plan { reading, labels: one(s, e, ProviderIncident, &["missing_observations"]), ..usual() }
        }
        "repeated_rows" => {
            let feed = fault("feed.b", s, e, None);
            let reading = reading(move |o, x| {
                let copies = if feed(x) { r.get(1, 3, format!("copies|{}|{}", x.subject, x.i)) } else { 0 };
                let copy = |k: i64| known(Observation { id: format!("{}.copy{k}", o.id), ..o.clone() }, o.first_known_at.ms + k * 9_000, 1_000);
                std::iter::once(o.clone()).chain((1..=copies).map(copy)).collect()
            });
            Plan { reading, labels: both(s, e, ProviderIncident, &["duplicate_records"]), ..usual() }
        }
        "schema_rescaled" => {
            let change = |o, x: &Spot<'_>| Observation { schema_revision: "schema.v2".into(), ..put(o, x.n * 1_000) };
            Plan { reading: when(fault("feed.b", s, e, None), change), labels: both(s, e, ProviderIncident, &["schema_migration"]), ..usual() }
        }
        "clock_ahead" => {
            let ahead = |o: Observation, _: &Spot<'_>| Observation { effective_at: o.effective_at.plus(120 * TICK), ..o };
            Plan { reading: when(fault("feed.c", s, e, None), ahead), labels: both(s, e, ProviderIncident, &["timestamp_error"]), ..usual() }
        }
        "corrected_history" => {
            let e = s + r.get(8, 14, "wrong");
            let fixed = e + r.get(8, 14, "fix");
            let off = r.get(7_000, 16_000, "off");
            let wrong = fault("feed.b", s, e, Some(TWO));
            let reading = reading(move |o, x| {
                if !wrong(x) {
                    return vec![o];
                }
                let fix = correct(&o, x.n, x.clock.tick(fixed) + 3_000 + (x.i - s) * 200, "source_restatement");
                vec![put(o, scaled(x.n, off)), fix]
            });
            Plan { reading, labels: vec![corrected(label(TWO, s, e, ProviderIncident, &["wrong_value"]), fixed, Quiet)], ..usual() }
        }
        "outage_then_backfill" => {
            let late = move |o, x: &Spot<'_>| known(o, x.clock.tick(e + 2) + 5_000 + (x.i - s) * 400, 1_000);
            Plan { reading: when(fault("feed.b", s, e, None), late), labels: both(s, e, ProviderIncident, &["outage", "backfill"]), ..usual() }
        }
        "two_providers_fail" => {
            let (silent, wrong) = (fault("feed.b", s, e, None), fault("feed.c", s + 4, e + 3, None));
            let reading = reading(move |o, x| if silent(x) { vec![] } else { vec![if wrong(x) { put(o, scaled(x.n, 40_000)) } else { o }] });
            Plan { providers: QUARTET.to_vec(), reading, labels: both(s, e + 3, ProviderIncident, &["outage", "wrong_value"]), ..usual() }
        }
        "jump_inside_outage" => Plan {
            level: level(move |i, _| if i >= s + 6 { 40_000 } else { 0 }),
            reading: when(fault("feed.c", s, e, None), |o, _| super::down(o)),
            labels: both(s, e, ProviderIncident, &["outage", "market_move"]),
            ..usual()
        },
        "three_mirrors_jump" => {
            let size = r.get(20_000, 60_000, "size");
            let reading = when(move |x| x.upstream == "up.one" && x.one(s, e), move |o, x| put(o, scaled(x.n, size)));
            Plan { providers: FIVE.to_vec(), reading, labels: one(s, e, SharedUpstreamFailure, &["shared_upstream"]), ..usual() }
        }
        "claimed_new_upstream" => {
            let claim = |o: Observation, x: &Spot<'_>| {
                let upstream = if x.provider == "feed.d" { Some("up.four".into()) } else { o.upstream.clone() };
                Observation { upstream, ..put(o, scaled(x.n, -30_000)) }
            };
            let reading = when(move |x| x.upstream == "up.one" && x.during(s, e), claim);
            Plan { reading, labels: both(s, e, SharedUpstreamFailure, &["shared_upstream", "lineage_claim"]), ..usual() }
        }
        "market_drop" => {
            let size = -r.get(35_000, 80_000, "size");
            Plan { level: level(move |i, si| if si == 1 && i >= s { size } else { 0 }), labels: two(s, s + 6, LegitimateChange, &["market_move"]), ..trio() }
        }
        "staggered_jump" => {
            let arrives = move |p: &str| {
                s + if p == "feed.b" {
                    1
                } else if p == "feed.c" {
                    3
                } else {
                    0
                }
            };
            let reading = when(move |x| x.si == 0 && x.i >= arrives(x.provider), |o, x| put(o, scaled(x.n, 28_000)));
            let uneven = accept(label(ONE, s, s + 3, ProviderIncident, &["uneven_arrival"]), LegitimateChange);
            Plan { reading, labels: vec![uneven, label(ONE, s + 3, s + 6, LegitimateChange, &["market_move"])], ..trio() }
        }
        "flash_crash" => {
            let fall = [-60_000, -45_000, -20_000];
            let level = level(move |i, _| usize::try_from(i - s).ok().and_then(|k| fall.get(k).copied()).unwrap_or(0));
            Plan { level, labels: both(s, s + 4, LegitimateChange, &["flash_crash"]), ..usual() }
        }
        "volatility_regime" => {
            let e = s + 14;
            let swing = move |i: i64| (if i % 2 == 0 { -1 } else { 1 }) * r.get(4_000, 11_000, format!("swing|{i}"));
            let level = level(move |i, si| if si == 0 && during(i, s, e) { swing(i) } else { 0 });
            Plan { level, labels: one(s, e + 1, LegitimateChange, &["volatility"]), ..usual() }
        }
        "reorg_two_reports" => {
            let depth = r.get(2, 4, "depth");
            let old = move |i| during(i, s - depth, s);
            let reading = reading(move |o, x| {
                if !old(x.i) {
                    return vec![o];
                }
                let fix = correct(&o, x.n, x.clock.tick(s + 1) + 3_000, "reorg");
                vec![Observation { block: Some(x.clock.fork(x.t, "old")), ..o }, fix]
            });
            let extra = forks(vec![fork("node.x", false, s, depth * 5), fork("node.y", false, s, depth * 5)]);
            Plan { reading, heads: super::on_old(old).1, extra, labels: both(s, s + 3, ChainIncident, &["reorg"]), ..usual() }
        }
        "reorg_between_readings" => {
            Plan { extra: forks(vec![fork("node.y", true, s, 2)]), labels: accepting(both(s, s + 3, ChainIncident, &["reorg"]), Quiet), ..usual() }
        }
        "reorg_one_report" => {
            Plan { extra: forks(vec![fork("node.x", false, s, 8)]), labels: both(s, s + 3, InsufficientEvidence, &["reorg_unconfirmed"]), ..usual() }
        }
        "finality_stall" => Plan { finals: stop(s, s + 32, None), labels: both(next_epoch(s, 90), s + 32, ChainIncident, &["finality_stall"]), ..usual() },
        "other_network_halts" => {
            let reading = recalled(move |o, x, past| if x.during(s, e) { older(o, past.at(x, s - 1)) } else { o });
            let labels = vec![label(FAR, s, e, ChainIncident, &["halt"])];
            let plan = Plan { sources: FAR_NODES.to_vec(), heads: stop(s, e, None), finals: stop(s, e, None), reading, labels, ..trio() };
            let second = Some(Box::new(("net.second", Family { subjects: &[FAR], plan, ..Family::default() })));
            return Family { subjects: &[ONE], plan: trio(), second, ..Family::default() };
        }
        "model_restated" => {
            let size = r.get(25_000, 50_000, "size");
            let reading = reading(move |o, x| {
                if x.si != 0 || x.i < s - 6 {
                    return vec![model(o, "model.v1")];
                }
                let n = scaled(x.n, size);
                if x.i >= s {
                    return vec![model(put(o, n), "model.v2")];
                }
                let fix = model(correct(&o, n, x.clock.tick(s) + 2_000, "model_restatement"), "model.v2");
                vec![model(o, "model.v1"), fix]
            });
            Plan { reading, labels: one(s, s + 6, ModelRevision, &["model_revision"]), ..usual() }
        }
        "every_feed_dark" => {
            let e = s + r.get(7, 13, "dark");
            Plan { reading: dropped(move |x| x.during(s, e)), labels: both(s, e, InsufficientEvidence, &["no_source_left"]), ..trio() }
        }
        "three_way_split" => {
            let off = |p: &str| {
                if p == "feed.a" {
                    26_000
                } else if p == "feed.b" {
                    0
                } else {
                    -21_000
                }
            };
            let reading = when(move |x| x.si == 1 && x.during(s, e), move |o, x| put(o, scaled(x.n, off(x.provider))));
            Plan { reading, labels: two(s, e, Unknown, &["conflict"]), ..trio() }
        }
        "unknown_lineage_votes" => {
            let reading = when(move |x| x.provider != "feed.b" && x.one(s, e), |o, x| put(o, scaled(x.n, 33_000)));
            let labels = vec![accept(label(ONE, s, e, Unknown, &["conflict", "unknown_upstream"]), InsufficientEvidence)];
            Plan { providers: HALF_KNOWN.to_vec(), reading, labels, ..usual() }
        }
        "protocol_identity_lost" => {
            let reading = when(move |x| x.one(s, e), |o, _| Observation { protocol: None, ..o });
            Plan { reading, labels: one(s, e, InsufficientEvidence, &["missing_protocol"]), ..usual() }
        }
        "quiet_no_activity" => {
            Plan { reading: when(move |x| x.si == 1 && x.during(s, s + 30) && r.get(0, 9, format!("idle|{}", x.i)) < 7, |o, _| idle(o)), ..usual() }
        }
        "quiet_format_change" => {
            let change = move |o, x: &Spot<'_>| {
                if x.provider == "feed.b" && x.i >= s {
                    Observation { schema_revision: "schema.v2".into(), ..trim(o, 3) }
                } else if x.provider == "feed.c" && x.i >= s + 7 {
                    trim(o, 2)
                } else {
                    o
                }
            };
            Plan { reading: all(change), ..usual() }
        }
        "quiet_rough_noise" => {
            let rough = move |o, x: &Spot<'_>| {
                if x.si == 0 {
                    return put(o, scaled(x.n, r.get(-600, 600, format!("rough|{}|{}", x.upstream, x.i))));
                }
                let hit =
                    r.get(0, 99, format!("tail|{}", x.i)) < 12 && ["feed.a", "feed.b", "feed.c"][r.get(0, 2, format!("who|{}", x.i)) as usize] == x.provider;
                let sign = if r.get(0, 1, format!("sign|{}", x.i)) == 1 { 1 } else { -1 };
                if hit { put(o, scaled(x.n, sign * r.get(1_600, 2_400, format!("blip|{}", x.i)))) } else { o }
            };
            Plan { reading: all(rough), ..trio() }
        }
        "quiet_slow_and_small" => Plan {
            level: level(move |i, si| {
                if si == 0 {
                    45 * i.max(0)
                } else if i >= s {
                    900
                } else {
                    0
                }
            }),
            reading: when(fault("feed.c", s + 15, s + 35, Some(TWO)), |o, x| put(o, scaled(x.n, -1_100))),
            ..usual()
        },
        "quiet_one_node_silent" => {
            let silent = || heads(move |h, x| if x.source == "node.x" && during(x.i, s, e) { vec![] } else { vec![h] });
            Plan { heads: silent(), finals: silent(), ..usual() }
        }
        _ => panic!("unknown family"),
    };
    Family { plan, ..Family::default() }
}
