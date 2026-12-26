//! Expected ledger: an independent model of what correct ingestion must leave
//! behind. It has two time axes and only ever adds.
//!
//! - `observed_at`: when the source says the value held
//! - `known_at`: when this ledger learned it, which never goes backwards
//! - `source_revision`: the source's own order of restatements, which can
//!   arrive out of order
//!
//! Corrections, retractions and late rows are new facts with their own
//! `known_at`, so an as-of read can never see them early.
use crate::canonical::{canonical, compare, digest, sha256};
use crate::evidence::{Independence, independence, instant, to_text};
use crate::rational::Rat;
use crate::{Error, Result};
use serde_json::{Map, Value, json};
use std::collections::{HashMap, HashSet};

/// What a reading says about a value.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Status {
    /// A value other than zero was read.
    Observed,
    /// Zero was read, and the source affirms it.
    ObservedZero,
    /// The read failed.
    Unavailable,
    /// The source has no such value.
    Missing,
    /// Sources disagree.
    Disputed,
    /// The value exists and may not be shown.
    Withheld,
    /// The value is older than allowed. Only an answer has this status, never a stored item.
    Stale,
}

impl Status {
    /// Every status that an item can have.
    pub const STORED: [Self; 6] = [Self::Observed, Self::ObservedZero, Self::Unavailable, Self::Missing, Self::Disputed, Self::Withheld];
    /// Its name in records.
    #[must_use]
    pub const fn name(self) -> &'static str {
        match self {
            Self::Observed => "observed",
            Self::ObservedZero => "observed_zero",
            Self::Unavailable => "unavailable",
            Self::Missing => "missing",
            Self::Disputed => "disputed",
            Self::Withheld => "withheld",
            Self::Stale => "stale",
        }
    }
    /// The stored status with this name.
    #[must_use]
    pub fn stored(name: &str) -> Option<Self> {
        Self::STORED.into_iter().find(|s| s.name() == name)
    }
    /// Whether a value comes with it.
    #[must_use]
    pub const fn valued(self) -> bool {
        matches!(self, Self::Observed | Self::ObservedZero)
    }
}

/// One validated statement of a source.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Fact {
    /// Who says it.
    pub source_id: String,
    /// The part of a crawl it belongs to.
    pub partition: String,
    /// What it is about.
    pub subject_id: String,
    /// The event it comes from.
    pub event_id: String,
    /// When the value held, in the one spelling of that moment.
    pub observed_at: String,
    /// The block it rests on, if any.
    pub chain_ref: Option<Value>,
    /// The source's own revision number, from 1.
    pub source_revision: i64,
    /// What it says about the value.
    pub status: Status,
    /// The exact value.
    pub value: Option<String>,
    /// Why there is no value.
    pub reason: Option<String>,
    /// Digest of the raw bytes.
    pub raw_digest: String,
    /// The declared upstream of the source.
    pub upstream_group: Option<String>,
    /// Licence of the data.
    pub licence: Option<String>,
    /// Owner of the data.
    pub owner: Option<String>,
}

fn text<'a>(item: &'a Value, key: &str) -> Option<&'a str> {
    item.get(key).and_then(Value::as_str).filter(|s| !s.is_empty())
}
fn optional(item: &Value, key: &str) -> std::result::Result<Option<String>, ()> {
    match item.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.clone())),
        Some(_) => Err(()),
    }
}

