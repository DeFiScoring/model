//! Frozen calibration. It reads only records known by the end of its window,
//! and the engine refuses to decide inside that window.
//!
//! Provider lineage is fixed here. A record that later claims another upstream
//! does not make its provider independent.
use crate::config::Config;
use crate::observation::{ChainEvent, Draft, Observation, Record, Time, fixed, ppm};
use crate::robust::{Estimator, Half, beyond_mad, ceil_div, center, limit, median, median_level, mode, spread_limit};
use crate::{Error, Result};
use dsi_replay::canonical::digest;
use dsi_replay::rational::{Rat, Rounding};
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

/// What is usual, and who is behind whom.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Calibration {
    /// `dsi.anomaly-calibration/1`.
    pub schema: String,
    /// Start of the window, included.
    pub from: Time,
    /// End of the window, included.
    pub to: Time,
    /// Records inside the window.
    pub records: usize,
    /// Digest of their digests.
    pub records_digest: String,
    /// Digest of the settings.
    pub config_digest: String,
    /// Upstream of `network|provider:NAME` and `network|source:NAME`. Null when it named more than one, or none.
    pub upstreams: BTreeMap<String, Option<String>>,
    /// By name.
    pub networks: BTreeMap<String, NetworkCalibration>,
    /// By `network|subject|metric`.
    pub subjects: BTreeMap<String, SubjectCalibration>,
    /// Digest of everything above.
    pub digest: String,
}
/// The usual pace of a network.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NetworkCalibration {
    /// Time for each block, not for each reading: a source that is asked once a minute skips blocks.
    pub block_ms: Option<i64>,
    /// Usual time between new heads.
    pub head_interval_ms: Option<Half>,
    /// The longest usual time without one.
    pub stall_ms: Option<i64>,
    /// The rhythm of finality.
    pub finality: Option<Rhythm>,
}
/// How often the final block moves, by how many blocks, and how far it usually is behind the head.
///
/// A number of blocks means nothing by itself: 40 blocks are ten seconds on one
/// chain and seven hours on another. So both limits count usual updates.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rhythm {
    /// Updates in the window. Sources report the same chain, so this is the number of the best source and not a sum.
    pub updates: i64,
    /// Whether they are enough for a claim.
    pub sure: bool,
    /// Usual time between updates.
    pub step_ms: Half,
    /// Usual blocks in one update.
    pub step_blocks: Half,
    /// The longest usual time without a new final block.
    pub wait_ms: Half,
    /// The greatest usual distance to the head.
    pub lag: Half,
}
/// What is usual for one subject.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SubjectCalibration {
    /// By name.
    pub providers: BTreeMap<String, ProviderCalibration>,
    /// The one protocol that every reading names.
    pub protocol: Option<String>,
    /// The one unit.
    pub unit: Option<String>,
    /// The largest usual distance between sources.
    pub divergence_ppm: Option<i64>,
    /// Base of every ratio when the level passes near zero, otherwise 0.
    #[serde(with = "integer")]
    pub least_base: BigInt,
}
/// What is usual for one provider of a subject. A limit is null when there is too little history for it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProviderCalibration {
    /// Effective times in the window.
    pub readings: usize,
    /// Whether the usual move is known.
    pub sufficient: bool,
    /// Usual time between readings.
    pub cadence_ms: Option<Half>,
    /// The longest usual silence.
    pub silence_ms: Option<i64>,
    /// The largest usual age at collection.
    pub source_delay_ms: Option<i64>,
    /// The largest usual time from collection to use.
    pub index_delay_ms: Option<i64>,
    /// The largest usual number of blocks behind.
    pub block_lag: Option<i64>,
    /// The most repeats of one fact in a short time.
    pub repeats: i64,
    /// The largest usual distance between the time of a reading and of its block.
    pub block_skew_ms: Option<i64>,
    /// The smallest usual share of an answer.
    pub complete_ppm: Option<i64>,
    /// The largest usual move.
    pub move_ppm: Option<i64>,
    /// Usual decimals.
    pub decimals: Option<i64>,
    /// Schemas seen.
    pub schemas: Vec<String>,
    /// Models seen.
    pub models: Vec<String>,
    /// The share by which it is always off.
    pub offset_ppm: i64,
}
mod integer {
    use num_bigint::BigInt;
    use serde::{Deserialize, Deserializer, Serializer, de::Error};
    pub fn serialize<S: Serializer>(n: &BigInt, s: S) -> Result<S::Ok, S::Error> {
        s.collect_str(n)
    }
    pub fn deserialize<'de, D: Deserializer<'de>>(d: D) -> Result<BigInt, D::Error> {
        let text = String::deserialize(d)?;
        text.parse().ok().filter(|n: &BigInt| n.to_string() == text).ok_or_else(|| D::Error::custom("not an integer"))
    }
}

