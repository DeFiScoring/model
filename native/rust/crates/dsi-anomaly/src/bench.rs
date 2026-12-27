//! Long replay on a generated tape. The tape is produced tick by tick, so the
//! measured memory is the engine's and not the tape's. The caller passes the
//! clock in; only times depend on it.
use crate::calibrate::{Window, calibrate};
use crate::config::Config;
use crate::engine::{Engine, Event};
use crate::evaluate::fixed_threshold;
use crate::observation::{Basis, Block, Chain, ChainEvent, Draft, Finality, Observation, Record, Status, Time};
use crate::parts;
use crate::synthetic::{BLOCK, TICK, between, hash, shifted, text};
use crate::{Error, Result};
use serde::Serialize;
use std::cell::RefCell;
use std::collections::BTreeMap;

const FEEDS: [(&str, &str); 4] = [("a", "up.one"), ("b", "up.two"), ("c", "up.three"), ("d", "up.one")];
const LEVEL: i128 = 100_000_000_000;
const CALIBRATION: i64 = 120;
const START: Time = Time::at(1_769_904_000_000);

/// Every subject from four feeds, two heads and two finalized marks per tick, with some faults mixed in.
pub struct LongTape {
    seed: String,
    state: Vec<i64>,
    /// Corrections wait for the tick in which they become known.
    later: Vec<Observation>,
    i: i64,
}
impl LongTape {
    /// A tape that never ends.
    #[must_use]
    pub fn new(seed: &str, subjects: usize) -> Self {
        Self { seed: seed.to_owned(), state: vec![0; subjects], later: vec![], i: 0 }
    }
    fn block(&self, n: i64) -> Block {
        Block { number: 1_000_000 + n, hash: hash(&parts![self.seed, n]), time: START.plus(n * BLOCK) }
    }
}
impl Iterator for LongTape {
    type Item = Vec<Draft>;
    /// The records of one tick. Delivery order is not known-time order: it is shuffled inside the tick, reproducibly.
    fn next(&mut self) -> Option<Vec<Draft>> {
        let (i, t) = (self.i, START.ms + self.i * TICK);
        self.i += 1;
        let (at, seed) = (self.block(i * 5), self.seed.clone());
        let seed = seed.as_str();
        let (due, later) = std::mem::take(&mut self.later).into_iter().partition(|o: &Observation| o.first_known_at.ms < t + TICK);
        self.later = later;
        let mut rows: Vec<Draft> = Vec::into_iter(due).map(Draft::Observation).collect();
        for (s, level) in self.state.iter_mut().enumerate() {
            *level = *level * 9 / 10 + between(seed, -150, 150, &parts!["p", s, i]);
            *level += if between(seed, 0, 2_999, &parts!["jump", s, i]) == 0 { 30_000 } else { 0 };
            for (feed, upstream) in FEEDS {
                let provider = format!("feed.{feed}");
                if between(seed, 0, 199, &parts!["gap", s, provider, i]) == 0 {
                    continue;
                }
                let n = shifted(LEVEL, *level + between(seed, -60, 60, &parts!["e", s, upstream, i]));
                let seen = t + between(seed, 2_000, 6_000, &parts!["c", s, provider, i]);
                let o = Observation {
                    id: format!("o.{s}.{feed}.{i}"),
                    network: "net.long".into(),
                    protocol: Some("protocol.synthetic".into()),
                    subject: format!("market.s{s}"),
                    metric: "metric.level".into(),
                    upstream: Some(upstream.into()),
                    block: Some(at.clone()),
                    effective_at: Time::at(t),
                    collected_at: Time::at(seen),
                    first_known_at: Time::at(seen + 900),
                    revision: 0,
                    correction_of: None,
                    correction_reason: None,
                    status: Status::Observed,
                    value: Some(text(n, 8)),
                    unit: "unit.synthetic".into(),
                    decimals: 8,
                    missing_reason: None,
                    completeness: None,
                    schema_revision: "schema.v1".into(),
                    model_revision: None,
                    finality: Finality::Observed,
                    provider,
                };
                let luck = between(seed, 0, 399, &parts!["luck", s, o.provider, i]);
                let known = |o: &Observation, more: &str, wait| Observation {
                    id: format!("{}.{more}", o.id),
                    collected_at: Time::at(seen + wait),
                    first_known_at: Time::at(seen + wait + if more == "again" { 1_000 } else { 500 }),
                    ..o.clone()
                };
                if luck == 1 {
                    let fix = known(&o, "r1", 3 * TICK);
                    self.later.push(Observation {
                        revision: 1,
                        correction_of: Some(o.id.clone()),
                        correction_reason: Some("reason.restated".into()),
                        value: Some(text(n * 1_004 / 1_000, 8)),
                        ..fix
                    });
                }
                let again = (luck == 0).then(|| known(&o, "again", 4_000));
                rows.extend([Some(o), again].into_iter().flatten().map(Draft::Observation));
            }
        }
        for x in ["x", "y"] {
            for (event, block) in [(ChainEvent::Head, at.clone()), (ChainEvent::Finalized, self.block((i * 5 - 64).max(0)))] {
                rows.push(Draft::Chain(Chain {
                    id: format!("c.{x}.{event}.{i}"),
                    network: "net.long".into(),
                    event,
                    source: format!("node.{x}"),
                    upstream: Some(format!("up.node-{x}")),
                    basis: Basis::Reported,
                    effective_at: block.time,
                    block,
                    ancestor: None,
                    orphaned: vec![],
                    collected_at: Time::at(t + 2_000),
                    first_known_at: Time::at(t + 2_500),
                }));
            }
        }
        let mut order: Vec<(i64, Draft)> = rows.into_iter().map(|r| (between(seed, 0, 1 << 30, &parts!["order", r.id()]), r)).collect();
        order.sort_by_key(|x| x.0);
        Some(order.into_iter().map(|x| x.1).collect())
    }
}

