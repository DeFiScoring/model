//! Bounded state of what is known, and the read at a past time.
//!
//! A slot is one effective time of one provider. It keeps every revision with
//! the time that revision became known, so [`Slot::at`] answers as of any moment.
use crate::observation::{Basis, Block, Chain, ChainEvent, Finality, Observation, Record, Status, Time, fixed};
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;

/// How much is kept.
#[derive(Clone, Copy, Debug)]
pub struct Limits {
    /// Effective times of one provider.
    pub slots: usize,
    /// Effective times that one read looks at.
    pub scan: usize,
    /// Revisions of one effective time.
    pub revisions: usize,
    /// Repeats, conflicts, impossible times and corrections outside the history, each.
    pub side: usize,
    /// Chain sources of one network.
    pub sources: usize,
    /// Providers of one subject.
    pub providers: usize,
    /// Networks.
    pub networks: usize,
    /// Blocks of one chain source.
    pub heads: usize,
    /// Reorganizations of one source and basis.
    pub reorgs: usize,
}
/// The limits of this version.
pub const LIMITS: Limits = Limits { slots: 128, scan: 64, revisions: 16, side: 128, sources: 16, providers: 32, networks: 32, heads: 512, reorgs: 32 };

/// Keeps the newest `n`, and remembers how far back something was dropped. A
/// recomputed verdict that needs it says so.
fn drop_old<T>(list: &mut Vec<T>, n: usize, lost: &mut Option<i64>, by: impl Fn(&T) -> i64) {
    if list.len() > n {
        for x in list.drain(..list.len() - n) {
            *lost = Some(lost.map_or(by(&x), |l| l.max(by(&x))));
        }
    }
}

/// One record that a verdict can cite.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Ref {
    /// Its name.
    pub id: String,
    /// Its digest.
    pub digest: String,
}
impl Ref {
    fn of(r: &Record) -> Self {
        Self { id: r.id().to_owned(), digest: r.digest().to_owned() }
    }
}

/// One revision of a reading.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(into = "Stored", try_from = "Stored")]
pub struct Content {
    /// Citation.
    pub cite: Ref,
    /// The record.
    pub record: Observation,
    /// The exact level, when there is one.
    pub level: Option<BigInt>,
    /// Share of the answer that arrived.
    pub complete_ppm: Option<i64>,
    /// What was said about finality, with the moment it was known.
    pub finality: Vec<(i64, Finality)>,
}
impl Content {
    fn new(record: Observation, cite: Ref) -> Self {
        let level = record.value.as_deref().and_then(fixed);
        Self { cite, level, complete_ppm: record.complete_ppm(), finality: vec![(record.first_known_at.ms, record.finality)], record }
    }
    /// When it became known.
    #[must_use]
    pub const fn known(&self) -> i64 {
        self.record.first_known_at.ms
    }
    /// How final its block was, as known at `t`.
    #[must_use]
    pub fn finality_at(&self, t: i64) -> Finality {
        self.finality.iter().rev().find(|(known, _)| *known <= t).map_or(Finality::Unknown, |(_, f)| *f)
    }
}
/// A revision in a snapshot. The record is checked again when it is read.
#[derive(Clone, Serialize, Deserialize)]
struct Stored {
    record: Value,
    finality: Vec<(i64, Finality)>,
}
impl From<Content> for Stored {
    fn from(c: Content) -> Self {
        Self { record: crate::observation::Draft::Observation(c.record).to_value(), finality: c.finality }
    }
}
impl TryFrom<Stored> for Content {
    type Error = String;
    fn try_from(s: Stored) -> Result<Self, String> {
        let r = Record::read(&s.record)?;
        let o = r.reading().ok_or("type")?.clone();
        Ok(Self { finality: s.finality, ..Self::new(o, Ref::of(&r)) })
    }
}