impl Fact {
    /// Reads an item, or says why it cannot be stored. A bare zero has to be
    /// affirmed by the status `observed_zero`.
    ///
    /// # Errors
    /// The reason, as a stable code.
    pub fn from_item(i: &Value) -> std::result::Result<Self, &'static str> {
        if !i.is_object() {
            return Err("malformed");
        }
        let need = |k: &str, why| text(i, k).map(String::from).ok_or(why);
        let (source_id, partition) = (need("source_id", "missing_source_id")?, need("partition", "missing_partition")?);
        let (subject_id, event_id) = (need("subject_id", "missing_subject_id")?, need("event_id", "missing_event_id")?);
        let observed_at = to_text(instant(&need("observed_at", "missing_observed_at")?).map_err(|_| "bad_observed_at")?);
        let whole = i.get("source_revision").and_then(|v| v.as_i64().or_else(|| whole_double(v)));
        let source_revision = whole.filter(|r| (1..=crate::canonical::MAX_SAFE).contains(r)).ok_or("bad_source_revision")?;
        let status = i.get("status").and_then(Value::as_str).and_then(Status::stored).ok_or("bad_status")?;
        let raw_digest = need("raw_digest", "missing_raw_digest")?;
        if raw_digest.len() != 64 || !raw_digest.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return Err("missing_raw_digest");
        }
        let reason = optional(i, "reason").map_err(|()| "bad_reason")?;
        let value = if status.valued() {
            let v = i.get("value").and_then(Value::as_str).ok_or("bad_value")?;
            if Rat::parse(v).map_err(|_| "bad_value")?.is_zero() != (status == Status::ObservedZero) {
                return Err("zero_status_mismatch");
            }
            Some(v.to_string())
        } else if i.get("value") != Some(&Value::Null) {
            return Err("value_on_non_observation");
        } else if reason.as_deref().unwrap_or("").is_empty() {
            return Err("missing_reason");
        } else {
            None
        };
        let chain_ref = i.get("chain_ref").filter(|c| !c.is_null()).cloned();
        if chain_ref.as_ref().is_some_and(|c| canonical(c).is_err()) {
            return Err("bad_chain_ref");
        }
        Ok(Self {
            source_id,
            partition,
            subject_id,
            event_id,
            observed_at,
            chain_ref,
            source_revision,
            status,
            value,
            reason,
            raw_digest,
            upstream_group: optional(i, "upstream_group").map_err(|()| "bad_upstream_group")?,
            licence: optional(i, "licence").map_err(|()| "bad_licence")?,
            owner: optional(i, "owner").map_err(|()| "bad_owner")?,
        })
    }
    /// The record whose digest is the evidence. A field without a value is null.
    #[must_use]
    pub fn to_value(&self) -> Value {
        json!({
            "source_id": self.source_id, "partition": self.partition, "subject_id": self.subject_id, "event_id": self.event_id,
            "observed_at": self.observed_at, "chain_ref": self.chain_ref, "source_revision": self.source_revision,
            "status": self.status.name(), "value": self.value, "reason": self.reason, "raw_digest": self.raw_digest,
            "upstream_group": self.upstream_group, "licence": self.licence, "owner": self.owner,
        })
    }
    fn key(&self) -> Result<String> {
        canonical(&json!([self.source_id, self.partition, self.subject_id, self.event_id, self.observed_at, self.chain_ref]))
    }
}

/// `1.0` in JSON is the whole number 1 for every reader of the old records.
#[allow(clippy::cast_possible_truncation, clippy::cast_precision_loss)] // guarded by the range
fn whole_double(v: &Value) -> Option<i64> {
    v.as_f64().filter(|x| x.fract() == 0.0 && x.abs() <= crate::canonical::MAX_SAFE as f64).map(|x| x as i64)
}

/// A stored fact.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Row {
    /// When this ledger learned it.
    pub known_at: String,
    /// What was said.
    pub fact: Fact,
    /// Digest of the fact.
    pub fact_digest: String,
    key: String,
    chain_ref: Option<String>,
    known: i64,
    observed: i64,
}

/// What one delivery did.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counts {
    /// First revision of an observation.
    pub new: usize,
    /// A newer revision.
    pub revision: usize,
    /// Already stored.
    pub duplicate: usize,
    /// An older revision that arrived late.
    pub late_revision: usize,
    /// Refused items.
    pub dead: usize,
}

