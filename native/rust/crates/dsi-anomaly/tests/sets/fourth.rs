//! Fourth set: 32 families, four seeds each. Chains here have their own block times.
use super::{
    Case, Draws, Family, Memory, Names, ONE, PAIRED, QUARTET, Set, TRIO, TWO, accept, all, at, bent, both, corrected, down, dropped, during, heads, idle,
    label, level, mark, model, next, older, phase, reading, recalled, restate, slot, when,
};
use dsi_anomaly::classify::Category::{ChainIncident, LegitimateChange, ModelRevision, ProviderIncident, Quiet, SharedUpstreamFailure, Unknown};
use dsi_anomaly::observation::{Block, Observation, Time};
use dsi_anomaly::synthetic::{Clock, Plan, Scenario, Spot, TICK, hash};
use std::collections::BTreeSet;
use std::rc::Rc;

pub const SET: Set = Set {
    name: "fourth",
    seeds: &[9011, 9187, 9341, 9533],
    scenario,
    families: &[
        "pow_chain_halts",
        "two_second_chain_halts",
        "fast_chain_one_feed_behind",
        "quiet_fast_blocks",
        "quiet_pow_long_wait",
        "quiet_uneven_blocks",
        "outage_inside_silence",
        "dark_inside_silence",
        "quiet_bursts",
        "quiet_longest_silence",
        "pow_mirrors_keep_old_block",
        "two_upstreams_in_turn",
        "twin_stays_right",
        "batches_for_some_values",
        "correction_withdrawn",
        "quiet_correction_batches",
        "volatility_stays_high",
        "step_then_half_back",
        "trend_speeds_up",
        "quiet_steady_trend",
        "quiet_always_volatile",
        "sparse_source_wrong",
        "move_between_sparse_updates",
        "random_gaps_then_outage",
        "quiet_ten_minute_readings",
        "quiet_random_gaps",
        "three_ways_then_one_apart",
        "split_here_move_there",
        "quiet_three_known_levels",
        "new_model_during_move",
        "one_restates_its_past",
        "quiet_known_models_alternate",
    ],
};
const TICKS: i64 = 120;
fn scenario(family: &str, seed: u32, incident: bool) -> Scenario {
    let key = format!("fourth.{family}.{seed}");
    let r = Draws(key.clone());
    let s = r.get(18, 34, "onset");
    let e = s + r.get(14, 30, "length");
    let start = at("2027-01-04T03:00:00Z") + (slot(&SET, family, seed) * 930 + r.get(0, 160, "start")) * TICK;
    build(family, Case { s, e, r, incident }).build(family, &key, "net.synthetic", Time::at(start), TICKS, incident)
}