impl Calibration {
    fn sealed(&self) -> Result<String> {
        let mut v = serde_json::to_value(self).map_err(|_| Error::drift("calibration_altered"))?;
        v.as_object_mut().and_then(|o| o.remove("digest"));
        digest(&v)
    }
    /// Refuses a calibration that somebody changed.
    ///
    /// # Errors
    /// When the contents do not match the digest.
    pub fn verify(&self) -> Result<()> {
        if self.sealed()? == self.digest { Ok(()) } else { Err(Error::drift("calibration_altered")) }
    }
    /// Reads a stored calibration.
    ///
    /// # Errors
    /// When it is malformed or altered.
    pub fn read(v: &Value) -> Result<Self> {
        let c: Self = serde_json::from_value(v.clone()).map_err(|_| Error::usage("bad_calibration"))?;
        c.verify()?;
        Ok(c)
    }
}

fn gaps(xs: &[i64]) -> Vec<i64> {
    xs.windows(2).map(|w| w[1] - w[0]).collect()
}
/// The longest usual wait. Readings and blocks that come at random have a long
/// tail that the usual spread does not describe. When at least three waits in
/// the window exceed the usual limit, long waits are part of the pattern and
/// half as much again as the longest one is allowed. One or two are treated as
/// faults inside the window and change nothing.
fn wait_limit(xs: &[i64], k: i64, floor: Half) -> Option<i64> {
    let usual = limit(xs, k, floor)?;
    if xs.iter().filter(|x| **x > usual).count() < 3 {
        return Some(usual);
    }
    let longest = i128::from(xs.iter().copied().max().unwrap_or(0));
    Some(usual.max(ceil_div(3 * longest, 2)))
}
/// `lag_floor_blocks` behind on a fast chain. On a slow chain that would be hours, so there the same time counts, but never less than one block.
fn lag_floor(block_ms: Option<i64>, c: &Config) -> Half {
    let slow = |ms: i64| ceil_div(c.lag_floor_ms.into(), ms.max(1).into()).max(1);
    Half::whole(block_ms.map_or(c.lag_floor_blocks, |ms| slow(ms).min(c.lag_floor_blocks)))
}

/// The rhythm of one network from the final blocks that each source reported,
/// as pairs of time and height. None with fewer than three updates.
#[must_use]
pub fn finality_rhythm(marks: &BTreeMap<String, Vec<(i64, i64)>>, head_at: impl Fn(i64) -> Option<i64>, config: &Config) -> Option<Rhythm> {
    let (mut waits, mut sizes, mut lags, mut updates) = (vec![], vec![], vec![], 0);
    for rows in marks.values() {
        let mut top: Option<(i64, i64)> = None;
        let mut count = 0;
        for &(t, number) in rows {
            lags.extend(head_at(t).map(|h| h - number));
            if let Some((since, height)) = top {
                if number <= height {
                    continue;
                }
                // The first mark was already there when the window began, so the first wait is shorter than the real one. The
                // measured method counts it. Leaving it out changes limits and needs a new independent score.
                waits.push(t - since);
                sizes.push(number - height);
                count += 1;
            }
            top = Some((t, number));
        }
        updates = updates.max(count);
    }
    if updates < 3 || waits.is_empty() || lags.is_empty() {
        return None;
    }
    let (step_ms, step_blocks, missed) = (median(&waits)?, median(&sizes)?, config.finality_missed);
    // Updates that come irregularly have a tail. A value up to half above the usual limit belongs to it, and one more update
    // is allowed on top. Anything longer in the window was a fault and is not learned.
    let tail = |xs: &[i64], usual: i64, step: Half| {
        let longest = xs.iter().copied().filter(|x| i128::from(*x) * 2 <= i128::from(usual) * 3).max().unwrap_or(0).max(0);
        Half::whole(usual).max(Half::halves(2 * longest + step.twice()))
    };
    let wait = wait_limit(&waits, config.k, step_ms.times(missed).max(Half::whole(config.stall_floor_ms)))?;
    let far = limit(&lags, config.k, step_blocks.times(missed))?;
    Some(Rhythm {
        updates,
        sure: updates >= config.finality_min_updates,
        step_ms,
        step_blocks,
        wait_ms: tail(&waits, wait, step_ms),
        lag: tail(&lags, far, step_blocks),
    })
}