/// Outcome of a delivery.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Delivery {
    /// Everything was stored.
    Applied(Counts),
    /// Some items were refused.
    Partial(Counts),
    /// Every item was refused.
    Failed(Counts),
    /// The same attempt was delivered before. Nothing changed.
    Replayed(Counts),
    /// The attempt name was used for other items. Nothing changed.
    AttemptIdReused,
}

/// A page of items with the position that it reaches.
#[derive(Clone, Debug)]
pub struct Batch<'a> {
    /// Name of the attempt. The same name must always carry the same items.
    pub attempt_id: &'a str,
    /// When the ledger learns it.
    pub known_at: &'a str,
    /// The items as they came.
    pub items: &'a [Value],
    /// Stream and cursor that are stored together with the items.
    pub checkpoint: Option<(&'a str, Value)>,
    /// Test only: stop after this many writes, as a crash would.
    pub interrupt_after: Option<usize>,
}

/// A refused item.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Dead {
    /// The attempt that carried it.
    pub attempt_id: String,
    /// When.
    pub known_at: String,
    /// Why.
    pub reason: &'static str,
    /// Digest of what came.
    pub raw: String,
}

/// The latest real value, beside a failure.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LastKnown {
    /// The exact value.
    pub value: String,
    /// When it held.
    pub observed_at: String,
    /// Its age at the moment of the question.
    pub age_seconds: i64,
}

/// An answer. It always says how old it is.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Reading {
    /// What the ledger can say.
    pub status: Status,
    /// The value, only when it may be used.
    pub value: Option<String>,
    /// Why there is none.
    pub reason: Option<String>,
    /// The moment that was asked about.
    pub as_of: String,
    /// The row behind the answer, if there is one.
    pub basis: Option<Basis>,
    /// The latest value that may be shown, when `value` is absent.
    pub last_known: Option<LastKnown>,
}

/// Where an answer comes from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Basis {
    /// When the value held.
    pub observed_at: String,
    /// When the ledger learned it.
    pub known_at: String,
    /// Age at the moment of the question.
    pub age_seconds: i64,
    /// Revision that was used.
    pub source_revision: i64,
    /// Digest of the fact.
    pub evidence: String,
    /// Digest of the raw bytes.
    pub raw_digest: String,
}

impl Reading {
    /// The record in the shape of the old ledger.
    #[must_use]
    pub fn to_value(&self) -> Value {
        let mut m = Map::new();
        let mut put = |k: &str, v: Value| m.insert(k.into(), v);
        put("status", self.status.name().into());
        put("value", self.value.clone().into());
        put("as_of", self.as_of.clone().into());
        if self.value.is_none() {
            put("reason", self.reason.clone().into());
        }
        if let Some(b) = &self.basis {
            put("observed_at", b.observed_at.clone().into());
            put("known_at", b.known_at.clone().into());
            put("age_seconds", b.age_seconds.into());
            put("source_revision", b.source_revision.into());
            put("evidence", b.evidence.clone().into());
            put("raw_digest", b.raw_digest.clone().into());
            if self.value.is_none() && self.status != Status::Withheld {
                put(
                    "last_known",
                    self.last_known.as_ref().map_or(Value::Null, |l| json!({"value": l.value, "observed_at": l.observed_at, "age_seconds": l.age_seconds})),
                );
            }
        }
        Value::Object(m)
    }
}

/// Which subjects a partition must have.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Want {
    /// This many.
    Count(usize),
    /// Exactly these.
    Subjects(Vec<String>),
}

/// The plan of a crawl: every partition and what it must have.
pub type Manifest = Vec<(String, Want)>;

/// One attempt to publish a cohort.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Run {
    /// Its name.
    pub run_id: String,
    /// When it was made.
    pub known_at: String,
    /// The moment it describes.
    pub as_of: String,
    /// What is missing. A run without problems is complete.
    pub problems: Vec<String>,
    /// Digests of the facts in it, sorted.
    pub members: Vec<String>,
    /// Digest of the members, only for a complete run.
    pub digest: Option<String>,
    known: i64,
    at: i64,
}

