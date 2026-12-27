//! Point-in-time records. Every record carries three times:
//!
//! - `effective_at`: when the source says the fact held
//! - `collected_at`: when our collector read it
//! - `first_known_at`: when this exact revision could first be used here
//!
//! A decision at time T may use only records with `first_known_at <= T`.
//!
//! Two record types share one tape: an observation is one provider's reading of
//! one metric of one subject, and a chain record is a head, a finalized mark or
//! a reorganization of a network.
use crate::{Error, Result};
use dsi_replay::canonical::{canonical, digest, whole};
use dsi_replay::evidence::{instant, to_text};
use num_bigint::BigInt;
use serde::{Deserialize, Deserializer, Serialize, Serializer, de::Error as _};
use serde_json::{Map, Value};
use std::collections::BTreeSet;

/// Decimals of every exact level.
const SCALE: usize = 18;
const OBSERVATION: [&str; 24] = [
    "type",
    "id",
    "network",
    "protocol",
    "subject",
    "metric",
    "provider",
    "upstream",
    "block",
    "effective_at",
    "collected_at",
    "first_known_at",
    "revision",
    "correction_of",
    "correction_reason",
    "status",
    "value",
    "unit",
    "decimals",
    "missing_reason",
    "completeness",
    "schema_revision",
    "model_revision",
    "finality",
];
const CHAIN: [&str; 13] =
    ["type", "id", "network", "event", "source", "upstream", "basis", "block", "ancestor", "orphaned", "effective_at", "collected_at", "first_known_at"];

/// A moment with its spelling, because a digest covers the text as it was sent:
/// `2026-01-01T00:00:00Z` or `2026-01-01T00:00:00.000Z`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Time {
    /// Milliseconds since 1970.
    pub ms: i64,
    zeros: bool,
}
impl Time {
    /// A moment in the usual spelling.
    #[must_use]
    pub const fn at(ms: i64) -> Self {
        Self { ms, zeros: false }
    }
    /// A moment that always has three digits after the second.
    #[must_use]
    pub const fn long(ms: i64) -> Self {
        Self { ms, zeros: ms % 1_000 == 0 }
    }
    /// Strict UTC with either no fraction or exactly three digits.
    #[must_use]
    pub fn parse(s: &str) -> Option<Self> {
        if s.len() != 20 && s.len() != 24 {
            return None;
        }
        Some(Self { ms: instant(s).ok()?, zeros: s.ends_with(".000Z") })
    }
    /// The same spelling at a later or earlier moment.
    #[must_use]
    pub const fn plus(self, ms: i64) -> Self {
        Self::at(self.ms + ms)
    }
}
impl std::fmt::Display for Time {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let s = to_text(self.ms);
        if self.zeros { write!(f, "{}.000Z", s.trim_end_matches('Z')) } else { f.write_str(&s) }
    }
}
impl Serialize for Time {
    fn serialize<S: Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
        s.collect_str(self)
    }
}
impl<'de> Deserialize<'de> for Time {
    fn deserialize<D: Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        Self::parse(&String::deserialize(d)?).ok_or_else(|| D::Error::custom("invalid_instant"))
    }
}