/// One effective time of one provider.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Slot {
    /// The effective time.
    pub eff: i64,
    /// The revisions in the order in which they became known.
    pub revs: Vec<Content>,
}
impl Slot {
    /// The newest revision that was known at `k`.
    #[must_use]
    pub fn at(&self, k: i64) -> Option<&Content> {
        self.revs.iter().filter(|c| c.known() <= k).fold(None, |best: Option<&Content>, c| match best {
            Some(b) if b.record.revision >= c.record.revision => best,
            _ => Some(c),
        })
    }
}
/// How many slots have an effective time up to `t`. The last of them is the newest reading.
#[must_use]
pub fn slots_until(slots: &[Slot], t: i64) -> usize {
    slots.partition_point(|s| s.eff <= t)
}

/// A repeat, or a record that could not become a value.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Aside {
    /// Citation.
    pub cite: Ref,
    /// When it became known.
    pub known: i64,
    /// For a repeat: when the first one became known, and the height it was read at.
    pub first: i64,
    /// Height of its block.
    pub height: Option<i64>,
}
/// Two answers for one revision.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Conflict {
    /// When the second one became known.
    pub known: i64,
    /// The one that stays in use.
    pub first: Ref,
    /// The other one.
    pub second: Ref,
}
/// How far back something was dropped, for each list.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Lost {
    /// Effective time of the newest dropped slot.
    pub slots: Option<i64>,
    /// The newest moment of anything dropped from the other lists.
    pub sides: Option<i64>,
}
/// What one provider said about one subject.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Provider {
    /// Readings by effective time.
    pub slots: Vec<Slot>,
    /// Readings with an impossible time.
    pub suspects: Vec<Aside>,
    /// The same fact again.
    pub repeats: Vec<Aside>,
    /// Two answers for one revision.
    pub conflicts: Vec<Conflict>,
    /// Corrections of readings that are no longer stored.
    pub outside: Vec<Aside>,
    /// What was dropped.
    pub lost: Lost,
}

/// One block of a chain source, and when it was reported.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Mark {
    /// Citation.
    pub cite: Ref,
    /// When it became known.
    pub known: i64,
    /// Height.
    pub number: i64,
    /// Hash.
    pub hash: String,
    /// When it was reported again, the last time in each tick.
    pub seen: Vec<i64>,
    /// The greatest height so far. A chain advances only when that grows.
    pub top: i64,
    /// When `top` was reached.
    pub rise: i64,
}
/// Which upstream a source named since when.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Claim {
    /// Since when.
    pub known: i64,
    /// The upstream.
    pub upstream: Option<String>,
}
/// What one chain source reported.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Source {
    /// Heads.
    pub head: Vec<Mark>,
    /// Final blocks.
    pub finalized: Vec<Mark>,
    /// Upstreams it named.
    pub claims: Vec<Claim>,
    /// When the newest dropped head, final block and claim became known.
    pub lost: [Option<i64>; 3],
}
/// One reported reorganization.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Reorg {
    /// Citation.
    pub cite: Ref,
    /// When it became known.
    pub known: i64,
    /// When it happened.
    pub eff: i64,
    /// Who says so.
    pub source: String,
    /// Who is behind that source, as it says.
    pub upstream: Option<String>,
    /// How it is known.
    pub basis: Basis,
    /// The removed blocks.
    pub orphaned: Vec<String>,
}
/// What is known about one network.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Network {
    /// Chain sources.
    pub sources: BTreeMap<String, Source>,
    /// Reorganizations in the order in which they became known.
    pub reorgs: Vec<Reorg>,
    /// When each provider delivered anything on this network, once in each tick.
    pub deliveries: BTreeMap<String, Vec<i64>>,
}

/// A reading that sources agreed on.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[allow(missing_docs)] // as in the record
pub struct Valid {
    pub value: Option<String>,
    pub unit: String,
    pub effective_at: Time,
    pub provider: String,
    pub id: String,
    pub digest: String,
}
/// One subject.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Subject {
    /// `network|subject|metric`.
    pub key: String,
    /// Its network.
    pub network: String,
    /// What each provider said.
    pub providers: BTreeMap<String, Provider>,
}
/// Everything that is known.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct State {
    /// By `network|subject|metric`.
    pub subjects: BTreeMap<String, Subject>,
    /// By name.
    pub networks: BTreeMap<String, Network>,
}