/// The window: both ends are included.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Window {
    /// Start.
    pub from: Time,
    /// End.
    pub to: Time,
}

/// Learns what is usual from the records that were known inside the window.
///
/// # Errors
/// When the window is empty or a setting is out of range.
pub fn calibrate(records: &[Record], window: Window, config: &Config) -> Result<Calibration> {
    let (a, b) = (window.from.ms, window.to.ms);
    if a >= b {
        return Err(Error::usage("bad_calibration_window"));
    }
    let config = &config.clone().checked()?;
    let mut inside: Vec<&Record> = records.iter().filter(|r| (a..=b).contains(&r.known()) && r.times()[0].ms >= a).collect();
    inside.sort_by(|x, y| x.known().cmp(&y.known()).then_with(|| x.id().cmp(y.id())));

    let mut upstreams: BTreeMap<String, Option<String>> = BTreeMap::new();
    let mut chains: BTreeMap<&str, Reports> = BTreeMap::new();
    let mut series: BTreeMap<String, BTreeMap<&str, Vec<&Observation>>> = BTreeMap::new();
    for r in &inside {
        let name = match &***r {
            Draft::Observation(o) => format!("{}|provider:{}", o.network, o.provider),
            Draft::Chain(c) => format!("{}|source:{}", c.network, c.source),
        };
        let named = r.upstream().map(str::to_owned);
        upstreams
            .entry(name)
            .and_modify(|up| {
                if *up != named {
                    *up = None
                }
            })
            .or_insert(named);
        match &***r {
            Draft::Observation(o) => series.entry(o.subject_key()).or_default().entry(&o.provider).or_default().push(o),
            Draft::Chain(c) => {
                let report = (c.first_known_at.ms, c.block.number);
                match c.event {
                    ChainEvent::Head => chains.entry(&c.network).or_default().heads.push(report),
                    ChainEvent::Finalized => chains.entry(&c.network).or_default().marks.entry(c.source.clone()).or_default().push(report),
                    ChainEvent::Reorg => {}
                }
            }
        }
    }
    for c in chains.values_mut() {
        c.top();
    }
    let networks: BTreeMap<String, NetworkCalibration> =
        chains.iter().filter(|(_, c)| !c.heads.is_empty()).map(|(n, c)| ((*n).to_owned(), c.calibrate(config))).collect();
    let subjects = series.iter().map(|(key, by)| {
        let network = key.split('|').next().unwrap_or("");
        let chain = chains.get(network);
        let block_ms = networks.get(network).and_then(|n| n.block_ms);
        let upstream_of = |p: &str| upstreams.get(&format!("{network}|provider:{p}")).cloned().flatten();
        (key.clone(), subject(by, chain, lag_floor(block_ms, config), upstream_of, config))
    });
    let subjects = subjects.collect();
    let mut out = Calibration {
        schema: "dsi.anomaly-calibration/1".into(),
        from: window.from,
        to: window.to,
        records: inside.len(),
        records_digest: digest(&inside.iter().map(|r| r.digest()).collect())?,
        config_digest: config.digest()?,
        upstreams,
        networks,
        subjects,
        digest: String::new(),
    };
    out.digest = out.sealed()?;
    Ok(out)
}