macro_rules! names {
    ($(#[$doc:meta])* $name:ident { $($(#[$d:meta])* $v:ident = $s:literal),+ $(,)? }) => {
        $(#[$doc])*
        #[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
        pub enum $name { $($(#[$d])* #[serde(rename = $s)] $v),+ }
        impl $name {
            /// All of them.
            pub const ALL: &'static [Self] = &[$(Self::$v),+];
            /// The name in records.
            #[must_use]
            pub const fn name(self) -> &'static str { match self { $(Self::$v => $s),+ } }
            /// The one with this name.
            #[must_use]
            pub fn from_name(s: &str) -> Option<Self> { match s { $($s => Some(Self::$v),)+ _ => None } }
        }
        impl std::fmt::Display for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str(self.name()) }
        }
    };
}
pub(crate) use names;

names! {
    /// What a reading says about its value.
    Status {
        /// A value other than zero.
        Observed = "observed",
        /// The source affirms zero.
        ObservedZero = "observed_zero",
        /// The source affirms that nothing happened.
        NoActivity = "no_activity",
        /// The source answered without a value.
        Missing = "missing",
        /// The source did not answer.
        Unavailable = "unavailable",
    }
}
names! {
    /// How final the block of a reading is.
    Finality {
        /// Seen.
        Observed = "observed",
        /// Unlikely to be removed.
        Safe = "safe",
        /// Final.
        Finalized = "finalized",
        /// Nobody says.
        Unknown = "unknown",
    }
}
names! {
    /// What a chain record says.
    ChainEvent {
        /// The newest block.
        Head = "head",
        /// The newest final block.
        Finalized = "finalized",
        /// Blocks were removed.
        Reorg = "reorg",
    }
}
names! {
    /// How a chain record is known.
    Basis {
        /// Hash-linked headers were replayed.
        Linked = "linked",
        /// A source says so.
        Reported = "reported",
    }
}

/// A block as a record names it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Block {
    /// Height.
    pub number: i64,
    /// Lower-case hash.
    pub hash: String,
    /// Time of the block.
    pub time: Time,
}
/// How much of an answer arrived.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Completeness {
    /// Parts that arrived.
    pub received: i64,
    /// Parts that were asked for.
    pub expected: i64,
}

/// One provider's reading.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[allow(missing_docs)] // the fields of the record, described in DEFINITIONS.md
pub struct Observation {
    pub id: String,
    pub network: String,
    pub protocol: Option<String>,
    pub subject: String,
    pub metric: String,
    pub provider: String,
    pub upstream: Option<String>,
    pub block: Option<Block>,
    pub effective_at: Time,
    pub collected_at: Time,
    pub first_known_at: Time,
    pub revision: i64,
    pub correction_of: Option<String>,
    pub correction_reason: Option<String>,
    pub status: Status,
    pub value: Option<String>,
    pub unit: String,
    pub decimals: i64,
    pub missing_reason: Option<String>,
    pub completeness: Option<Completeness>,
    pub schema_revision: String,
    pub model_revision: Option<String>,
    pub finality: Finality,
}
/// One source's report about a network.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[allow(missing_docs)] // as above
pub struct Chain {
    pub id: String,
    pub network: String,
    pub event: ChainEvent,
    pub source: String,
    pub upstream: Option<String>,
    pub basis: Basis,
    pub block: Block,
    pub ancestor: Option<i64>,
    pub orphaned: Vec<String>,
    pub effective_at: Time,
    pub collected_at: Time,
    pub first_known_at: Time,
}
/// The fields of a record that nobody has checked yet.
#[allow(clippy::large_enum_variant)] // almost every record is a reading, so a box would only cost time
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(tag = "type", rename_all = "lowercase")]
pub enum Draft {
    /// A reading.
    Observation(Observation),
    /// A chain report.
    Chain(Chain),
}
impl Draft {
    /// Name of the record.
    #[must_use]
    pub fn id(&self) -> &str {
        match self {
            Self::Observation(o) => &o.id,
            Self::Chain(c) => &c.id,
        }
    }
    /// Network it belongs to.
    #[must_use]
    pub fn network(&self) -> &str {
        match self {
            Self::Observation(o) => &o.network,
            Self::Chain(c) => &c.network,
        }
    }
    /// When the fact held, when our collector read it, and when it could first be used here.
    #[must_use]
    pub const fn times(&self) -> [Time; 3] {
        match self {
            Self::Observation(o) => [o.effective_at, o.collected_at, o.first_known_at],
            Self::Chain(c) => [c.effective_at, c.collected_at, c.first_known_at],
        }
    }
    /// When it could first be used here, in milliseconds.
    #[must_use]
    pub const fn known(&self) -> i64 {
        self.times()[2].ms
    }
    /// Who the record says is behind its source.
    #[must_use]
    pub fn upstream(&self) -> Option<&str> {
        match self {
            Self::Observation(o) => o.upstream.as_deref(),
            Self::Chain(c) => c.upstream.as_deref(),
        }
    }
    /// The reading, when it is one.
    #[must_use]
    pub const fn reading(&self) -> Option<&Observation> {
        if let Self::Observation(o) = self { Some(o) } else { None }
    }
    /// The chain report, when it is one.
    #[must_use]
    pub const fn chain(&self) -> Option<&Chain> {
        if let Self::Chain(c) = self { Some(c) } else { None }
    }
    /// The record as JSON.
    #[must_use]
    pub fn to_value(&self) -> Value {
        serde_json::to_value(self).unwrap_or(Value::Null) // null is refused as malformed
    }
    /// Checks the fields.
    ///
    /// # Errors
    /// Names the field at fault, never its content.
    pub fn read(&self) -> std::result::Result<Record, String> {
        Record::read(&self.to_value())
    }
}