/// What a record did.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    /// It is a new reading or block.
    Applied,
    /// It changes a reading that was already there, or is a revision of one that was not.
    Correction,
    /// It corrects a reading that is no longer stored.
    OutsideHistory,
    /// It has an impossible time.
    SuspectTime,
    /// It is a second answer for one revision.
    Conflict,
    /// It only says how final a reading is.
    Finality,
    /// It says what was said before.
    Repeat,
    /// The same block again.
    Poll,
    /// It reports a reorganization.
    Reorg,
    /// A limit was reached.
    Refused(&'static str),
}
impl Outcome {
    /// Whether earlier verdicts may change.
    #[must_use]
    pub const fn corrects(self) -> bool {
        matches!(self, Self::Correction | Self::OutsideHistory)
    }
}

/// The limits that a configuration sets.
#[derive(Clone, Copy, Debug)]
pub struct Bounds {
    /// A reading dated later than its own collection by more than this is a clock error. It is kept as evidence and never as a value.
    pub skew_ms: i64,
    /// Subjects that may be held.
    pub max_subjects: usize,
    /// Length of a tick.
    pub tick_ms: i64,
}

/// Last delivery in each tick. Decisions fall on tick boundaries, so one time for each tick answers every question asked.
fn deliver(list: &mut Vec<i64>, known: i64, tick_ms: i64) {
    let tick = |t: i64| t.div_euclid(tick_ms) + i64::from(t.rem_euclid(tick_ms) != 0);
    match list.last_mut() {
        Some(last) if tick(*last) == tick(known) => *last = known,
        _ => {
            list.push(known);
            if list.len() > LIMITS.slots {
                list.remove(0);
            }
        }
    }
}

impl State {
    /// Adds one record. Records must come in order of `first_known_at`.
    pub fn apply(&mut self, r: &Record, b: Bounds) -> Outcome {
        if !self.networks.contains_key(r.network()) && self.networks.len() >= LIMITS.networks {
            return Outcome::Refused("too_many_networks");
        }
        if let Some(c) = r.chain() {
            return self.networks.entry(c.network.clone()).or_default().apply(c, Ref::of(r), b.tick_ms);
        }
        r.reading().map_or(Outcome::Refused("malformed"), |o| self.reading(o, Ref::of(r), b))
    }

    fn reading(&mut self, o: &Observation, cite: Ref, b: Bounds) -> Outcome {
        let key = o.subject_key();
        if !self.subjects.contains_key(&key) && self.subjects.len() >= b.max_subjects {
            return Outcome::Refused("too_many_subjects");
        }
        let subject = self.subjects.entry(key).or_insert_with_key(|key| Subject { key: key.clone(), network: o.network.clone(), providers: BTreeMap::new() });
        if !subject.providers.contains_key(&o.provider) && subject.providers.len() >= LIMITS.providers {
            return Outcome::Refused("too_many_providers");
        }
        let provider = subject.providers.entry(o.provider.clone()).or_default();
        let network = self.networks.entry(o.network.clone()).or_default();
        if !matches!(o.status, Status::Missing | Status::Unavailable) {
            deliver(network.deliveries.entry(o.provider.clone()).or_default(), o.first_known_at.ms, b.tick_ms);
        }
        provider.apply(o, cite, b.skew_ms)
    }
}

