//! Streaming replay with bounded memory.
//!
//! Records may arrive in any order within `lateness_ms`. They are applied in
//! order of `first_known_at`, and a decision at tick T is made only after the
//! buffer has passed T. A record that claims to have been known at a time that
//! is already decided is refused: accepting it would rewrite what was known.
use crate::calibrate::Calibration;
use crate::classify::{Category, Evidence, Finding, Moment, Verdict, assess};
use crate::config::Config;
use crate::observation::{Draft, Record, Time};
use crate::state::{Bounds, Outcome, State, Valid};
use crate::{Error, Result};
use dsi_replay::canonical::{digest, sha256};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::cell::Cell;
use std::collections::{BTreeMap, BTreeSet};

/// The last level that sources agreed on.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LastValid {
    /// The reading.
    #[serde(flatten)]
    pub reading: Valid,
    /// The last tick at which it was confirmed.
    pub confirmed_at: Time,
}
/// [`LastValid`] in an event.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct LastSaid {
    /// The reading.
    #[serde(flatten)]
    pub last: LastValid,
    /// Whether it is confirmed at this tick.
    pub current: bool,
}

/// What an earlier verdict said.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Before {
    /// Its digest.
    pub digest: String,
    /// Its category.
    pub category: Category,
    /// Its cause.
    pub cause: Option<String>,
}
/// What it says with the corrected contents.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct After {
    /// Digest of the recomputed verdict.
    pub digest: String,
    /// Its category.
    pub category: Category,
    /// Its cause.
    pub cause: Option<&'static str>,
    /// Providers at fault.
    pub providers: Vec<String>,
    /// Its evidence.
    pub evidence: Vec<Evidence>,
    /// Its further explanations.
    pub findings: Vec<Finding>,
}
/// What a correction did to an earlier verdict. The verdict itself stays as it was.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Restatement {
    /// `network|subject|metric`.
    pub subject: String,
    /// The tick at which the correction was known.
    pub known_by: Time,
    /// The corrections, at most 32.
    pub caused_by: Vec<String>,
    /// How many there were.
    pub causes: usize,
    /// The tick of the verdict. None when it is older than the retained ones.
    pub at: Option<Time>,
    /// The verdict before.
    pub before: Option<Before>,
    /// The verdict now. None when it can no longer be recomputed.
    pub after: Option<After>,
    /// `changed`, `same_outcome_new_evidence` or `not_recomputed`.
    pub outcome: &'static str,
    /// Why it was not recomputed.
    pub reason: Option<&'static str>,
}
/// What the engine says, in decision order.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum Event {
    /// One decision.
    Verdict(Box<Decided>),
    /// A later correction of one.
    Restatement(Box<Restatement>),
}
/// A verdict as it was given.
#[derive(Clone, Debug, PartialEq)]
pub struct Decided {
    /// The verdict.
    pub verdict: Verdict,
    /// Its digest.
    pub digest: String,
    /// The last level that sources agreed on.
    pub last_valid: Option<LastSaid>,
    said: Value,
}
impl Serialize for Decided {
    fn serialize<S: serde::Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
        self.said.serialize(s)
    }
}
impl Decided {
    /// The fields of the verdict, with its digest and the last valid level in place of the current one.
    fn new(verdict: Verdict, last: Option<LastValid>) -> Result<Self> {
        let current = verdict.valid_now.is_some();
        let last_valid = last.map(|last| LastSaid { last, current });
        let mut said = to_value(&verdict)?;
        let digest = digest(&said)?;
        if let Some(o) = said.as_object_mut() {
            o.remove("valid_now");
            o.insert("digest".into(), json!(digest));
            o.insert("last_valid".into(), to_value(&last_valid)?);
        }
        Ok(Self { verdict, digest, last_valid, said })
    }
}
impl Event {
    /// The subject.
    #[must_use]
    pub fn subject(&self) -> &str {
        match self {
            Self::Verdict(v) => &v.verdict.subject,
            Self::Restatement(r) => &r.subject,
        }
    }
    /// When it was said.
    #[must_use]
    pub fn known_by(&self) -> Time {
        match self {
            Self::Verdict(v) => v.verdict.known_by,
            Self::Restatement(r) => r.known_by,
        }
    }
    /// The decision, when it is one.
    #[must_use]
    pub fn verdict(&self) -> Option<&Decided> {
        if let Self::Verdict(v) = self { Some(v) } else { None }
    }
    /// The restatement, when it is one.
    #[must_use]
    pub fn restatement(&self) -> Option<&Restatement> {
        if let Self::Restatement(r) = self { Some(r) } else { None }
    }
}
fn to_value<T: Serialize>(x: &T) -> Result<Value> {
    serde_json::to_value(x).map_err(|_| Error::drift("not_serializable"))
}