/// A checked record with its digest.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record {
    body: Draft,
    digest: String,
}
impl std::ops::Deref for Record {
    type Target = Draft;
    fn deref(&self) -> &Draft {
        &self.body
    }
}

type Checked<T> = std::result::Result<T, String>;
fn no<T>(field: &str) -> Checked<T> {
    Err(field.to_owned())
}

/// A lower-case word, then parts after `.`, `_`, `:` or `-`. The one name that
/// every JavaScript object already has stays refused, so that a tape means the
/// same to every reader.
fn is_id(s: &str) -> bool {
    let b = s.as_bytes();
    let separator = |c: u8| matches!(c, b'.' | b'_' | b':' | b'-');
    let Some(cut) = b.iter().position(|c| separator(*c)).or(Some(b.len())) else { return false };
    b.len() <= 128
        && b.first().is_some_and(u8::is_ascii_lowercase)
        && b[..cut].iter().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
        && (cut == b.len() || b[cut + 1..].split(|c| separator(*c)).all(|part| !part.is_empty() && part.iter().all(u8::is_ascii_alphanumeric)))
        && s != "constructor"
}
/// Names that can be the source of our own replay.
pub(crate) fn is_replay_name(s: &str) -> bool {
    (3..=64).contains(&s.len())
        && s.starts_with(|c: char| c.is_ascii_lowercase())
        && s.bytes().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'.' || c == b'-')
}
fn is_hash(s: &str) -> bool {
    s.strip_prefix("0x").is_some_and(|h| (8..=64).contains(&h.len()) && h.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)))
}
/// Splits a decimal with up to 39 digits before and 18 after the point.
fn decimal(s: &str) -> Option<(bool, &str, &str)> {
    let unsigned = s.strip_prefix('-').unwrap_or(s);
    let (head, tail) = unsigned.split_once('.').map_or((unsigned, None), |(a, b)| (a, Some(b)));
    let digits = |x: &str, most: usize| (1..=most).contains(&x.len()) && x.bytes().all(|c| c.is_ascii_digit());
    let good = digits(head, 39) && (head == "0" || !head.starts_with('0')) && tail.is_none_or(|t| digits(t, SCALE));
    good.then_some((unsigned.len() < s.len(), head, tail.unwrap_or("")))
}
/// Exact fixed-point integer with 18 decimals. None when the text is not a decimal of at most 39 and 18 digits.
#[must_use]
pub fn fixed(s: &str) -> Option<BigInt> {
    let (negative, head, tail) = decimal(s)?;
    let n: BigInt = format!("{head}{tail:0<SCALE$}").parse().ok()?;
    Some(if negative { -n } else { n })
}

struct Fields<'a>(&'a Map<String, Value>);
impl<'a> Fields<'a> {
    fn get(&self, f: &str) -> &'a Value {
        self.0.get(f).unwrap_or(&Value::Null)
    }
    fn id(&self, f: &str) -> Checked<String> {
        match self.get(f).as_str() {
            Some(s) if is_id(s) => Ok(s.to_owned()),
            _ => no(f),
        }
    }
    fn maybe_id(&self, f: &str) -> Checked<Option<String>> {
        if self.get(f).is_null() { Ok(None) } else { self.id(f).map(Some) }
    }
    fn time(&self, f: &str) -> Checked<Time> {
        self.get(f).as_str().and_then(Time::parse).map_or_else(|| no(f), Ok)
    }
    fn natural(&self, f: &str) -> Checked<i64> {
        natural(self.get(f)).map_or_else(|| no(f), Ok)
    }
    fn name<T>(&self, f: &str, of: impl Fn(&str) -> Option<T>) -> Checked<T> {
        self.get(f).as_str().and_then(of).map_or_else(|| no(f), Ok)
    }
}
fn natural(v: &Value) -> Option<i64> {
    whole(v).filter(|n| *n >= 0)
}
fn block(v: &Value) -> Checked<Block> {
    let read = || {
        let o = v.as_object().filter(|o| o.len() == 3)?;
        let hash = o.get("hash")?.as_str().filter(|h| is_hash(h))?;
        Some(Block { number: natural(o.get("number")?)?, hash: hash.to_owned(), time: Time::parse(o.get("time")?.as_str()?)? })
    };
    read().map_or_else(|| no("block"), Ok)
}