impl Provider {
    fn apply(&mut self, o: &Observation, cite: Ref, skew_ms: i64) -> Outcome {
        let (eff, known) = (o.effective_at.ms, o.first_known_at.ms);
        let height = o.block.as_ref().map(|b| b.number);
        let aside = |cite, first| Aside { cite, known, first, height };
        if eff > o.collected_at.ms + skew_ms {
            self.suspects.push(aside(cite, known));
            drop_old(&mut self.suspects, LIMITS.side, &mut self.lost.sides, |x| x.known);
            return Outcome::SuspectTime;
        }
        let until = slots_until(&self.slots, eff);
        let Some(slot) = until.checked_sub(1).and_then(|i| self.slots.get_mut(i)).filter(|s| s.eff == eff) else {
            if until == 0 && self.slots.len() >= LIMITS.slots {
                self.outside.push(aside(cite, known));
                drop_old(&mut self.outside, LIMITS.side, &mut self.lost.sides, |x| x.known);
                return Outcome::OutsideHistory;
            }
            self.slots.insert(until, Slot { eff, revs: vec![Content::new(o.clone(), cite)] });
            drop_old(&mut self.slots, LIMITS.slots, &mut self.lost.slots, |x| x.eff);
            return if o.revision > 0 { Outcome::Correction } else { Outcome::Applied };
        };
        if let Some(same) = slot.revs.iter_mut().find(|x| x.record.revision == o.revision) {
            if !same.record.same_fact(o) {
                self.conflicts.push(Conflict { known, first: same.cite.clone(), second: cite });
                drop_old(&mut self.conflicts, LIMITS.side, &mut self.lost.sides, |x| x.known);
                return Outcome::Conflict;
            }
            if same.finality_at(i64::MAX) != o.finality {
                same.finality.push((known, o.finality));
                if same.finality.len() > 4 {
                    same.finality.remove(0);
                }
                return Outcome::Finality;
            }
            let first = same.known();
            self.repeats.push(aside(cite, first));
            drop_old(&mut self.repeats, LIMITS.side, &mut self.lost.sides, |x| x.known);
            return Outcome::Repeat;
        }
        if slot.revs.len() >= LIMITS.revisions {
            return Outcome::Refused("too_many_revisions");
        }
        slot.revs.push(Content::new(o.clone(), cite));
        Outcome::Correction
    }
}

impl Network {
    fn apply(&mut self, r: &Chain, cite: Ref, tick_ms: i64) -> Outcome {
        let known = r.first_known_at.ms;
        if r.event == ChainEvent::Reorg {
            if self.reorgs.iter().any(|x| x.cite.digest == cite.digest) {
                return Outcome::Repeat;
            }
            self.reorgs.push(Reorg {
                cite,
                known,
                eff: r.effective_at.ms,
                source: r.source.clone(),
                upstream: r.upstream.clone(),
                basis: r.basis,
                orphaned: r.orphaned.clone(),
            });
            // Limited for each source and basis, so one noisy source cannot push out what another one proved.
            let mine = |x: &Reorg| x.source == r.source && x.basis == r.basis;
            if self.reorgs.iter().filter(|x| mine(x)).count() > LIMITS.reorgs
                && let Some(oldest) = self.reorgs.iter().position(mine)
            {
                self.reorgs.remove(oldest);
            }
            return Outcome::Reorg;
        }
        if !self.sources.contains_key(&r.source) && self.sources.len() >= LIMITS.sources {
            return Outcome::Refused("too_many_sources");
        }
        let s = self.sources.entry(r.source.clone()).or_default();
        if s.claims.last().is_none_or(|c| c.upstream != r.upstream) {
            s.claims.push(Claim { known, upstream: r.upstream.clone() });
            drop_old(&mut s.claims, LIMITS.heads, &mut s.lost[2], |x| x.known);
        }
        let (list, lost) = if r.event == ChainEvent::Head { (&mut s.head, &mut s.lost[0]) } else { (&mut s.finalized, &mut s.lost[1]) };
        let Block { number, hash, .. } = r.block.clone();
        // Polls that repeat the same block only move `seen`: that is how a stalled head differs from a silent source.
        let (top, rise) = match list.last_mut() {
            Some(last) if last.hash == hash => {
                deliver(&mut last.seen, known, tick_ms);
                return Outcome::Poll;
            }
            Some(last) if number <= last.top => (last.top, last.rise),
            _ => (number, known),
        };
        list.push(Mark { cite, known, number, hash, seen: vec![known], top, rise });
        drop_old(list, LIMITS.heads, lost, |x| x.known);
        Outcome::Applied
    }
}