/// Counters.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Stats {
    /// Records offered.
    pub received: u64,
    /// Records that reached the state.
    pub applied: u64,
    /// Records that said nothing new. One that reached the state also counts as applied.
    pub repeats: u64,
    /// Refused records by reason.
    pub refused: BTreeMap<String, u64>,
    /// Corrections of earlier readings.
    pub corrections: u64,
    /// Decisions.
    pub verdicts: u64,
    /// Restatements.
    pub restatements: u64,
    /// The most records that waited.
    pub peak_buffer: usize,
}
/// What is held.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Size {
    /// Waiting records.
    pub buffer: usize,
    /// Subjects.
    pub subjects: usize,
    /// Stored effective times.
    pub slots: usize,
}
/// What happened to one record.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Pushed {
    /// It waits for its tick.
    Accepted,
    /// It already waits.
    Repeat,
    /// It was refused and counted.
    Refused(String),
}

/// A decision that can still be recomputed.
#[derive(Clone, Debug, Serialize, Deserialize)]
struct Recent {
    at: i64,
    digest: String,
    category: Category,
    cause: Option<String>,
    /// Everything a reader would act on: each explanation with its cause and providers.
    said: String,
    cites: Vec<String>,
    /// History that it needs is no longer stored.
    lost: bool,
}
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
struct Memory {
    last_valid: Option<LastValid>,
    recent: Vec<Recent>,
    /// Older verdicts are no longer retained.
    dropped: bool,
}
/// A time far ahead that waits for a second independent source.
#[derive(Clone, Debug, Serialize, Deserialize)]
struct Ahead {
    names: Vec<String>,
    known: i64,
}
/// Order in which records become known. Two records with one ID: the first in this order wins, whichever arrived first here.
type Place = (i64, String, String);

#[derive(Serialize, Deserialize)]
struct Snapshot {
    schema: String,
    calibration: String,
    state: State,
    memory: BTreeMap<String, Memory>,
    decided: i64,
    seen: i64,
    ahead: Option<Ahead>,
    buffer: Vec<Value>,
    stats: Stats,
    chain: String,
}
#[derive(Serialize, Deserialize)]
struct Sealed {
    digest: String,
    text: String,
}
const SNAPSHOT: &str = "dsi.anomaly-snapshot/3";

/// The replay. `S` receives every event in decision order.
pub struct Engine<S> {
    calibration: Calibration,
    config: Config,
    state: State,
    memory: BTreeMap<String, Memory>,
    decided: i64,
    seen: i64,
    ahead: Option<Ahead>,
    buffer: BTreeMap<Place, Record>,
    stats: Stats,
    chain: String,
    sink: S,
}

fn check(calibration: &Calibration, config: &Config) -> Result<()> {
    calibration.verify()?;
    config.clone().checked()?;
    if calibration.config_digest == config.digest()? { Ok(()) } else { Err(Error::drift("calibration_used_other_settings")) }
}

