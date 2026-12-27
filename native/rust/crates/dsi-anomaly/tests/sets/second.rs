//! Second set: 27 families, four seeds each.
use super::{
    Case, DUO, FAR, FAR_NODES, Family, Fork, Memory, Names, ONE, QUARTET, Set, TRIO, TWO, all, at, blank, both, corrected, down, dropped, during, forks, heads,
    idle, label, level, model, next, older, phase, put, reading, restate, scaled, stop, trim, when,
};
use dsi_anomaly::classify::Category::{
    ChainIncident, InsufficientEvidence, LegitimateChange, ModelRevision, ProviderIncident, Quiet, SharedUpstreamFailure, Unknown,
};
use dsi_anomaly::observation::{Chain, Observation, Status, Time};
use dsi_anomaly::synthetic::{BLOCK, Plan, Scenario, Spot, TICK, text};

pub const SET: Set = Set {
    name: "confirmation",
    seeds: &[7019, 7127, 7331, 7583],
    scenario,
    families: &[
        "correction_corrected",
        "negative_levels",
        "slow_provider_stops",
        "silent_among_idle",
        "whole_number_rounding",
        "migrated_pair_unconfirmed",
        "creeping_mirrors",
        "one_upstream_two_networks",
        "back_to_back",
        "halt_during_wrong_value",
        "reorg_touches_one_subject",
        "lone_new_model",
        "new_model_then_other_fault",
        "late_movers",
        "slow_market_jump",
        "reorg_rumour_on_used_blocks",
        "one_lineage",
        "short_calibration",
        "dark_without_chain",
        "dark_while_chain_moves",
        "one_against_one",
        "quiet_slow_provider",
        "quiet_near_zero",
        "quiet_confirmed_migration",
        "quiet_one_node_stops_finalizing",
        "quiet_idle_market",
        "quiet_reorg_above_readings",
    ],
};
fn scenario(family: &str, seed: u32, incident: bool) -> Scenario {
    let key = format!("confirmation.{family}.{seed}");
    let r = super::Draws(key.clone());
    let s = r.get(15, 44, "onset");
    let e = s + r.get(13, 32, "length");
    let start = at("2026-07-02T00:00:00Z") + r.get(0, 90 * 1_440 - 1, "start") * TICK;
    build(family, Case { s, e, r, incident }).build(family, &key, "net.synthetic", Time::at(start), 90, incident)
}
const NODES: Names = &[("node.x", "up.nodes-x"), ("node.y", "up.nodes-y"), ("node.z", "up.nodes-z")];
const LINEAGE: Names = &[("feed.a", "up.one"), ("feed.d", "up.one"), ("feed.f", "up.one")];
const fn fork(source: &'static str, linked: bool, at: i64, depth: i64) -> Fork {
    Fork { source, linked, at, depth, heard: at, waits: [3_000, 4_500] }
}