impl Run {
    /// Whether nothing is missing.
    #[must_use]
    pub fn complete(&self) -> bool {
        self.problems.is_empty()
    }
}

/// The last complete cohort, and what happened since.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Current {
    /// The cohort, if there is one.
    pub cohort: Option<Run>,
    /// Its age.
    pub age_seconds: Option<i64>,
    /// How many of its facts rest on a block that was replaced since.
    pub retracted_members: usize,
    /// Newer runs that are not complete, with their problems.
    pub newer_incomplete: Vec<(String, Vec<String>)>,
}

#[derive(Clone, Debug)]
struct Retraction {
    chain_ref: String,
    known: i64,
    orphaned: bool,
}

/// The ledger.
#[derive(Clone, Debug)]
pub struct Ledger {
    max_age_seconds: i64,
    allowed: HashSet<String>,
    rows: Vec<Row>,
    by_key: HashMap<String, Vec<usize>>,
    by_partition: HashMap<String, Vec<usize>>,
    by_subject: HashMap<(String, String, String), Vec<usize>>,
    retractions: Vec<Retraction>,
    attempts: HashMap<String, (String, Counts)>,
    dead: Vec<Dead>,
    checkpoints: HashMap<String, Value>,
    runs: Vec<Run>,
    clock: Option<i64>,
}

enum Item {
    Good(Box<Fact>, String),
    Bad(&'static str, String, String),
}
impl Item {
    fn canonical(&self) -> &str {
        match self {
            Self::Good(_, c) | Self::Bad(_, _, c) => c,
        }
    }
}

impl Ledger {
    /// An empty ledger. A value older than `max_age_seconds` is stale, and only
    /// data under an allowed licence is shown.
    #[must_use]
    pub fn new(max_age_seconds: u32, allowed_licences: &[&str]) -> Self {
        Self {
            max_age_seconds: i64::from(max_age_seconds),
            allowed: allowed_licences.iter().map(|s| (*s).to_string()).collect(),
            rows: vec![],
            by_key: HashMap::new(),
            by_partition: HashMap::new(),
            by_subject: HashMap::new(),
            retractions: vec![],
            attempts: HashMap::new(),
            dead: vec![],
            checkpoints: HashMap::new(),
            runs: vec![],
            clock: None,
        }
    }

    fn tick(&self, known_at: &str) -> Result<i64> {
        let v = instant(known_at)?;
        if self.clock.is_some_and(|c| v < c) { Err(Error::refused("known_at_went_backwards")) } else { Ok(v) }
    }