/// What to replay.
#[derive(Clone, Copy, Debug)]
pub struct Load {
    /// At least this many records.
    pub events: usize,
    /// Subjects.
    pub subjects: usize,
    /// Crashes, spread evenly.
    pub restarts: usize,
}
impl Default for Load {
    fn default() -> Self {
        Self { events: 100_000, subjects: 20, restarts: 0 }
    }
}
/// What a replay did.
#[derive(Clone, Debug, Serialize)]
#[allow(missing_docs)] // the names say it
pub struct Report {
    pub records: usize,
    pub subjects: usize,
    pub restarts: usize,
    pub snapshot_bytes: usize,
    pub verdicts: u64,
    pub restatements: u64,
    pub refused: BTreeMap<String, u64>,
    pub counts: BTreeMap<String, u64>,
    pub peak_slots: usize,
    pub peak_buffer: usize,
    pub digest: String,
    /// Time of each record in units of the clock, with its checks. Not part of the result.
    #[serde(skip)]
    pub spent: Vec<u64>,
}
fn read(d: &Draft) -> Result<Record> {
    d.read().map_err(|field| Error::usage("bad_anomaly_record").with(field))
}
/// Replays a long tape. After a crash only the snapshot survives, and the source sends the last tick again.
///
/// # Errors
/// Never for the generated tape.
pub fn long_replay(load: Load, mut clock: impl FnMut() -> u64) -> Result<Report> {
    let Load { events, subjects, restarts } = load;
    let mut tape = LongTape::new("bench-1", subjects);
    let first: Vec<Record> = tape.by_ref().take(120).flatten().map(|d| read(&d)).collect::<Result<_>>()?;
    let (from, config) = (START.plus(CALIBRATION * TICK), Config::default());
    let calibration = calibrate(&first, Window { from: START, to: from }, &config)?;
    let counts: RefCell<BTreeMap<String, u64>> = RefCell::default();
    let sink = |e: &Event| {
        let name = match e {
            Event::Verdict(v) => v.verdict.finding.category.name().to_owned(),
            Event::Restatement(r) => format!("restatement:{}", r.outcome),
        };
        *counts.borrow_mut().entry(name).or_default() += 1;
    };
    let mut engine = Engine::new(calibration.clone(), config.clone(), from, sink)?;
    engine.prime(&first)?;
    drop(first);
    let (mut n, mut stops, mut snapshot_bytes, mut peak_slots, mut tenths, mut spent) = (0, 0, 0, 0, 0, vec![]);
    for rows in tape {
        if n >= events {
            break;
        }
        for r in &rows {
            let a = clock();
            engine.push(read(r)?)?;
            spent.push(clock().saturating_sub(a));
        }
        n += rows.len();
        if stops < restarts && n * (restarts + 1) >= (stops + 1) * events {
            let saved = engine.snapshot()?;
            snapshot_bytes = snapshot_bytes.max(saved.len());
            engine = Engine::restore(calibration.clone(), config.clone(), &saved, sink)?;
            for r in &rows {
                engine.push(read(r)?)?;
            }
            stops += 1;
        }
        if tenths < n * 10 / events {
            tenths += 1;
            peak_slots = peak_slots.max(engine.size().slots);
        }
    }
    let end = engine.decided().plus(3 * TICK);
    engine.advance(end)?;
    let (stats, digest) = (engine.stats().clone(), engine.digest().to_owned());
    drop(engine);
    Ok(Report {
        records: n,
        subjects,
        restarts: stops,
        snapshot_bytes,
        verdicts: stats.verdicts,
        restatements: stats.restatements,
        refused: stats.refused,
        counts: counts.into_inner(),
        peak_slots,
        peak_buffer: stats.peak_buffer,
        digest,
        spent,
    })
}
/// What the simple monitor did on the same tape.
#[derive(Clone, Debug, Serialize)]
#[allow(missing_docs)] // the names say it
pub struct Baseline {
    pub records: usize,
    pub verdicts: usize,
    pub counts: BTreeMap<String, u64>,
    pub digest: String,
    /// Time in units of the clock.
    #[serde(skip)]
    pub spent: u64,
}
/// The simple monitor on the same tape. It needs the whole tape in memory.
///
/// # Errors
/// Never for the generated tape.
pub fn long_baseline(load: Load, mut clock: impl FnMut() -> u64) -> Result<Baseline> {
    let per_tick = (load.subjects * FEEDS.len() + 4) * 99;
    let ticks = 120 + (load.events * 100).div_ceil(per_tick) + 1;
    let records: Vec<Draft> = LongTape::new("bench-1", load.subjects).take(ticks).flatten().collect();
    let end = START.plus(i64::try_from(ticks).map_err(|_| Error::usage("bad_event_count"))? * TICK);
    let a = clock();
    let (said, digest) = fixed_threshold(&records, START.plus(CALIBRATION * TICK), end)?;
    let spent = clock().saturating_sub(a);
    let mut counts = BTreeMap::new();
    for v in &said {
        *counts.entry(v.category.name().to_owned()).or_default() += 1;
    }
    Ok(Baseline { records: records.len(), verdicts: said.len(), counts, digest, spent })
}