#[allow(clippy::too_many_lines)] // one arm per family
fn build(family: &str, Case { s, e, r, .. }: Case) -> Family {
    let one = |from, to, category, causes| vec![label(ONE, from, to, category, causes)];
    let two = |from, to, category, causes| vec![label(TWO, from, to, category, causes)];
    let usual = Plan::default;
    let with = |providers: Names| Plan { providers: providers.to_vec(), ..Plan::default() };
    let far = |plan| Some(Box::new(("net.second", Family { subjects: &[FAR], plan, ..Family::default() })));
    let plan = match family {
        "correction_corrected" => {
            let e = s + r.get(9, 15, "wrong");
            let first = e + r.get(5, 8, "first");
            let second = first + r.get(5, 8, "second");
            let off = r.get(9_000, 18_000, "off");
            let reading = reading(move |o, x| {
                if x.provider != "feed.c" || !x.one(s, e) {
                    return vec![o];
                }
                let fix = |nth, n, at| restate(put(o.clone(), n), &o, nth, x.clock.tick(at) + 2_000 + (x.i - s) * 150);
                vec![put(o.clone(), scaled(x.n, -off)), fix(1, scaled(x.n, off), first), fix(2, x.n, second)]
            });
            Plan { reading, labels: vec![corrected(label(ONE, s, e, ProviderIncident, &["wrong_value"]), second, Quiet)], ..with(TRIO) }
        }
        "negative_levels" => Plan {
            level: level(move |i, si| if si == 1 && i >= s { 45_000 } else { 0 }),
            reading: all(move |o, x| put(o, if x.provider == "feed.e" && x.one(s, e) { x.n } else { -x.n })),
            labels: vec![label(ONE, s, e, ProviderIncident, &["sign_lost"]), label(TWO, s, s + 6, LegitimateChange, &["market_move"])],
            ..with(QUARTET)
        },
        "slow_provider_stops" => {
            let from = next(s, 3);
            let to = from + 3 * r.get(5, 9, "updates");
            let reading = dropped(move |x| x.provider == "feed.c" && (x.during(from, to) || phase(x.i, 3) != 0));
            Plan { calibration: 150, reading, labels: both(from, to, ProviderIncident, &["outage"]), ..with(TRIO) }
        }
        "silent_among_idle" => {
            let reading = reading(move |o, x| {
                if x.si != 1 || !x.during(s - 8, e + 6) {
                    vec![o]
                } else if x.provider == "feed.b" && x.during(s, e) {
                    vec![]
                } else {
                    vec![idle(o)]
                }
            });
            Plan { reading, labels: two(s, e, ProviderIncident, &["outage"]), ..with(QUARTET) }
        }
        "whole_number_rounding" => {
            let round = move |o, x: &Spot<'_>| {
                let n = if x.si == 0 { x.n / 10 } else { x.n };
                if x.provider == "feed.b" && x.one(s, e) {
                    Observation { value: Some(text((n + 50_000_000) / 100_000_000, 0)), decimals: 0, ..o }
                } else {
                    put(o, n)
                }
            };
            Plan { reading: all(round), labels: one(s, e, ProviderIncident, &["precision"]), ..usual() }
        }
        "migrated_pair_unconfirmed" => {
            let migrated = |o, x: &Spot<'_>| Observation { schema_revision: "schema.v2".into(), ..put(o, scaled(x.n, 24_000)) };
            let reading = when(move |x| x.provider != "feed.a" && x.during(s, e), migrated);
            Plan { reading, labels: both(s, e, ProviderIncident, &["schema_migration"]), ..with(TRIO) }
        }
        "creeping_mirrors" => {
            let slope = r.get(300, 500, "slope");
            let reading = when(move |x| x.upstream == "up.one" && x.si == 1 && x.during(s, e), move |o, x| put(o, scaled(x.n, slope * (x.i - s + 1))));
            Plan { reading, labels: two(s + next(1_500, slope) / slope - 1, e, SharedUpstreamFailure, &["shared_upstream"]), ..usual() }
        }
        "one_upstream_two_networks" => {
            let down = || when(move |x| x.upstream == "up.one" && x.during(s, e), |o, _| blank(o, Status::Unavailable, "upstream_down"));
            let there = Plan { sources: FAR_NODES.to_vec(), reading: down(), labels: vec![label(FAR, s, e, ProviderIncident, &["outage"])], ..with(TRIO) };
            let plan = Plan { reading: down(), labels: one(s, e, SharedUpstreamFailure, &["shared_upstream", "outage"]), ..usual() };
            return Family { subjects: &[ONE], plan, second: far(there), ..Family::default() };
        }
        "back_to_back" => {
            let second = s + r.get(8, 12, "first");
            let third = second + r.get(8, 12, "second");
            let reading = dropped(move |x| (x.provider == "feed.c" && x.during(s, second)) || (x.upstream == "up.one" && x.during(second, third)));
            let labels = [
                both(s, second, ProviderIncident, &["outage"]),
                both(second, third, SharedUpstreamFailure, &["shared_upstream", "outage"]),
                both(third, third + 6, LegitimateChange, &["market_move"]),
            ];
            Plan { level: level(move |i, _| if i >= third { -36_000 } else { 0 }), reading, labels: labels.concat(), ..usual() }
        }
        "halt_during_wrong_value" => {
            let silent = || {
                let mut halt = stop(s, e, None).expect("a change");
                heads(move |h, x| if x.source == "node.z" && x.i >= s - 2 { vec![] } else { halt(h, x) })
            };
            let mut seen = Memory::default();
            let mut levels = std::collections::BTreeMap::new();
            let reading = reading(move |o, x| {
                let key = (x.si, x.provider.to_owned());
                if x.i < s {
                    levels.insert(key.clone(), x.n);
                }
                seen.save(&o, x);
                let (from, n) = if x.during(s, e) { (seen.at(x, s - 1).clone(), levels[&key]) } else { (o.clone(), x.n) };
                let y = older(o, &from);
                vec![if x.provider == "feed.b" && x.during(s - 7, e + 5) { put(y, scaled(n, 17_000)) } else { y }]
            });
            let labels = [
                both(s - 7, s, ProviderIncident, &["wrong_value"]),
                both(s, e, ChainIncident, &["halt", "wrong_value"]),
                both(e, e + 5, ProviderIncident, &["wrong_value"]),
            ];
            Plan { sources: NODES.to_vec(), heads: silent(), finals: silent(), reading, labels: labels.concat(), ..with(TRIO) }
        }
        "reorg_touches_one_subject" => {
            // The second subject is read 48 seconds after the first one, so only its reading uses the removed block.
            const LATE: i64 = 4 * BLOCK;
            let late = move |o: Observation, x: &Spot<'_>| Observation {
                block: Some(x.clock.fork(x.t + LATE, if x.i == s - 1 { "old" } else { "main" })),
                effective_at: Time::at(x.t + LATE),
                collected_at: o.collected_at.plus(LATE),
                first_known_at: o.first_known_at.plus(LATE),
                ..o
            };
            Plan {
                reading: when(|x| x.si == 1, late),
                extra: forks(vec![fork("node.x", true, s, 1)]),
                labels: two(s, s + 10, ChainIncident, &["reorg"]),
                ..usual()
            }
        }
        "lone_new_model" => {
            let off = -r.get(15_000, 40_000, "off");
            let change =
                move |o, x: &Spot<'_>| if x.provider == "feed.a" && x.i >= s { model(put(o, scaled(x.n, off)), "model.v8") } else { model(o, "model.v7") };
            Plan { reading: all(change), labels: both(s, 90, ModelRevision, &["model_revision"]), ..with(TRIO) }
        }
        "new_model_then_other_fault" => {
            let p = s + r.get(8, 14, "gap");
            let q = p + r.get(9, 16, "fault");
            let change = move |o, x: &Spot<'_>| {
                let y = model(o, "model.v3");
                if x.si == 0 && x.provider == "feed.c" && x.i >= s {
                    model(put(y, scaled(x.n, 21_000)), "model.v4")
                } else if x.provider == "feed.b" && x.one(p, q) {
                    put(y, scaled(x.n, -52_000))
                } else {
                    y
                }
            };
            let labels = [
                one(s, p, ModelRevision, &["model_revision"]),
                one(p, q, ProviderIncident, &["wrong_value", "model_revision"]),
                one(q, 90, ModelRevision, &["model_revision"]),
            ];
            Plan { reading: all(change), labels: labels.concat(), ..with(QUARTET) }
        }
        "late_movers" => {
            let jump = r.get(22_000, 45_000, "jump");
            let arrives = move |x: &Spot<'_>| if x.provider == "feed.b" { s + [1, 4][x.si] } else { s };
            let labels = [
                one(s, s + 6, LegitimateChange, &["market_move"]),
                two(s, s + 1, LegitimateChange, &["market_move"]),
                two(s + 1, s + 4, ProviderIncident, &["late_arrival", "market_move"]),
                two(s + 4, s + 6, LegitimateChange, &["market_move"]),
            ];
            Plan { reading: when(move |x| x.i >= arrives(x), move |o, x| put(o, scaled(x.n, jump))), labels: labels.concat(), ..with(TRIO) }
        }
        "slow_market_jump" => {
            let from = next(s, 2);
            let level = level(move |i, si| if si == 1 && i >= from { 70_000 } else { 0 });
            let reading = dropped(|x| x.si == 1 && phase(x.i, 2) != 0);
            Plan { calibration: 120, level, reading, labels: two(from, from + 12, LegitimateChange, &["market_move"]), ..with(QUARTET) }
        }
        "reorg_rumour_on_used_blocks" => {
            let depth = r.get(1, 3, "depth");
            let (reading, heads) = super::on_old(move |i| during(i, s - depth, s));
            let extra = forks(vec![fork("node.y", false, s, depth * 5)]);
            Plan { reading, heads, extra, labels: both(s, s + 10, InsufficientEvidence, &["reorg_unconfirmed"]), ..with(TRIO) }
        }
        "one_lineage" => {
            let jump = -r.get(25_000, 60_000, "jump");
            let level = level(move |i, si| if si == 1 && i >= s { jump } else { 0 });
            Plan { level, labels: two(s, s + 6, InsufficientEvidence, &["no_independent_source"]), ..with(LINEAGE) }
        }
        "short_calibration" => {
            let level = level(move |i, si| if si == 0 && i >= s { 30_000 } else { 0 });
            Plan { calibration: 34, level, labels: both(0, 90, InsufficientEvidence, &["no_calibration"]), ..with(TRIO) }
        }
        "dark_without_chain" => {
            let labels = vec![label(FAR, s, e, InsufficientEvidence, &["no_source_left"])];
            let there = Plan { sources: vec![], reading: dropped(move |x| x.during(s, e)), labels, ..with(QUARTET) };
            let level = level(move |i, _| if i >= s + 3 { 52_000 } else { 0 });
            let plan = Plan { level, labels: one(s + 3, s + 9, LegitimateChange, &["market_move"]), ..usual() };
            return Family { subjects: &[ONE], plan, second: far(there), ..Family::default() };
        }
        "dark_while_chain_moves" => {
            let reading = reading(move |o, x| {
                if x.si != 1 || !x.during(s, e) {
                    vec![o]
                } else if x.provider == "feed.b" {
                    vec![down(o)]
                } else {
                    vec![]
                }
            });
            Plan { reading, labels: two(s, e, Unknown, &["no_source_left"]), ..with(QUARTET) }
        }
        "one_against_one" => {
            let off = r.get(12_000, 30_000, "off");
            let reading = when(move |x| x.provider == "feed.b" && x.one(s, e), move |o, x| put(o, scaled(x.n, off)));
            Plan { reading, labels: one(s, e, Unknown, &["conflict"]), ..with(DUO) }
        }
        "quiet_slow_provider" => Plan { calibration: 200, reading: dropped(|x| x.provider == "feed.b" && phase(x.i, 4) != 0), ..with(TRIO) },
        "quiet_near_zero" => Plan { reading: when(|x| x.si == 1, |o, x| put(o, x.n - x.level)), ..with(TRIO) },
        "quiet_confirmed_migration" => {
            let since = move |p: &str| {
                if p == "feed.b" {
                    s
                } else if p == "feed.c" {
                    s + 9
                } else {
                    i64::MAX
                }
            };
            let reading = when(move |x| x.i >= since(x.provider), |o, _| Observation { schema_revision: "schema.v3".into(), ..trim(o, 4) });
            Plan { reading, ..with(QUARTET) }
        }
        "quiet_one_node_stops_finalizing" => Plan { sources: NODES.to_vec(), finals: stop(s, 90, Some("node.z")), ..usual() },
        "quiet_idle_market" => {
            let reading = when(move |x| r.get(0, 99, format!("idle|{}|{}", x.subject, x.i)) < 35, |o, _| idle(o));
            Plan { calibration: 120, reading, ..usual() }
        }
        "quiet_reorg_above_readings" => {
            // Feeds read ten blocks behind the head on the whole tape, below every removed block.
            let reading = all(|o, x| {
                let block = x.clock.block(x.t - 10 * BLOCK);
                Observation { effective_at: block.time, block: Some(block), ..o }
            });
            let heads = heads(move |h, x| vec![if x.i == s - 1 { Chain { block: x.clock.fork(x.t, "old"), ..h } } else { h }]);
            Plan { reading, heads, extra: forks(vec![fork("node.x", true, s, 9), fork("node.y", true, s, 9)]), ..usual() }
        }
        _ => panic!("unknown family"),
    };
    Family { plan, ..Family::default() }
}