/// What the sources of one network reported, as pairs of time and height.
#[derive(Default)]
struct Reports {
    heads: Vec<(i64, i64)>,
    marks: BTreeMap<String, Vec<(i64, i64)>>,
    /// The highest head so far, in the order in which heads became known.
    tops: Vec<(i64, i64)>,
}
impl Reports {
    fn top(&mut self) {
        let mut top = -1;
        self.tops = self
            .heads
            .iter()
            .map(|&(t, n)| {
                top = top.max(n);
                (t, top)
            })
            .collect();
    }
    /// Highest head known at `t`.
    fn head_at(&self, t: i64) -> Option<i64> {
        let i = self.tops.partition_point(|x| x.0 <= t).checked_sub(1)?;
        Some(self.tops[i].1)
    }
    fn calibrate(&self, config: &Config) -> NetworkCalibration {
        // The first time that each height was known, over all sources.
        let mut firsts: BTreeMap<i64, i64> = BTreeMap::new();
        for (t, number) in &self.heads {
            firsts.entry(*number).or_insert(*t);
        }
        let mut times: Vec<i64> = firsts.values().copied().collect();
        times.sort_unstable();
        let step = gaps(&times);
        let ends = firsts.first_key_value().zip(firsts.last_key_value());
        let (blocks, took) = ends.map_or((0, 0), |((n0, t0), (n1, t1))| (n1 - n0, t1 - t0));
        let enough = config.enough(step.len());
        NetworkCalibration {
            block_ms: (enough && blocks > 0 && took > 0).then(|| (2 * took + blocks).div_euclid(2 * blocks)),
            head_interval_ms: median(&step).filter(|_| enough),
            stall_ms: wait_limit(&step, config.k, Half::whole(config.stall_floor_ms)).filter(|_| enough),
            finality: finality_rhythm(&self.marks, |t| self.head_at(t), config),
        }
    }
}

/// A usable level at its effective time.
struct Level {
    eff: i64,
    n: BigInt,
}

fn subject(
    by: &BTreeMap<&str, Vec<&Observation>>,
    chain: Option<&Reports>,
    lag_floor: Half,
    upstream_of: impl Fn(&str) -> Option<String>,
    config: &Config,
) -> SubjectCalibration {
    // A level that passes near zero has no useful ratio to itself. Its usual size is the base instead.
    let level = |r: &Observation| r.value.as_deref().and_then(fixed);
    let sizes: Vec<BigInt> = by.values().flatten().filter_map(|r| level(r)).map(|n| n.magnitude().clone().into()).collect();
    let usual = median_level(&sizes).unwrap_or_default();
    let least_base = if sizes.iter().any(|n| n * 4 < usual) { usual } else { BigInt::ZERO };

    let (mut protocols, mut units, mut values, mut providers) = (BTreeSet::new(), BTreeSet::new(), BTreeMap::new(), BTreeMap::new());
    for (p, rows) in by {
        // Each effective time once, at the newest revision known by the end of the window.
        let mut best: BTreeMap<i64, &Observation> = BTreeMap::new();
        for r in rows.iter().filter(|r| r.effective_at.ms <= r.collected_at.ms + config.skew_ms) {
            best.entry(r.effective_at.ms)
                .and_modify(|o| {
                    if r.revision > o.revision {
                        *o = r
                    }
                })
                .or_insert(r);
        }
        let valued: Vec<(&&Observation, Level)> = best.iter().filter_map(|(eff, r)| Some((r, Level { eff: *eff, n: level(r)? }))).collect();
        for (r, _) in &valued {
            protocols.extend(r.protocol.as_ref());
            units.insert(&r.unit);
        }
        let levels: Vec<Level> = valued.into_iter().map(|(_, l)| l).collect();
        providers.insert((*p).to_owned(), provider(rows, &best, &levels, &least_base, chain, lag_floor, config));
        values.insert(*p, levels);
    }
    let (divergence_ppm, offsets) = divergence(&values, upstream_of, config, &least_base);
    for (p, c) in &mut providers {
        c.offset_ppm = offsets.get(p.as_str()).copied().unwrap_or(0);
    }
    let one = |xs: BTreeSet<&String>| if xs.len() == 1 { xs.first().map(|x| (*x).clone()) } else { None };
    SubjectCalibration { providers, protocol: one(protocols), unit: one(units), divergence_ppm, least_base }
}