impl Record {
    /// Checks one record.
    ///
    /// # Errors
    /// Why it cannot be used. Names only the field, never its content.
    pub fn read(v: &Value) -> Checked<Self> {
        let Some(o) = v.as_object() else { return no("malformed") };
        let (fields, chain): (&[&str], bool) = match o.get("type").and_then(Value::as_str) {
            Some("chain") => (&CHAIN, true),
            Some("observation") => (&OBSERVATION, false),
            _ => return no("type"),
        };
        if let Some(f) = fields.iter().find(|f| !o.contains_key(**f)) {
            return Err(format!("missing_field:{f}"));
        }
        if o.len() != fields.len() {
            return no("unknown_field");
        }
        let r = Fields(o);
        let (id, network, upstream) = (r.id("id")?, r.id("network")?, r.maybe_id("upstream")?);
        let (effective_at, collected_at, first_known_at) = (r.time("effective_at")?, r.time("collected_at")?, r.time("first_known_at")?);
        if first_known_at.ms < collected_at.ms {
            return no("known_before_collected");
        }
        let common = Common { id, network, upstream, effective_at, collected_at, first_known_at };
        let body = if chain { Draft::Chain(read_chain(&r, common)?) } else { Draft::Observation(read_observation(&r, common)?) };
        Ok(Self { body, digest: digest(v).map_err(|e| e.code.to_owned())? })
    }
    /// Digest of the record as it was sent.
    #[must_use]
    pub fn digest(&self) -> &str {
        &self.digest
    }
}

struct Common {
    id: String,
    network: String,
    upstream: Option<String>,
    effective_at: Time,
    collected_at: Time,
    first_known_at: Time,
}

fn read_chain(r: &Fields<'_>, c: Common) -> Checked<Chain> {
    let event = r.name("event", ChainEvent::from_name)?;
    let source = r.id("source")?;
    let basis = r.name("basis", Basis::from_name)?;
    let block = block(r.get("block"))?;
    let hashes = || {
        let list = r.get("orphaned").as_array().filter(|l| l.len() <= 256)?;
        let hashes: Vec<String> = list.iter().map(|h| h.as_str().filter(|h| is_hash(h)).map(str::to_owned)).collect::<Option<_>>()?;
        (hashes.iter().collect::<BTreeSet<_>>().len() == hashes.len()).then_some(hashes)
    };
    let Some(orphaned) = hashes().filter(|h| (event == ChainEvent::Reorg) != h.is_empty()) else { return no("orphaned") };
    let ancestor = if event == ChainEvent::Reorg {
        let below = natural(r.get("ancestor")).filter(|a| *a < block.number && !orphaned.contains(&block.hash));
        if below.is_none() {
            return no("ancestor");
        }
        below
    } else if r.get("ancestor").is_null() {
        None
    } else {
        return no("ancestor");
    };
    let Common { id, network, upstream, effective_at, collected_at, first_known_at } = c;
    Ok(Chain { id, network, event, source, upstream, basis, block, ancestor, orphaned, effective_at, collected_at, first_known_at })
}