impl<S: FnMut(&Event)> Engine<S> {
    /// A replay that decides its first tick after `start`.
    ///
    /// # Errors
    /// When the calibration was altered, used other settings or reaches past the start, or when the start is not on a tick.
    pub fn new(calibration: Calibration, config: Config, start: Time, sink: S) -> Result<Self> {
        check(&calibration, &config)?;
        if start.ms % config.tick_ms != 0 {
            return Err(Error::usage("bad_start"));
        }
        if start.ms < calibration.to.ms {
            return Err(Error::refused("replay_overlaps_calibration"));
        }
        Ok(Self {
            calibration,
            config,
            state: State::default(),
            memory: BTreeMap::new(),
            decided: start.ms,
            seen: start.ms,
            ahead: None,
            buffer: BTreeMap::new(),
            stats: Stats::default(),
            chain: digest(&Value::Null)?,
            sink,
        })
    }
    /// Continues from a snapshot.
    ///
    /// # Errors
    /// When the snapshot is damaged, of another version or of another calibration.
    pub fn restore(calibration: Calibration, config: Config, snapshot: &str, sink: S) -> Result<Self> {
        check(&calibration, &config)?;
        let damaged = || Error::drift("snapshot_damaged");
        let sealed: Sealed = serde_json::from_str(snapshot).map_err(|_| damaged())?;
        if sha256(sealed.text.as_bytes()) != sealed.digest {
            return Err(damaged());
        }
        let raw: Value = serde_json::from_str(&sealed.text).map_err(|_| damaged())?;
        if raw["schema"] != SNAPSHOT {
            return Err(Error::drift("snapshot_version"));
        }
        if raw["calibration"] != calibration.digest.as_str() {
            return Err(Error::drift("snapshot_of_other_calibration"));
        }
        let s: Snapshot = serde_json::from_value(raw).map_err(|_| damaged())?;
        let buffer = s.buffer.iter().map(|v| Record::read(v).map(|r| (place(&r), r))).collect::<std::result::Result<_, _>>().map_err(|_| damaged())?;
        let Snapshot { state, memory, decided, seen, ahead, stats, chain, .. } = s;
        Ok(Self { calibration, config, state, memory, decided, seen, ahead, buffer, stats, chain, sink })
    }
    /// Everything that is needed to continue after a crash, sealed with its digest.
    ///
    /// # Errors
    /// Never for a state that this engine made.
    pub fn snapshot(&self) -> Result<String> {
        let s = Snapshot {
            schema: SNAPSHOT.into(),
            calibration: self.calibration.digest.clone(),
            state: self.state.clone(),
            memory: self.memory.clone(),
            decided: self.decided,
            seen: self.seen,
            ahead: self.ahead.clone(),
            buffer: self.buffer.values().map(|r| r.to_value()).collect(),
            stats: self.stats.clone(),
            chain: self.chain.clone(),
        };
        let text = serde_json::to_string(&s).map_err(|_| Error::drift("not_serializable"))?;
        serde_json::to_string(&Sealed { digest: sha256(text.as_bytes()), text }).map_err(|_| Error::drift("not_serializable"))
    }

    /// Counters so far.
    pub const fn stats(&self) -> &Stats {
        &self.stats
    }
    /// Digest over every event so far. Equal digests mean equal output.
    pub fn digest(&self) -> &str {
        &self.chain
    }
    /// The last tick that is decided.
    pub const fn decided(&self) -> Time {
        Time::at(self.decided)
    }
    /// What is held now.
    pub fn size(&self) -> Size {
        let slots = self.state.subjects.values().flat_map(|s| s.providers.values()).map(|p| p.slots.len()).sum();
        Size { buffer: self.buffer.len(), subjects: self.state.subjects.len(), slots }
    }

    fn refuse(&mut self, reason: impl Into<String>) -> Pushed {
        let reason = reason.into();
        *self.stats.refused.entry(reason.clone()).or_default() += 1;
        Pushed::Refused(reason)
    }
    fn emit(&mut self, e: Event) -> Result<()> {
        self.chain = digest(&json!([self.chain, digest(&to_value(&e)?)?]))?;
        (self.sink)(&e);
        Ok(())
    }
    /// A chain source without calibration proves nothing, so it cannot use up memory or work either.
    fn stranger(&self, r: &Record) -> bool {
        r.chain().is_some_and(|c| c.source != self.config.replay_source && !self.calibration.upstreams.contains_key(&source_key(r)))
    }
    fn bounds(&self) -> Bounds {
        let max_subjects = usize::try_from(self.config.max_subjects).unwrap_or(0);
        Bounds { skew_ms: self.config.skew_ms, max_subjects, tick_ms: self.config.tick_ms }
    }