fn provider(
    rows: &[&Observation],
    best: &BTreeMap<i64, &Observation>,
    levels: &[Level],
    least: &BigInt,
    chain: Option<&Reports>,
    lag_floor: Half,
    config: &Config,
) -> ProviderCalibration {
    let (window, k) = (config.window(), config.k);
    let ns: Vec<BigInt> = levels.iter().map(|l| l.n.clone()).collect();
    let devs: Vec<i64> = (window..ns.len()).filter_map(|i| Some(ppm(&ns[i], &center(&ns[i - window..i], config.estimator)?, least))).collect();
    let enough = config.enough(devs.len());
    let col = |f: &dyn Fn(&Observation) -> Option<i64>| best.values().filter_map(|r| f(r)).collect::<Vec<i64>>();
    let delay = |f: &dyn Fn(&Observation) -> Option<i64>, floor: i64| if enough { limit(&col(f), k, Half::whole(floor)) } else { None };
    let lag = col(&|r| Some((chain?.head_at(r.collected_at.ms)? - r.block.as_ref()?.number).max(0)));
    let regular = best.len() > window;
    let cadence_ms = if regular { median(&gaps(&best.keys().copied().collect::<Vec<_>>())) } else { None };
    let known: BTreeSet<i64> = rows.iter().map(|r| r.first_known_at.ms).collect();
    let silence = |c: Half| wait_limit(&gaps(&known.into_iter().collect::<Vec<_>>()), k, c.times(config.silence_cadences));
    let largest_move =
        || if config.estimator == Estimator::Fixed { config.fixed_ppm } else { spread_limit(&devs, config.estimator, k).max(config.move_floor_ppm) };
    let names = |f: &dyn Fn(&Observation) -> Option<String>| best.values().filter_map(|r| f(r)).collect::<BTreeSet<_>>().into_iter().collect();
    ProviderCalibration {
        readings: best.len(),
        sufficient: enough,
        cadence_ms,
        silence_ms: cadence_ms.and_then(silence),
        source_delay_ms: delay(&|r| Some(r.collected_at.ms - r.effective_at.ms), config.delay_floor_ms),
        index_delay_ms: delay(&|r| Some(r.first_known_at.ms - r.collected_at.ms), config.delay_floor_ms),
        block_lag: if config.enough(lag.len()) { limit(&lag, k, lag_floor) } else { None },
        repeats: usual_repeats(rows, config.hold()),
        block_skew_ms: delay(&|r| Some((r.effective_at.ms - r.block.as_ref()?.time.ms).abs()), config.skew_ms),
        complete_ppm: least_complete(best, config.complete_slack_ppm),
        move_ppm: enough.then(largest_move),
        decimals: mode(&col(&|r| r.value.as_ref().map(|_| r.decimals))),
        schemas: names(&|r| Some(r.schema_revision.clone())),
        models: names(&|r| r.model_revision.clone()),
        offset_ppm: 0,
    }
}

/// The usual share of an answer less the slack, rounded down.
fn least_complete(best: &BTreeMap<i64, &Observation>, slack: i64) -> Option<i64> {
    let mut shares: Vec<Rat> =
        best.values().filter_map(|r| r.completeness).filter_map(|c| Rat::new(BigInt::from(c.received) * 1_000_000, c.expected).ok()).collect();
    shares.sort();
    let m = shares.len() / 2;
    let high = shares.get(m)?.clone();
    let middle = if shares.len() % 2 == 1 { high } else { (&high + shares.get(m.checked_sub(1)?)?).div(&Rat::int(2)).ok()? };
    i64::try_from(middle.round(Rounding::Floor) - slack).ok() // a share is never above all
}