/// A chain with its own block times, in milliseconds from the start of the
/// scenario. After the calibration no wait is longer than the longest one in it,
/// apart from a halt: blocks due in its ticks appear at its end.
struct Ledger {
    times: Vec<i64>,
    tag: i64,
    base: i64,
    longest: i64,
    depth: i64,
}
impl Ledger {
    /// `gap(k, at, longest)` is the wait after block `k`.
    fn new(r: &Draws, calibration: i64, depth: i64, halt: Option<(i64, i64)>, mut gap: impl FnMut(i64, i64, i64) -> i64) -> Rc<Self> {
        let (mut times, mut longest, mut at) = (vec![-calibration * TICK], 0, -calibration * TICK);
        while at < TICKS * TICK {
            let wait = gap(times.len() as i64, at, longest);
            if at + wait <= 0 {
                longest = longest.max(wait);
            }
            at += if at + wait <= 0 { wait } else { wait.min(longest) };
            if let Some((_, end)) = halt.filter(|(from, to)| during(at, from * TICK, to * TICK)) {
                at = end * TICK;
            }
            times.push(at);
        }
        Rc::new(Self { times, tag: r.get(1, 1_000_000_000, "chain"), base: r.get(1_000_000, 9_000_000, "height"), longest, depth })
    }
    /// Position of the last block at that time.
    fn last_at(&self, ms: i64) -> i64 {
        (self.times.partition_point(|t| *t <= ms) as i64 - 1).max(0)
    }
    fn last(&self, i: i64) -> i64 {
        self.last_at(i * TICK)
    }
    fn time(&self, k: i64) -> i64 {
        self.times[k as usize]
    }
    fn block(&self, clock: &Clock, k: i64) -> Block {
        let number = self.base + k;
        Block { number, hash: hash(&format!("{}|{number}", self.tag)), time: Time::at(clock.tick(0) + self.time(k)) }
    }
    /// First tick at which block `k` can be read.
    fn seen(&self, k: i64) -> i64 {
        -(-self.time(k)).div_euclid(TICK)
    }
    /// The first tick after which a stop is longer than any wait in the calibration window.
    fn overdue(&self, s: i64) -> i64 {
        (self.time(self.last_at(s * TICK - 1)) + self.longest).div_euclid(TICK) + 1
    }
    /// A reading of the newest block. Between two blocks a source can only repeat itself.
    fn read(&self, o: Observation, x: &Spot<'_>, past: &Memory, behind: i64) -> Observation {
        let k = self.last_at(x.i * TICK - behind);
        let b = self.block(x.clock, k);
        Observation { effective_at: b.time, block: Some(b), ..older(o, past.at(x, self.time(k).div_euclid(TICK))) }
    }
}
/// A family on such a chain. `late` holds a provider back, and `hears` a node, in milliseconds.
fn on(chain: &Rc<Ledger>, late: fn(&str) -> i64, hears: impl Fn(&str, i64) -> i64 + 'static) -> Family {
    let (a, b, c) = (Rc::clone(chain), Rc::clone(chain), Rc::clone(chain));
    Family {
        habit: recalled(move |o, x, past| a.read(o, x, past, late(x.provider))),
        head_habit: heads(move |h, x| vec![mark(h, b.block(x.clock, b.last_at(x.i * TICK - hears(x.source, x.i))))]),
        final_habit: heads(move |h, x| {
            let k = c.last(x.i) - c.depth;
            if k < 0 { vec![] } else { vec![mark(h, c.block(x.clock, k))] }
        }),
        ..Family::default()
    }
}
fn plain(chain: &Rc<Ledger>) -> Family {
    on(chain, |_| 0, |_, _| 0)
}
/// Waits in seconds as on a proof-of-work chain: quantiles of an exponential law with a mean of 10 minutes.
const WAITS: [i64; 16] = [19, 59, 102, 148, 198, 253, 313, 380, 454, 541, 641, 761, 912, 1_114, 1_420, 1_900];
fn mined(r: &Draws) -> impl Fn(i64) -> i64 + use<> {
    let r = r.clone();
    move |k| (WAITS[r.get(0, 15, format!("wait|{k}")) as usize] + r.get(0, 18, format!("second|{k}"))) * 1_000
}
/// Silent and busy periods over the whole tape: the silent ticks.
fn bursts(r: &Draws, silent: (i64, i64)) -> impl Fn(i64) -> bool + use<> {
    let (mut idle, mut i, mut k) = (BTreeSet::new(), -300, 0);
    while i < TICKS {
        let from = i + r.get(4, 10, format!("busy|{k}"));
        i = from + r.get(5, 20, format!("idle|{k}"));
        idle.extend(from..i);
        k += 1;
    }
    move |i| during(i, silent.0, silent.1) || idle.contains(&i)
}
/// Skips about 4 of 10 readings of each source, but never more than 4 in a row.
fn present(r: &Draws) -> impl Fn(&str, &str, i64) -> bool + use<> {
    let r = r.clone();
    move |subject, p, i| phase(i, 5) == r.get(0, 4, format!("sure|{subject}|{p}")) || r.get(0, 9, format!("skip|{subject}|{p}|{i}")) >= 4
}
const TWO_PAIRS: Names =
    &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.e", "up.four"), ("feed.d", "up.one"), ("feed.h", "up.two")];
const SIX: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.e", "up.four"), ("feed.g", "up.five"), ("feed.h", "up.six")];