    /// Loads records known before the first decision, for example the calibration window. No verdicts.
    ///
    /// # Errors
    /// After the first record or decision.
    pub fn prime(&mut self, records: &[Record]) -> Result<usize> {
        if self.stats.received > 0 || self.stats.verdicts > 0 {
            return Err(Error::refused("already_started"));
        }
        let mut known: Vec<&Record> = records.iter().filter(|r| !self.stranger(r) && r.known() <= self.decided).collect();
        known.sort_by(|a, b| (a.known(), a.id(), a.digest()).cmp(&(b.known(), b.id(), b.digest())));
        let bounds = self.bounds();
        for r in &known {
            self.state.apply(r, bounds);
        }
        Ok(known.len())
    }
    /// Offers a record that nobody has checked.
    ///
    /// # Errors
    /// When an event cannot be digested. A bad record is refused and counted, and is not an error.
    pub fn push_value(&mut self, v: &Value) -> Result<Pushed> {
        match Record::read(v) {
            Ok(r) => self.push(r),
            Err(problem) => {
                self.stats.received += 1;
                Ok(self.refuse(format!("malformed:{problem}")))
            }
        }
    }
    /// Offers a record. It may decide ticks that are over.
    ///
    /// # Errors
    /// When an event cannot be digested. A refused record is not an error.
    pub fn push(&mut self, r: Record) -> Result<Pushed> {
        self.stats.received += 1;
        let known = r.known();
        let reason = if self.stranger(&r) {
            Some("source_not_calibrated")
        } else if known <= self.decided {
            Some("time_already_decided")
        } else if known > self.seen + self.config.max_gap_ticks * self.config.tick_ms {
            Some("time_too_far_ahead")
        } else {
            None
        };
        if let Some(reason) = reason {
            return Ok(self.refuse(reason));
        }
        let place = place(&r);
        if self.buffer.contains_key(&place) {
            self.stats.repeats += 1;
            return Ok(Pushed::Repeat);
        }
        if i64::try_from(self.buffer.len()).is_ok_and(|n| n >= self.config.max_buffer) {
            return Ok(self.refuse("buffer_full"));
        }
        let clock = self.clock(&r, known);
        self.buffer.insert(place, r);
        self.stats.peak_buffer = self.stats.peak_buffer.max(self.buffer.len());
        if clock {
            self.advance(Time::at(self.seen - self.config.lateness_ms))?;
        }
        Ok(Pushed::Accepted)
    }
    /// Moves the clock when it may. It follows calibrated sources. One record far
    /// ahead does not move it, because everything after it would be refused as too
    /// late. It waits until a second independent source is as far, or until the
    /// host calls [`Engine::advance`].
    fn clock(&mut self, r: &Record, known: i64) -> bool {
        let Some(group) = self.calibration.upstreams.get(&source_key(r)) else { return false };
        if known <= self.seen {
            return false;
        }
        if known <= self.seen + self.config.jump_ticks * self.config.tick_ms {
            self.seen = known;
            return true;
        }
        let Some(group) = group else { return false };
        let names = || std::iter::once(group.as_str()).chain(r.upstream()).map(str::to_owned).collect::<Vec<_>>();
        match &mut self.ahead {
            Some(a) if a.names.iter().any(|x| x == group || Some(x.as_str()) == r.upstream()) => {
                a.known = a.known.min(known);
                false
            }
            Some(a) if a.known > self.seen => {
                self.seen = a.known.min(known);
                self.ahead = None;
                true
            }
            _ => {
                self.ahead = Some(Ahead { names: names(), known });
                false
            }
        }
    }
    /// Decides every tick up to `until`.
    ///
    /// # Errors
    /// When an event cannot be digested.
    pub fn advance(&mut self, until: Time) -> Result<()> {
        while self.decided + self.config.tick_ms <= until.ms {
            self.tick(self.decided + self.config.tick_ms)?;
        }
        Ok(())
    }

    fn tick(&mut self, t: i64) -> Result<()> {
        let mut changes: Vec<(Record, Outcome)> = vec![];
        let mut ids = BTreeSet::new();
        let later = self.buffer.split_off(&(t + 1, String::new(), String::new()));
        for r in std::mem::replace(&mut self.buffer, later).into_values() {
            if !ids.insert((r.network().to_owned(), r.id().to_owned())) {
                self.refuse("id_reused");
                continue;
            }
            let out = self.state.apply(&r, self.bounds());
            if let Outcome::Refused(reason) = out {
                self.refuse(reason);
                continue;
            }
            self.stats.applied += 1;
            self.stats.repeats += u64::from(out == Outcome::Repeat);
            self.stats.corrections += u64::from(out.corrects());
            if out.corrects() || out == Outcome::Reorg {
                changes.push((r, out));
            }
        }
        self.decided = t;
        self.seen = self.seen.max(t);
        let keys: Vec<String> = self.state.subjects.keys().cloned().collect();
        for key in keys {
            let mut memory = self.memory.remove(&key).unwrap_or_default();
            for r in self.restate(&key, &mut memory, t, &changes)? {
                self.stats.restatements += 1;
                self.emit(Event::Restatement(Box::new(r)))?;
            }
            let Some(v) = self.assess(&key, t, t, &Cell::new(false)) else { continue };
            if let Some(reading) = &v.valid_now {
                memory.last_valid = Some(LastValid { reading: reading.clone(), confirmed_at: Time::at(t) });
            }
            let e = Decided::new(v, memory.last_valid.clone())?;
            memory.recent.push(Recent::of(&e.verdict, &e.digest));
            if i64::try_from(memory.recent.len()).is_ok_and(|n| n > self.config.retain_verdicts) {
                memory.recent.remove(0);
                memory.dropped = true;
            }
            self.memory.insert(key, memory);
            self.stats.verdicts += 1;
            self.emit(Event::Verdict(Box::new(e)))?;
        }
        Ok(())
    }
    fn assess(&self, key: &str, at: i64, known_by: i64, evicted: &Cell<bool>) -> Option<Verdict> {
        let s = self.state.subjects.get(key)?;
        let net = self.state.networks.get(&s.network)?;
        Some(assess(s, net, Moment { at, known_by, calibration: &self.calibration, config: &self.config, evicted }))
    }