    /// Stores a page, all of it or nothing.
    ///
    /// # Errors
    /// When time goes backwards, or at the injected crash. Nothing is kept then.
    pub fn deliver(&mut self, m: &Batch<'_>) -> Result<Delivery> {
        let mut writes = 0;
        let mut wrote = || {
            writes += 1;
            if m.interrupt_after.is_some_and(|n| writes > n) { Err(Error::refused("injected_interruption")) } else { Ok(()) }
        };
        let mut items = Vec::with_capacity(m.items.len());
        for i in m.items {
            items.push(match Fact::from_item(i) {
                Ok(f) => {
                    let c = canonical(&f.to_value())?;
                    Item::Good(Box::new(f), c)
                }
                Err(bad) => {
                    // An integer that has no canonical form must not keep the rest of the page out.
                    let raw = digest(i).unwrap_or_else(|_| {
                        let mut sorted = i.clone();
                        sorted.sort_all_objects();
                        sha256(sorted.to_string().as_bytes())
                    });
                    let c = canonical(&json!({"bad": bad, "raw": raw}))?;
                    Item::Bad(bad, raw, c)
                }
            });
        }
        // Work in a canonical order, so arrival order inside a batch cannot matter.
        items.sort_by(|a, b| compare(a.canonical(), b.canonical()));
        let batch = digest(&items.iter().map(Item::canonical).collect::<Vec<_>>().into())?;
        if let Some((prior, counts)) = self.attempts.get(m.attempt_id) {
            return Ok(if *prior == batch { Delivery::Replayed(*counts) } else { Delivery::AttemptIdReused });
        }
        let known = self.tick(m.known_at)?;
        let (mut counts, mut dead, mut rows, total) = (Counts::default(), vec![], Vec::<Row>::new(), items.len());
        let mut added: HashMap<String, Vec<usize>> = HashMap::new();
        let bury = |reason, raw| Dead { attempt_id: m.attempt_id.into(), known_at: m.known_at.into(), reason, raw };
        for item in items {
            let (fact, text) = match item {
                Item::Bad(reason, raw, _) => {
                    counts.dead += 1;
                    dead.push(bury(reason, raw));
                    wrote()?;
                    continue;
                }
                Item::Good(f, c) => (*f, c),
            };
            let key = fact.key()?;
            let (mut known_revision, mut newest, mut same) = (false, 0, None);
            let old = self.by_key.get(&key).into_iter().flatten().map(|i| &self.rows[*i]);
            for r in old.chain(added.get(&key).into_iter().flatten().map(|i| &rows[*i])) {
                known_revision = true;
                newest = newest.max(r.fact.source_revision);
                if r.fact.source_revision == fact.source_revision {
                    same = Some(r.fact == fact);
                }
            }
            match same {
                Some(true) => {
                    counts.duplicate += 1;
                    continue;
                }
                Some(false) => {
                    counts.dead += 1;
                    dead.push(bury("conflicting_revision", sha256(text.as_bytes())));
                    wrote()?;
                    continue;
                }
                None if !known_revision => counts.new += 1,
                None if fact.source_revision > newest => counts.revision += 1,
                None => counts.late_revision += 1,
            }
            added.entry(key.clone()).or_default().push(rows.len());
            let chain_ref = fact.chain_ref.as_ref().map(canonical).transpose()?;
            let observed = instant(&fact.observed_at)?;
            rows.push(Row { known_at: m.known_at.into(), fact_digest: sha256(text.as_bytes()), fact, key, chain_ref, known, observed });
            wrote()?;
        }
        wrote()?; // the attempt
        if m.checkpoint.is_some() {
            wrote()?;
        }
        // Nothing below can fail, so a crash above leaves no trace.
        for row in rows {
            let i = self.rows.len();
            let f = &row.fact;
            self.by_key.entry(row.key.clone()).or_default().push(i);
            self.by_partition.entry(f.partition.clone()).or_default().push(i);
            self.by_subject.entry((f.source_id.clone(), f.partition.clone(), f.subject_id.clone())).or_default().push(i);
            self.rows.push(row);
        }
        self.dead.extend(dead);
        self.attempts.insert(m.attempt_id.into(), (batch, counts));
        self.clock = Some(known);
        if let Some((stream, cursor)) = &m.checkpoint {
            self.checkpoints.insert((*stream).to_string(), cursor.clone());
        }
        Ok(if counts.dead == 0 {
            Delivery::Applied(counts)
        } else if counts.dead == total {
            Delivery::Failed(counts)
        } else {
            Delivery::Partial(counts)
        })
    }

    /// Chain references that were replaced, as known at a time. The latest mark wins.
    fn gone(&self, now: i64) -> HashSet<&str> {
        let mut out = HashSet::new();
        for r in self.retractions.iter().filter(|r| r.known <= now) {
            if r.orphaned {
                out.insert(r.chain_ref.as_str());
            } else {
                out.remove(r.chain_ref.as_str());
            }
        }
        out
    }