#[allow(clippy::too_many_lines)] // one arm per family
fn build(family: &str, Case { s, e, r, incident }: Case) -> Family {
    let one = |from, to, category, causes| vec![label(ONE, from, to, category, causes)];
    let two = |from, to, category, causes| vec![label(TWO, from, to, category, causes)];
    let with = |calibration, providers: Names| Plan { calibration, providers: providers.to_vec(), ..Plan::default() };
    let halt = |e| incident.then_some((s, e));
    let mut habit = None;
    let mut subjects: &'static [&'static str] = &[ONE, TWO];
    let plan = match family {
        "pow_chain_halts" => {
            let e = r.get(102, 112, "resume");
            let gap = mined(&r);
            let chain = Ledger::new(&r, 640, 6, halt(e), |k, _, _| gap(k));
            let labels = one(chain.overdue(s), e, ChainIncident, &["halt"]);
            return Family { subjects: &[ONE], plan: Plan { labels, ..with(640, TRIO) }, ..plain(&chain) };
        }
        "two_second_chain_halts" => {
            let e = s + r.get(12, 22, "halt");
            let chain = Ledger::new(&r, 90, 90, halt(e), |_, _, _| 2_000);
            return Family { plan: Plan { labels: both(chain.overdue(s), e, ChainIncident, &["halt"]), ..with(90, PAIRED) }, ..plain(&chain) };
        }
        "fast_chain_one_feed_behind" => {
            // 150 blocks in a tick, so a few ticks are many hundred blocks. The market is calm: only the blocks tell.
            let chain = Ledger::new(&r, 90, 32, None, |_, _, _| 400);
            let behind = r.get(4, 8, "behind");
            let lag = move |x: &Spot<'_>| x.provider == "feed.b" && x.during(s, e);
            let reading = recalled(move |o, x, past| if lag(x) { older(o, past.at(x, x.i - behind)) } else { o });
            return Family { plan: Plan { reading, labels: both(s, e, ProviderIncident, &["rpc_lag"]), ..with(90, TRIO) }, ..plain(&chain) };
        }
        "quiet_fast_blocks" => {
            // Sources read 2 and 4 seconds apart, which is 5 and 10 blocks.
            let chain = Ledger::new(&r, 90, 32, None, |_, _, _| 400);
            let late = |p: &str| {
                if p == "feed.b" {
                    2_000
                } else if p == "feed.c" {
                    4_000
                } else {
                    0
                }
            };
            return Family { plan: with(90, TRIO), ..on(&chain, late, |_, _| 0) };
        }
        "quiet_pow_long_wait" => {
            // One wait is almost as long as the longest one in calibration.
            let (gap, mut waited) = (mined(&r), false);
            let chain = Ledger::new(&r, 640, 6, None, |k, at, longest| {
                if waited || at < s * TICK {
                    return gap(k);
                }
                waited = true;
                longest * 95 / 100
            });
            return Family { subjects: &[ONE], plan: with(640, TRIO), ..plain(&chain) };
        }
        "quiet_uneven_blocks" => {
            // A block every 4 to 10 ticks. The second node hears of each one up to 90 seconds later.
            let chain = Ledger::new(&r, 480, 4, None, |k, _, _| r.get(240, 600, format!("wait|{k}")) * 1_000);
            let (its, draws) = (Rc::clone(&chain), r.clone());
            let hears = move |source: &str, i| if source == "node.y" { draws.get(0, 90, format!("hears|{}", its.last(i))) * 1_000 } else { 0 };
            return Family { plan: with(480, TRIO), ..on(&chain, |_| 0, hears) };
        }
        "outage_inside_silence" => {
            let silent = bursts(&r, (s - 5, e + 5));
            habit = when(move |x| x.si == 0 && silent(x.i), |o, _| idle(o));
            let reading = when(move |x| x.provider == "feed.c" && x.one(s, e), |o, _| down(o));
            Plan { reading, labels: one(s, e, ProviderIncident, &["outage"]), ..with(300, QUARTET) }
        }
        "dark_inside_silence" => {
            // Nobody affirms the silence any more, while the chain advances.
            let e = s + r.get(8, 16, "dark");
            let silent = bursts(&r, (s - 6, e + 6));
            habit = when(move |x| x.si == 1 && silent(x.i), |o, _| idle(o));
            Plan { reading: dropped(move |x| x.si == 1 && x.during(s, e)), labels: two(s, e, Unknown, &["no_source_left"]), ..with(300, TRIO) }
        }
        "quiet_bursts" => {
            let silent = bursts(&r, (0, 0));
            habit = when(move |x| silent(x.i), |o, _| idle(o));
            with(300, TRIO)
        }
        "quiet_longest_silence" => {
            // Every source affirms a silence that is at least twice as long as any before.
            let silent = bursts(&r, (s, s + r.get(42, 60, "long")));
            habit = when(move |x| silent(x.i), |o, _| idle(o));
            with(300, TRIO)
        }
        "pow_mirrors_keep_old_block" => {
            let gap = mined(&r);
            let chain = Ledger::new(&r, 640, 6, None, |k, _, _| gap(k));
            let k = chain.last(s - 1);
            let from = chain.seen(k + 1);
            let second = chain.seen(k + 2).max(from + 1);
            let e = (from + r.get(30, 44, "stuck")).max(second + 12).min(TICKS - 6);
            let stuck = move |x: &Spot<'_>| x.upstream == "up.one" && x.during(s, e);
            let reading = recalled(move |o, x, past| if stuck(x) { older(o, past.at(x, s - 1)) } else { o });
            let of = |from, to| label(ONE, from, to, SharedUpstreamFailure, &["shared_upstream", "stale_feed"]);
            let plan = Plan { reading, labels: vec![accept(of(from, second), Quiet), of(second, e)], ..with(640, PAIRED) };
            return Family { subjects: &[ONE], plan, ..plain(&chain) };
        }
        "two_upstreams_in_turn" => {
            let p = s + r.get(10, 16, "first");
            let q = p + r.get(4, 7, "healthy");
            let z = q + r.get(10, 18, "second");
            let off = -r.get(12_000, 25_000, "off");
            let reading = all(move |o, x| {
                if x.upstream == "up.one" && x.during(s, p) {
                    bent(o, off)
                } else if x.upstream == "up.two" && x.during(q, z) {
                    down(o)
                } else {
                    o
                }
            });
            let labels =
                [both(s, p, SharedUpstreamFailure, &["shared_upstream", "wrong_value"]), both(q, z, SharedUpstreamFailure, &["shared_upstream", "outage"])];
            Plan { reading, labels: labels.concat(), ..with(90, TWO_PAIRS) }
        }
        "twin_stays_right" => {
            let off = r.get(10_000, 22_000, "off");
            let reading = when(move |x| x.provider == "feed.a" && x.si == 1 && x.during(s, e), move |o, _| bent(o, off));
            Plan { reading, labels: two(s, e, ProviderIncident, &["wrong_value"]), ..with(90, PAIRED) }
        }
        "batches_for_some_values" => {
            // The two older parts are corrected 40 ticks later and more, 8 ticks apart. The last part never is.
            let e = s + 16;
            let first = e + r.get(40, 55, "batch");
            let off = r.get(9_000, 18_000, "off");
            let batch = move |i| if i < s + 5 { first } else { first + 8 };
            let reading = reading(move |o, x| {
                if x.provider != "feed.c" || !x.one(s, e) {
                    vec![o]
                } else if x.i < s + 10 {
                    vec![bent(o.clone(), off), restate(o.clone(), &o, 1, x.clock.tick(batch(x.i)) + 2_000 + (x.i - s) * 150)]
                } else {
                    vec![bent(o, off)]
                }
            });
            let part = |from| corrected(label(ONE, from, from + 5, ProviderIncident, &["wrong_value"]), batch(from), Quiet);
            Plan { reading, labels: vec![part(s), part(s + 5), label(ONE, s + 10, e, ProviderIncident, &["wrong_value"])], ..with(90, TRIO) }
        }
        "correction_withdrawn" => {
            // The correction is right. A second one brings the wrong value back.
            let e = s + r.get(8, 14, "wrong");
            let first = e + r.get(8, 14, "first");
            let second = first + r.get(12, 20, "second");
            let off = -r.get(10_000, 20_000, "off");
            let reading = reading(move |o, x| {
                if x.provider != "feed.b" || x.si != 1 || !x.during(s, e) {
                    return vec![o];
                }
                let (wrong, wait) = (bent(o.clone(), off), 2_000 + (x.i - s) * 150);
                let fixes = [restate(o.clone(), &o, 1, x.clock.tick(first) + wait), restate(wrong.clone(), &o, 2, x.clock.tick(second) + wait)];
                [wrong].into_iter().chain(fixes).collect()
            });
            let labels = vec![corrected(label(TWO, s, e, ProviderIncident, &["wrong_value"]), second, ProviderIncident)];
            Plan { reading, labels, ..with(90, QUARTET) }
        }
        "quiet_correction_batches" => {
            // Every 40 ticks one source restates its last 30 readings by at most 300 ppm.
            habit = reading(move |o, x| {
                let wait = 40 - phase(x.i, 40);
                if x.provider != "feed.b" || wait > 30 || x.i + wait >= TICKS {
                    return vec![o];
                }
                let polished = bent(o.clone(), r.get(-300, 300, format!("polish|{}|{}", x.subject, x.i)));
                let fix = restate(polished, &o, 1, x.clock.tick(x.i + wait) + 7_000 + (30 - wait) * 100);
                vec![o, fix]
            });
            with(240, TRIO)
        }
        "volatility_stays_high" => {
            let swing = move |i: i64| (if i % 2 == 0 { -1 } else { 1 }) * r.get(15_000, 30_000, format!("swing|{i}"));
            let level = level(move |i, si| if si == 1 && i >= s { swing(i) } else { 0 });
            Plan { level, labels: two(s, TICKS, LegitimateChange, &["volatility"]), ..with(90, TRIO) }
        }
        "step_then_half_back" => {
            let step = r.get(30_000, 50_000, "step");
            let back = s + r.get(20, 32, "back");
            let labels = [one(s, s + 6, LegitimateChange, &["market_move"]), one(back, back + 6, LegitimateChange, &["market_move"])];
            let level = level(move |i, si| {
                if si != 0 || i < s {
                    0
                } else if i < back {
                    step
                } else {
                    step / 2
                }
            });
            Plan { level, labels: labels.concat(), ..with(90, QUARTET) }
        }
        "trend_speeds_up" => {
            // 100 ppm in a tick for 20 ticks, then 40 to 60 times as fast for 10 to 14 ticks.
            let p = s + 20;
            let n = r.get(10, 14, "fast");
            let pace = r.get(4_000, 6_000, "pace");
            let level = level(move |i, si| if si == 0 { 100 * (i - s).clamp(0, 20) + pace * (i - p + 1).clamp(0, n) } else { 0 });
            Plan { level, labels: one(p, p + n + 5, LegitimateChange, &["market_move"]), ..with(90, TRIO) }
        }
        "quiet_steady_trend" => {
            habit = all(|o, x| bent(o, 180 * (x.i + 240)));
            with(240, TRIO)
        }
        "quiet_always_volatile" => {
            habit = all(move |o, x| bent(o, r.get(-6_000, 6_000, format!("swing|{}|{}", x.subject, x.i))));
            with(240, TRIO)
        }
        "sparse_source_wrong" => {
            let from = next(s, 8);
            let to = from + 8 * r.get(4, 6, "updates");
            let off = r.get(15_000, 30_000, "off");
            habit = dropped(|x| x.provider == "feed.e" && phase(x.i, 8) != 0);
            let reading = when(move |x| x.provider == "feed.e" && x.si == 1 && x.during(from, to), move |o, _| bent(o, off));
            Plan { reading, labels: two(from, to, ProviderIncident, &["wrong_value"]), ..with(480, QUARTET) }
        }
        "move_between_sparse_updates" => {
            // The sparse source shows the move 7 to 11 ticks later than the others. It had nothing to report before.
            let from = next(s, 12) + r.get(1, 5, "after");
            let jump = -r.get(20_000, 40_000, "jump");
            habit = dropped(|x| x.provider == "feed.e" && phase(x.i, 12) != 0);
            subjects = &[ONE];
            Plan {
                level: level(move |i, _| if i >= from { jump } else { 0 }),
                labels: one(from, from + 6, LegitimateChange, &["market_move"]),
                ..with(640, QUARTET)
            }
        }
        "random_gaps_then_outage" => {
            let here = present(&r);
            let late = |subject| {
                let seen = |i: &i64| here(subject, "feed.c", *i);
                let ticks: Vec<i64> = (-240..0).filter(seen).collect();
                let longest = ticks.windows(2).map(|w| w[1] - w[0]).max().unwrap_or(0);
                let last = (-240..s).rev().find(seen).expect("a reading");
                label(subject, last + longest + 1, (e + 8..).find(seen).expect("a reading"), ProviderIncident, &["outage"])
            };
            let labels = vec![late(ONE), late(TWO)];
            habit = dropped(move |x| !here(x.subject, x.provider, x.i));
            Plan { reading: dropped(move |x| x.provider == "feed.c" && x.during(s, e + 8)), labels, ..with(240, QUARTET) }
        }
        "quiet_ten_minute_readings" => {
            habit = dropped(|x| phase(x.i, 10) != 0);
            subjects = &[ONE];
            with(640, TRIO)
        }
        "quiet_random_gaps" => {
            let here = present(&r);
            habit = dropped(move |x| !here(x.subject, x.provider, x.i));
            with(240, TRIO)
        }
        "three_ways_then_one_apart" => {
            let p = s + r.get(9, 16, "split");
            let q = p + r.get(9, 16, "apart");
            let (up, low) = (r.get(15_000, 25_000, "up"), -r.get(15_000, 25_000, "low"));
            let reading = all(move |o, x| {
                if x.provider == "feed.b" && x.one(s, p) {
                    bent(o, up)
                } else if x.provider == "feed.c" && x.one(s, q) {
                    bent(o, low)
                } else {
                    o
                }
            });
            Plan { reading, labels: [one(s, p, Unknown, &["conflict"]), one(p, q, ProviderIncident, &["wrong_value"])].concat(), ..with(90, TRIO) }
        }
        "split_here_move_there" => {
            let off = -r.get(12_000, 26_000, "off");
            let jump = r.get(20_000, 35_000, "jump");
            let moved = move |x: &Spot<'_>| x.one(s, e) && ["feed.b", "feed.e", "feed.h"].contains(&x.provider);
            let labels = [one(s, e, Unknown, &["conflict"]), two(s + 4, s + 10, LegitimateChange, &["market_move"])];
            let level = level(move |i, si| if si == 1 && i >= s + 4 { jump } else { 0 });
            Plan { level, reading: when(moved, move |o, _| bent(o, off)), labels: labels.concat(), ..with(90, SIX) }
        }
        "quiet_three_known_levels" => {
            habit = all(|o, x| {
                bent(
                    o,
                    if x.provider == "feed.b" {
                        5_000
                    } else if x.provider == "feed.c" {
                        -9_000
                    } else {
                        0
                    },
                )
            });
            with(90, TRIO)
        }
        "new_model_during_move" => {
            // Everybody moves. One source changes its model at the same tick and goes back to the old one later.
            let jump = r.get(25_000, 40_000, "jump");
            let off = r.get(8_000, 14_000, "off");
            habit = all(|o, _| model(o, "model.v7"));
            let reading = when(move |x| x.provider == "feed.c" && x.one(s, e), move |o, _| model(bent(o, off), "model.v8"));
            let labels = [one(s, e, ModelRevision, &["model_revision", "market_move"]), two(s, s + 6, LegitimateChange, &["market_move"])];
            Plan { level: level(move |i, _| if i >= s { jump } else { 0 }), reading, labels: labels.concat(), ..with(90, QUARTET) }
        }
        "one_restates_its_past" => {
            // One source moves to a new model and restates everything since tick 0 under it.
            let off = -r.get(9_000, 16_000, "off");
            habit = all(|o, _| model(o, "model.v3"));
            let reading = reading(move |o, x| {
                if x.provider != "feed.b" || x.i < 0 {
                    return vec![o];
                }
                let anew = model(bent(o.clone(), off), "model.v4");
                if x.i >= s { vec![anew] } else { vec![o.clone(), restate(anew, &o, 1, x.clock.tick(s) + 7_000 + x.i * 150)] }
            });
            Plan { reading, labels: both(s, TICKS, ModelRevision, &["model_revision"]), ..with(90, TRIO) }
        }
        "quiet_known_models_alternate" => {
            // One source changes between two models every 40 ticks, 500 ppm apart. Both are in calibration.
            let second = |x: &Spot<'_>| x.provider == "feed.c" && phase(x.i, 80) >= 40;
            habit = all(move |o, x| if second(x) { model(bent(o, 500), "model.v2") } else { model(o, "model.v1") });
            with(240, TRIO)
        }
        _ => panic!("unknown family"),
    };
    Family { subjects, plan, habit, ..Family::default() }
}