    /// New contents for old readings: recomputes the retained verdicts, and says which can no longer be recomputed.
    fn restate(&self, key: &str, memory: &mut Memory, t: i64, changes: &[(Record, Outcome)]) -> Result<Vec<Restatement>> {
        let Some(s) = self.state.subjects.get(key) else { return Ok(vec![]) };
        // A reorganization concerns only the subjects that used a removed block.
        let used = |hashes: &[String]| {
            let revs = s.providers.values().flat_map(|p| &p.slots).flat_map(|s| &s.revs);
            revs.filter_map(|c| c.record.block.as_ref()).any(|b| hashes.contains(&b.hash))
        };
        let mine = |r: &Record| match &**r {
            Draft::Observation(o) => o.subject_key() == key,
            Draft::Chain(c) => c.network == s.network && used(&c.orphaned),
        };
        let mine: Vec<&Record> = changes.iter().map(|(r, _)| r).filter(|r| mine(r)).collect();
        let Some(from) = mine.iter().map(|r| r.times()[0].ms).min() else { return Ok(vec![]) };
        let mut caused_by: Vec<String> = mine.iter().map(|r| r.id().to_owned()).collect();
        caused_by.sort();
        let causes = caused_by.len();
        caused_by.truncate(32);
        let base = Restatement {
            subject: key.to_owned(),
            known_by: Time::at(t),
            caused_by,
            causes,
            at: None,
            before: None,
            after: None,
            outcome: "not_recomputed",
            reason: Some("older_than_retained_verdicts"),
        };
        let mut out = vec![];
        if memory.dropped && memory.recent.first().is_some_and(|r| from < r.at) {
            out.push(base.clone());
        }
        for old in memory.recent.iter_mut().filter(|r| r.at >= from && !r.lost) {
            let evicted = Cell::new(false);
            let Some(v) = self.assess(key, old.at, t, &evicted) else { continue };
            let before = Before { digest: old.digest.clone(), category: old.category, cause: old.cause.clone() };
            let base = Restatement { at: Some(Time::at(old.at)), before: Some(before), ..base.clone() };
            // Part of what the first verdict rested on is no longer stored. A new answer would rest on less.
            if evicted.get() {
                old.lost = true;
                out.push(Restatement { reason: Some("history_no_longer_stored"), ..base });
                continue;
            }
            let digest = v.digest()?;
            let new = Recent::of(&v, &digest);
            let same = new.said == old.said;
            if same && new.cites == old.cites {
                continue;
            }
            *old = new;
            let Verdict { finding: Finding { category, cause, providers, evidence, .. }, findings, .. } = v;
            let after = Some(After { digest, category, cause, providers, evidence, findings });
            out.push(Restatement { after, outcome: if same { "same_outcome_new_evidence" } else { "changed" }, reason: None, ..base });
        }
        Ok(out)
    }
}

impl Recent {
    fn of(v: &Verdict, digest: &str) -> Self {
        let said = |f: &Finding| format!("{}/{}/{}", f.category, f.cause.unwrap_or("null"), f.providers.join("+"));
        Self {
            at: v.at.ms,
            digest: digest.to_owned(),
            category: v.finding.category,
            cause: v.finding.cause.map(str::to_owned),
            said: v.all().map(said).collect::<Vec<_>>().join(";"),
            cites: v.all().flat_map(|f| &f.evidence).map(|e| e.id.clone()).collect(),
            lost: false,
        }
    }
}
fn place(r: &Record) -> Place {
    (r.known(), r.id().to_owned(), r.digest().to_owned())
}
/// Name of the source of a record in the calibration.
fn source_key(r: &Record) -> String {
    match &**r {
        Draft::Observation(o) => format!("{}|provider:{}", o.network, o.provider),
        Draft::Chain(c) => format!("{}|source:{}", c.network, c.source),
    }
}