    fn mark(&mut self, chain_ref: &Value, known_at: &str, orphaned: bool) -> Result<bool> {
        let (known, chain_ref) = (self.tick(known_at)?, canonical(chain_ref)?);
        if self.gone(i64::MAX).contains(chain_ref.as_str()) == orphaned {
            return Ok(false);
        }
        self.clock = Some(known);
        self.retractions.push(Retraction { chain_ref, known, orphaned });
        Ok(true)
    }
    /// Marks a block as replaced from `known_at` on. False when it already was.
    ///
    /// # Errors
    /// When time goes backwards.
    pub fn retract(&mut self, chain_ref: &Value, known_at: &str) -> Result<bool> {
        self.mark(chain_ref, known_at, true)
    }
    /// The same block became canonical again. Its rows count from `known_at` on.
    ///
    /// # Errors
    /// When time goes backwards.
    pub fn restore(&mut self, chain_ref: &Value, known_at: &str) -> Result<bool> {
        self.mark(chain_ref, known_at, false)
    }

    /// The current revision of each observation among these rows, in the order in which they were first visible.
    fn best<'a>(&'a self, rows: impl Iterator<Item = &'a Row>, now: i64, gone: &HashSet<&str>) -> Vec<&'a Row> {
        let (mut out, mut at): (Vec<&Row>, HashMap<&str, usize>) = (vec![], HashMap::new());
        for r in rows {
            if r.known > now || r.observed > now || r.chain_ref.as_deref().is_some_and(|c| gone.contains(c)) {
                continue;
            }
            let i = *at.entry(&r.key).or_insert_with(|| {
                out.push(r);
                out.len() - 1
            });
            if r.fact.source_revision > out[i].fact.source_revision {
                out[i] = r;
            }
        }
        out
    }
    /// The current revision of each observation, as this ledger would have answered then.
    ///
    /// # Errors
    /// On a malformed time.
    pub fn visible(&self, as_of: &str) -> Result<Vec<&Row>> {
        let now = instant(as_of)?;
        Ok(self.best(self.rows.iter(), now, &self.gone(now)))
    }

    /// One source's latest value for a subject.
    ///
    /// # Errors
    /// On a malformed time.
    pub fn read(&self, source_id: &str, partition: &str, subject_id: &str, as_of: &str) -> Result<Reading> {
        let now = instant(as_of)?;
        Ok(self.read_at(source_id, partition, subject_id, as_of, now, &self.gone(now)))
    }
    fn read_at(&self, source: &str, partition: &str, subject: &str, as_of: &str, now: i64, gone: &HashSet<&str>) -> Reading {
        let rows = self.by_subject.get(&(source.into(), partition.into(), subject.into()));
        let mut rows = self.best(rows.into_iter().flatten().map(|i| &self.rows[*i]), now, gone);
        // Newest first. Two events at one instant are decided by the event key.
        rows.sort_by(|a, b| b.observed.cmp(&a.observed).then_with(|| compare(&b.key, &a.key)));
        let mut out =
            Reading { status: Status::Missing, value: None, reason: Some("never_observed".into()), as_of: as_of.into(), basis: None, last_known: None };
        let Some(latest) = rows.first() else { return out };
        let f = &latest.fact;
        let age = |r: &Row| (now - r.observed).div_euclid(1000);
        let may_show = |r: &Row| r.fact.licence.as_ref().is_some_and(|l| self.allowed.contains(l));
        let last = |r: &Row| LastKnown { value: r.fact.value.clone().unwrap_or_default(), observed_at: r.fact.observed_at.clone(), age_seconds: age(r) };
        out.basis = Some(Basis {
            observed_at: f.observed_at.clone(),
            known_at: latest.known_at.clone(),
            age_seconds: age(latest),
            source_revision: f.source_revision,
            evidence: latest.fact_digest.clone(),
            raw_digest: f.raw_digest.clone(),
        });
        if !may_show(latest) {
            out.status = Status::Withheld;
            out.reason = Some("licence_not_allowed".into());
        } else if !f.status.valued() {
            // A failed read stays a failure. The last real value is offered beside it, with its own age.
            out.status = f.status;
            out.reason.clone_from(&f.reason);
            out.last_known = rows.iter().find(|r| r.fact.status.valued()).filter(|r| may_show(r)).map(|r| last(r));
        } else if age(latest) > self.max_age_seconds {
            out.status = Status::Stale;
            out.reason = Some("older_than_max_age".into());
            out.last_known = Some(last(latest));
        } else {
            out.status = f.status;
            out.value.clone_from(&f.value);
            out.reason = None;
        }
        out
    }