fn read_observation(r: &Fields<'_>, c: Common) -> Checked<Observation> {
    let (subject, metric, provider) = (r.id("subject")?, r.id("metric")?, r.id("provider")?);
    let (unit, schema_revision) = (r.id("unit")?, r.id("schema_revision")?);
    let (protocol, model_revision) = (r.maybe_id("protocol")?, r.maybe_id("model_revision")?);
    let block = if r.get("block").is_null() { None } else { Some(block(r.get("block"))?) };
    let revision = r.natural("revision")?;
    let link = |f: &str| r.maybe_id(f).map_err(|_| "correction".to_owned());
    let (correction_of, correction_reason) = (link("correction_of")?, link("correction_reason")?);
    let named = correction_of.is_some() && correction_reason.is_some() && correction_of.as_ref() != Some(&c.id);
    if if revision == 0 { correction_of.is_some() || correction_reason.is_some() } else { !named } {
        return no("correction");
    }
    let finality = r.name("finality", Finality::from_name)?;
    let status = r.name("status", Status::from_name)?;
    let decimals = r.natural("decimals")?;
    if decimals > 18 {
        return no("decimals");
    }
    let completeness = match r.get("completeness") {
        Value::Null => None,
        v => {
            let read = || {
                let o = v.as_object().filter(|o| o.len() == 2)?;
                let (received, expected) = (natural(o.get("received")?)?, natural(o.get("expected")?)?);
                (expected >= 1 && received <= expected).then_some(Completeness { received, expected })
            };
            Some(read().map_or_else(|| no("completeness"), Ok)?)
        }
    };
    let (raw, reason) = (r.get("value"), r.get("missing_reason"));
    let (value, missing_reason) = if matches!(status, Status::Observed | Status::ObservedZero) {
        let Some((text, (_, head, tail))) = raw.as_str().and_then(|s| Some((s, decimal(s)?))) else { return no("value") };
        if i64::try_from(tail.len()).is_ok_and(|n| n > decimals) {
            return no("decimals");
        }
        let zero = head.bytes().chain(tail.bytes()).all(|c| c == b'0');
        if zero != (status == Status::ObservedZero) {
            return no("zero_not_affirmed");
        }
        if !reason.is_null() {
            return no("missing_reason");
        }
        (Some(text.to_owned()), None)
    } else {
        if !raw.is_null() {
            return no("value_on_non_observation");
        }
        (None, Some(r.id("missing_reason")?))
    };
    let Common { id, network, upstream, effective_at, collected_at, first_known_at } = c;
    Ok(Observation {
        id,
        network,
        protocol,
        subject,
        metric,
        provider,
        upstream,
        block,
        effective_at,
        collected_at,
        first_known_at,
        revision,
        correction_of,
        correction_reason,
        status,
        value,
        unit,
        decimals,
        missing_reason,
        completeness,
        schema_revision,
        model_revision,
        finality,
    })
}

impl Observation {
    /// The subject across all providers.
    #[must_use]
    pub fn subject_key(&self) -> String {
        format!("{}|{}|{}", self.network, self.subject, self.metric)
    }
    /// The share of the answer that arrived, in parts per million, rounded down.
    pub(crate) fn complete_ppm(&self) -> Option<i64> {
        let c = self.completeness?;
        i64::try_from(i128::from(c.received) * 1_000_000 / i128::from(c.expected)).ok()
    }
    /// What a reading says, without when or under which ID it was delivered or how
    /// final it was. Equal facts are repeats.
    #[must_use]
    pub fn fact(&self) -> String {
        let mut v = serde_json::to_value(self).unwrap_or(Value::Null);
        for f in ["id", "collected_at", "first_known_at", "finality"] {
            v.as_object_mut().and_then(|o| o.remove(f));
        }
        canonical(&v).unwrap_or_default()
    }
    /// As comparing [`Observation::fact`] of both, without the text.
    #[must_use]
    pub fn same_fact(&self, o: &Self) -> bool {
        self.effective_at == o.effective_at
            && self.revision == o.revision
            && self.value == o.value
            && self.status == o.status
            && self.block == o.block
            && self.decimals == o.decimals
            && self.completeness == o.completeness
            && self.missing_reason == o.missing_reason
            && self.unit == o.unit
            && self.upstream == o.upstream
            && self.protocol == o.protocol
            && self.schema_revision == o.schema_revision
            && self.model_revision == o.model_revision
            && self.correction_of == o.correction_of
            && self.correction_reason == o.correction_reason
            && (&self.network, &self.subject, &self.metric, &self.provider) == (&o.network, &o.subject, &o.metric, &o.provider)
    }
}

const CLAMP: i64 = 1_000_000_000;
/// Change from `b` to `a` in parts per million of `b`, cut toward zero. A change
/// from zero has no ratio and reads as the greatest one. For levels that pass
/// near zero, `scale` replaces the size of `b`, so that the distance from `a` to
/// `b` is the distance from `b` to `a`.
#[must_use]
pub fn ppm(a: &BigInt, b: &BigInt, scale: &BigInt) -> i64 {
    let zero = BigInt::ZERO;
    if a == b {
        return 0;
    }
    let sign = if a > b { CLAMP } else { -CLAMP };
    let base = if *scale == zero { b.magnitude().clone().into() } else { scale.clone() };
    if base == zero {
        return sign;
    }
    let r: BigInt = (a - b) * 1_000_000 / base;
    i64::try_from(r).map_or(sign, |r| r.clamp(-CLAMP, CLAMP))
}

/// Checks one record, for callers that work with errors of this workspace.
///
/// # Errors
/// `bad_anomaly_record`, with the field as detail.
pub fn read(v: &Value) -> Result<Record> {
    Record::read(v).map_err(|field| Error::usage("bad_anomaly_record").with(field))
}