/// The most repeats of one fact that this provider sent within `span`. A slow chain or a polling collector repeats all the time.
fn usual_repeats(rows: &[&Observation], span: i64) -> i64 {
    let mut first = BTreeSet::new();
    let times: Vec<i64> = rows.iter().filter(|r| !first.insert(r.fact())).map(|r| r.first_known_at.ms).collect();
    let within = |(i, t): (usize, &i64)| i + 1 - times.partition_point(|x| *x < t - span);
    times.iter().enumerate().map(within).max().and_then(|n| i64::try_from(n).ok()).unwrap_or(0)
}

/// How far sources usually lie apart. Readings are paired by nearest time,
/// within half a tick, because feeds need not read at the same instant. Each
/// upstream counts once: a mirror repeats its upstream and would make the spread
/// too small. A provider that is always off by the same share gets that share as
/// its offset.
fn divergence<'a>(
    values: &BTreeMap<&'a str, Vec<Level>>,
    upstream_of: impl Fn(&str) -> Option<String>,
    config: &Config,
    least: &BigInt,
) -> (Option<i64>, BTreeMap<&'a str, i64>) {
    let mut feeds: Vec<(&str, &[Level], String, usize)> = vec![];
    for (p, xs) in values.iter().filter(|(_, xs)| !xs.is_empty()) {
        feeds.push((p, xs, upstream_of(p).unwrap_or_else(|| format!("alone:{p}")), 0));
    }
    let Some(longest) = feeds.iter().map(|f| f.1.len()).max() else { return (None, BTreeMap::new()) };
    let lead = feeds.iter().find(|f| f.1.len() == longest).map_or(&[][..], |f| f.1);
    let mut devs: BTreeMap<&str, Vec<i64>> = BTreeMap::new();
    let mut rows: Vec<Vec<(&str, i64)>> = vec![];
    for Level { eff, .. } in lead {
        let mut found: Vec<(&str, &BigInt, &str)> = vec![];
        for (p, xs, up, at) in &mut feeds {
            while xs.get(*at + 1).is_some_and(|x| (x.eff - eff).abs() <= (xs[*at].eff - eff).abs()) {
                *at += 1;
            }
            if 2 * (xs[*at].eff - eff).abs() <= config.tick_ms {
                found.push((p, &xs[*at].n, up));
            }
        }
        let mut seen = BTreeSet::new();
        let apart: Vec<_> = found.iter().filter(|f| seen.insert(f.2)).collect();
        if apart.len() < 2 {
            continue;
        }
        let Some(middle) = median_level(&apart.iter().map(|f| f.1.clone()).collect::<Vec<_>>()) else { continue };
        for (p, n, _) in &found {
            devs.entry(p).or_default().push(ppm(n, &middle, least));
        }
        rows.push(apart.iter().map(|(p, n, _)| (*p, ppm(n, &middle, least))).collect());
    }
    let mut offsets = BTreeMap::new();
    for (p, xs) in &devs {
        let usual = median(xs).unwrap_or_default().round();
        let rest: Vec<i64> = xs.iter().map(|x| x - usual).collect();
        let constant = config.enough(xs.len()) && usual.abs() > 1 && beyond_mad(usual.abs(), &rest, config.k) && usual.abs() < 500_000;
        offsets.insert(*p, if constant { usual } else { 0 });
    }
    // Pairs, as in the comparison itself. Against the middle source, that source is always at zero and hides the spread.
    let level = |(p, d): &(&str, i64)| d - offsets.get(p).copied().unwrap_or(0);
    let pairs = |r: &Vec<(&str, i64)>| r.iter().enumerate().flat_map(|(i, x)| r[i + 1..].iter().map(move |y| (level(x) - level(y)).abs())).collect::<Vec<_>>();
    let apart: Vec<i64> = rows.iter().flat_map(pairs).collect();
    (config.enough(apart.len()).then(|| spread_limit(&apart, Estimator::Mad, config.k).max(config.divergence_floor_ppm)), offsets)
}