    /// Publishes what is known at `as_of` as one cohort. A subject counts only
    /// when some source currently reads as a value. `None` means that the
    /// manifest never arrived. Answers `None` when that run is already complete.
    ///
    /// # Errors
    /// On malformed times, and when the cohort would describe the future.
    pub fn publish(&mut self, run_id: &str, known_at: &str, as_of: &str, manifest: Option<&Manifest>) -> Result<Option<Vec<String>>> {
        let (known, at) = (self.tick(known_at)?, instant(as_of)?);
        if at > known {
            return Err(Error::refused("as_of_after_known_at"));
        }
        if self.runs.iter().any(|r| r.run_id == run_id && r.complete()) {
            return Ok(None);
        }
        let (mut problems, mut members, gone) = (vec![], vec![], self.gone(at));
        match manifest {
            None => problems.push("manifest_missing".to_string()),
            Some(m) if m.is_empty() => problems.push("manifest_empty".into()),
            Some(_) => {}
        }
        for (name, want) in manifest.into_iter().flatten() {
            let named: Option<HashSet<&str>> = match want {
                Want::Subjects(s) => Some(s.iter().map(String::as_str).collect()),
                Want::Count(_) => None,
            };
            let need = match want {
                Want::Count(n) => *n,
                Want::Subjects(_) => named.as_ref().map_or(0, HashSet::len),
            };
            if need == 0 {
                problems.push(format!("partition_expects_nothing:{name}"));
                continue;
            }
            let rows = self.best(self.by_partition.get(name).into_iter().flatten().map(|i| &self.rows[*i]), at, &gone);
            let (mut asked, mut present) = (HashSet::new(), HashSet::new());
            for f in rows.iter().map(|r| &r.fact) {
                if !asked.insert((&f.source_id, &f.subject_id)) {
                    continue;
                }
                let x = self.read_at(&f.source_id, name, &f.subject_id, as_of, at, &gone);
                if let (true, Some(b)) = (x.status.valued(), x.basis) {
                    present.insert(f.subject_id.as_str());
                    members.push(b.evidence);
                }
            }
            let extra = named.as_ref().map_or(0, |n| present.difference(n).count());
            let absent = named.as_ref().map_or(0, |n| n.difference(&present).count());
            if present.len() != need || absent > 0 {
                problems.push(format!("partition_incomplete:{name}:{}/{need}", present.len() - extra));
            }
        }
        members.sort(); // first, so the digest does not depend on order
        let digest = if problems.is_empty() { Some(digest(&members.clone().into())?) } else { None };
        self.clock = Some(known);
        let run = Run { run_id: run_id.into(), known_at: known_at.into(), as_of: as_of.into(), problems: problems.clone(), members, digest, known, at };
        self.runs.push(run);
        Ok(Some(problems))
    }

    /// The last complete cohort known at a time, its age, and any newer failure.
    ///
    /// # Errors
    /// On a malformed time.
    pub fn current_cohort(&self, as_of: &str) -> Result<Current> {
        let now = instant(as_of)?;
        // The newest data wins, not the newest publication: a backfill of an old period never takes over.
        let mut done: Option<(usize, &Run)> = None;
        for (i, r) in self.runs.iter().enumerate().filter(|(_, r)| r.known <= now && r.complete()) {
            if done.is_none_or(|(_, d)| r.at >= d.at) {
                done = Some((i, r));
            }
        }
        let newer = |i: usize, r: &Run| done.is_none_or(|(k, d)| r.at > d.at || (r.at == d.at && i > k));
        let failed = self.runs.iter().enumerate().filter(|(i, r)| r.known <= now && !r.complete() && newer(*i, r));
        let newer_incomplete = failed.map(|(_, r)| (r.run_id.clone(), r.problems.clone())).collect();
        let (gone, members): (_, HashSet<&str>) = (self.gone(now), done.into_iter().flat_map(|(_, d)| d.members.iter().map(String::as_str)).collect());
        let retracted = |r: &&Row| members.contains(r.fact_digest.as_str()) && r.chain_ref.as_deref().is_some_and(|c| gone.contains(c));
        Ok(Current {
            cohort: done.map(|(_, d)| d.clone()),
            age_seconds: done.map(|(_, d)| (now - d.at).div_euclid(1000)),
            retracted_members: if gone.is_empty() { 0 } else { self.rows.iter().filter(retracted).count() },
            newer_incomplete,
        })
    }

    /// The stored position of a stream.
    #[must_use]
    pub fn checkpoint(&self, stream: &str) -> Option<&Value> {
        self.checkpoints.get(stream)
    }
    /// Digest of facts and retractions. Order, time and attempts do not change it.
    ///
    /// # Errors
    /// Never for facts that this ledger accepted.
    pub fn economic_digest(&self) -> Result<String> {
        let mut facts: Vec<&str> = self.rows.iter().map(|r| r.fact_digest.as_str()).collect();
        facts.sort_unstable();
        let mut gone: Vec<&str> = self.gone(i64::MAX).into_iter().collect();
        gone.sort_by(|a, b| compare(a, b));
        digest(&json!({"facts": facts, "retractions": gone}))
    }
    /// How many rows, refused items and retraction marks there are.
    #[must_use]
    pub fn counts(&self) -> (usize, usize, usize) {
        (self.rows.len(), self.dead.len(), self.retractions.len())
    }
    /// The refused items.
    #[must_use]
    pub fn dead(&self) -> &[Dead] {
        &self.dead
    }
}

/// One source's value, to compare with others.
#[derive(Clone, Debug)]
pub struct Quote<'a> {
    /// Who says it.
    pub source_id: &'a str,
    /// The declared upstream.
    pub upstream_group: Option<&'a str>,
    /// Status of the read.
    pub status: Status,
    /// The value, when the status has one.
    pub value: Option<&'a str>,
}

/// What several sources say together.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Corroboration {
    /// `missing`, `disputed`, `single_source` or `corroborated`.
    pub status: &'static str,
    /// Relative spread, lowest and highest value.
    pub range: Option<(Rat, Rat, Rat)>,
    /// How independent the sources are.
    pub independence: Independence,
}

/// Compares one quantity across sources. Sources with a common upstream count
/// once, and agreement needs two. The tolerance is relative and exact.
///
/// # Errors
/// On a malformed value or tolerance.
pub fn corroborate(quotes: &[Quote<'_>], tolerance: &str) -> Result<Corroboration> {
    let usable: Vec<_> = quotes.iter().filter(|q| q.status.valued()).collect();
    let independence = independence(usable.iter().map(|q| (q.source_id, q.upstream_group)));
    let values = usable.iter().map(|q| Rat::parse(q.value.unwrap_or_default())).collect::<Result<Vec<_>>>()?;
    let (Some(low), Some(high)) = (values.iter().min().cloned(), values.iter().max().cloned()) else {
        return Ok(Corroboration { status: "missing", range: None, independence });
    };
    let scale = low.abs().max(high.abs());
    let spread = if scale.is_zero() { Rat::zero() } else { (&high - &low).div(&scale)? };
    let status = if spread > Rat::parse(tolerance)? {
        "disputed"
    } else if independence.independent_groups >= 2 {
        "corroborated"
    } else {
        "single_source"
    };
    Ok(Corroboration { status, range: Some((spread, low, high)), independence })
}

/// Follows a fact back to its raw content. `None` means that it is intact.
///
/// # Errors
/// When the raw content cannot be digested.
pub fn trace_lineage(row: &Row, raw: Option<&Value>) -> Result<Option<&'static str>> {
    let Some(raw) = raw else { return Ok(Some("raw_missing")) };
    Ok(if digest(raw)? == row.fact.raw_digest { None } else { Some("raw_altered") })
}
