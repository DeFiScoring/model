//! Is a source there at all? A monitor beside the classifier (#229).
//!
//! The classifier asks what explains a value. This module asks an earlier
//! question: which sources answered, which of them say something new, and is
//! that enough to compare anything? It keeps two clocks for each source. The
//! observation clock moves when anything arrives. The event clock moves when a
//! newer effective time arrives. A source whose first clock runs while the
//! second one stands still repeats an old report.
//!
//! Time moves only with [`Monitor::advance`], so a tick without any record is
//! decided like every other one. One report of a reorganization asks for more
//! evidence and never confirms anything. Nothing here is wired to an alert, and
//! the classifier does not read it.
use crate::observation::{Basis, ChainEvent, Draft, Observation, Record, Status, Time, names};
use crate::{Error, Result};
use dsi_replay::canonical::{digest, sha256};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

#[path = "availability_shadow.rs"]
pub mod shadow;

/// The version of the policy and its rules.
pub const POLICY: &str = "dsi.availability-policy/1";
const RHYTHMS: &str = "dsi.availability-rhythms/1";
const STATE: &str = "dsi.availability-state/2";
const TICK: &str = "dsi.availability/1";
/// Sources of one kind on one tape, waiting records and open reports of one source.
const MOST: (usize, usize, usize) = (4_096, 20_000, 32);
/// Independent groups that a comparison and a confirmation need.
const QUORUM: usize = 2;

/// The operating point. `least_missed` is that of the classifier. `odds` is the smallest tried power of ten without a
/// false tick on the development tapes.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Policy {
    /// One decision in each tick.
    pub tick_ms: i64,
    /// Expected readings in a row that have to be missing, at least.
    pub least_missed: i64,
    /// An ordinary source may miss as many in a row as this once in this many readings.
    pub odds: i64,
    /// Expected readings in the window. With fewer there is no rhythm and no judgement.
    pub least_expected: i64,
    /// A source that would need more missing readings than this is not judged.
    pub most_missed: i64,
    /// Answers in a row without a value.
    pub blanks: i64,
    /// How long a report of a reorganization stays open.
    pub hold_ticks: i64,
    /// A reading dated later than its own collection by more than this does not move the event clock.
    pub skew_ms: i64,
}
impl Default for Policy {
    fn default() -> Self {
        Self { tick_ms: 60_000, least_missed: 3, odds: 10_000, least_expected: 12, most_missed: 32, blanks: 2, hold_ticks: 10, skew_ms: 5_000 }
    }
}
impl Policy {
    /// The policy, when every setting is in its range.
    ///
    /// # Errors
    /// `bad_setting` with its name.
    pub fn checked(self) -> Result<Self> {
        let rows = [
            ("tick_ms", self.tick_ms, 1),
            ("least_missed", self.least_missed, 1),
            ("odds", self.odds, 2),
            ("least_expected", self.least_expected, 3),
            ("most_missed", self.most_missed, self.least_missed),
            ("blanks", self.blanks, 1),
            ("hold_ticks", self.hold_ticks, 1),
            ("skew_ms", self.skew_ms, 0),
        ];
        // The upper bound keeps every product inside the integers.
        match rows.into_iter().find(|(_, n, least)| n < least || *n > 1 << 30) {
            Some((name, ..)) => Err(Error::usage("bad_setting").with(name)),
            None => Ok(self),
        }
    }
    /// Names the policy.
    ///
    /// # Errors
    /// Never for a checked policy.
    pub fn digest(&self) -> Result<String> {
        digest(&json!({ "schema": POLICY, "policy": to_value(self)? }))
    }
    /// The first tick at or after `t`.
    const fn tick(&self, t: i64) -> i64 {
        t.div_euclid(self.tick_ms) + (t.rem_euclid(self.tick_ms) != 0) as i64
    }
}
fn to_value<T: Serialize>(x: &T) -> Result<Value> {
    serde_json::to_value(x).map_err(|_| Error::drift("not_serializable"))
}

/// How a source usually delivers, in ticks.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Rhythm {
    /// Usual distance between two readings.
    pub cadence: i64,
    /// Readings that were expected in the window, without long gaps that were taken as faults.
    pub expected: i64,
    /// How many of them did not come.
    pub missed: i64,
    /// More ticks than this without a reading are not usual.
    pub limit: i64,
}
/// The smallest number of misses in a row that a source with this share of misses reaches at most once in `odds` readings.
/// The share is one miss higher than the counted one, so a short window never claims a perfect source.
fn run_of_misses(missed: i64, expected: i64, p: &Policy) -> Option<i64> {
    const ONE: i128 = 1_000_000_000_000;
    let share = i128::from(missed + 1) * ONE / i128::from(expected + 2);
    let mut rest = ONE;
    for k in 1..=p.most_missed {
        rest = (rest * share + ONE - 1) / ONE;
        if k >= p.least_missed && rest * i128::from(p.odds) <= ONE {
            return Some(k);
        }
    }
    None
}
impl Rhythm {
    /// Learns from the ticks at which something new came, in order and each once.
    #[must_use]
    pub fn learn(ticks: &[i64], p: &Policy) -> Option<Self> {
        let mut gaps: Vec<i64> = ticks.windows(2).map(|w| w[1] - w[0]).collect();
        gaps.sort_unstable();
        // The upper middle one. A source that skips every second reading has the longer rhythm.
        let cadence = *gaps.get(gaps.len() / 2)?;
        let slots = |g: i64| ((2 * g + cadence) / (2 * cadence)).max(1);
        let judge = |of: &[i64]| {
            let expected: i64 = of.iter().map(|g| slots(*g)).sum();
            let missed = expected - i64::try_from(of.len()).unwrap_or(i64::MAX);
            (expected >= p.least_expected).then(|| Some((expected, missed, run_of_misses(missed, expected, p)?)))?
        };
        // One or two gaps that the others do not explain were faults in the window. Three or more belong to the pattern.
        let few = gaps.len().saturating_sub(2);
        let (_, _, run) = judge(&gaps[..few])?;
        let usual = gaps[..few].iter().chain(gaps[few..].iter().filter(|g| slots(**g) <= run)).copied().collect::<Vec<_>>();
        let (expected, missed, run) = judge(&usual)?;
        let limit = run * cadence;
        let longest = usual.iter().copied().max().unwrap_or(0);
        Some(Self { cadence, expected, missed, limit: if longest > limit { longest + cadence } else { limit } })
    }
}

/// What was learned about one feed of one subject.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Feed {
    /// Who is behind it. Nothing when nobody knows, or when it named more than one.
    pub upstream: Option<String>,
    /// Rhythm of the observation clock.
    pub observed: Option<Rhythm>,
    /// Rhythm of the event clock.
    pub event: Option<Rhythm>,
}
/// What was learned about one chain source.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Node {
    /// Who is behind it.
    pub upstream: Option<String>,
    /// Rhythm of its answers.
    pub observed: Option<Rhythm>,
    /// Rhythm of its height.
    pub event: Option<Rhythm>,
}
/// Everything that is usual, frozen before the first decision.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Rhythms {
    /// `dsi.availability-rhythms/1`.
    pub schema: String,
    /// Digest of the policy.
    pub policy: String,
    /// The end of the window.
    pub to: Time,
    /// By `network|subject|metric` and provider.
    pub feeds: BTreeMap<String, BTreeMap<String, Feed>>,
    /// By network and source.
    pub nodes: BTreeMap<String, BTreeMap<String, Node>>,
    /// Digest of the rest.
    pub digest: String,
}
#[derive(Default)]
struct Seen {
    upstreams: BTreeSet<Option<String>>,
    observed: BTreeSet<i64>,
    event: BTreeSet<i64>,
    top: Option<i64>,
}
impl Seen {
    fn add(&mut self, r: &Record, height: Option<i64>, p: &Policy) {
        self.upstreams.insert(r.upstream().map(str::to_owned));
        let tick = p.tick(r.known());
        self.observed.insert(tick);
        if height > self.top {
            self.top = height;
            self.event.insert(tick);
        }
    }
    fn learned(&self, p: &Policy) -> (Option<String>, Option<Rhythm>, Option<Rhythm>) {
        let of = |x: &BTreeSet<i64>| Rhythm::learn(&x.iter().copied().collect::<Vec<_>>(), p);
        let one = if self.upstreams.len() == 1 { self.upstreams.first().cloned().flatten() } else { None };
        (one, of(&self.observed), of(&self.event))
    }
}
/// The effective time that moves the event clock.
fn event_of(o: &Observation, p: &Policy) -> Option<i64> {
    (o.effective_at.ms <= o.collected_at.ms + p.skew_ms).then_some(o.effective_at.ms)
}
impl Rhythms {
    /// Learns from the records that were known from `from` to `to`.
    ///
    /// # Errors
    /// When the window is empty, a setting is out of range or there are too many sources.
    pub fn learn(records: &[Record], from: Time, to: Time, policy: &Policy) -> Result<Self> {
        let p = policy.clone().checked()?;
        if from.ms >= to.ms {
            return Err(Error::usage("bad_calibration_window"));
        }
        let mut rows: Vec<&Record> = records.iter().filter(|r| (from.ms..=to.ms).contains(&r.known())).collect();
        rows.sort_by_key(|r| place(r));
        let (mut feeds, mut nodes) = (BTreeMap::<String, BTreeMap<String, Seen>>::new(), BTreeMap::<String, BTreeMap<String, Seen>>::new());
        for r in rows {
            match &**r {
                Draft::Observation(o) => feeds.entry(o.subject_key()).or_default().entry(o.provider.clone()).or_default().add(r, event_of(o, &p), &p),
                Draft::Chain(c) if c.event == ChainEvent::Head => {
                    nodes.entry(c.network.clone()).or_default().entry(c.source.clone()).or_default().add(r, Some(c.block.number), &p)
                }
                Draft::Chain(_) => {}
            }
        }
        if feeds.values().chain(nodes.values()).map(BTreeMap::len).sum::<usize>() > MOST.0 {
            return Err(Error::refused("too_many_sources"));
        }
        let feed = |s: &Seen| {
            let (upstream, observed, event) = s.learned(&p);
            Feed { upstream, observed, event }
        };
        let node = |s: &Seen| {
            let (upstream, observed, event) = s.learned(&p);
            Node { upstream, observed, event }
        };
        let mut out = Self {
            schema: RHYTHMS.into(),
            policy: p.digest()?,
            to,
            feeds: feeds.iter().map(|(k, x)| (k.clone(), x.iter().map(|(n, s)| (n.clone(), feed(s))).collect())).collect(),
            nodes: nodes.iter().map(|(k, x)| (k.clone(), x.iter().map(|(n, s)| (n.clone(), node(s))).collect())).collect(),
            digest: String::new(),
        };
        out.digest = out.sealed()?;
        Ok(out)
    }
    fn sealed(&self) -> Result<String> {
        digest(&to_value(&Self { digest: String::new(), ..self.clone() })?)
    }
}

names! {
    /// What one feed does.
    FeedState {
        /// It answers and says something new in its usual rhythm.
        Reporting = "reporting",
        /// It answers that nothing happened.
        NoActivity = "no_activity",
        /// It answers without a value.
        MissingObservation = "missing_observation",
        /// It answers, and only with what it said before.
        StaleReport = "stale_report",
        /// Nothing arrived for longer than is usual.
        Silent = "silent",
        /// Too little is known about its rhythm.
        NotJudged = "not_judged",
    }
}
impl FeedState {
    /// Whether the feed is at fault or cut off.
    #[must_use]
    pub const fn fails(self) -> bool {
        matches!(self, Self::MissingObservation | Self::StaleReport | Self::Silent)
    }
    const fn works(self) -> bool {
        matches!(self, Self::Reporting | Self::NoActivity)
    }
}
names! {
    /// Whether anything can be compared.
    Coverage {
        /// Two independent groups or more work, and no feed fails.
        Covered = "covered",
        /// Two independent groups or more work, and a feed fails.
        Degraded = "degraded",
        /// Fewer than two independent groups are known to work.
        InsufficientQuorum = "insufficient_quorum",
        /// Every feed fails.
        Dark = "dark",
    }
}
names! {
    /// What the chain sources say while every feed fails.
    Contrast {
        /// The chain moves, so the feeds failed and not the chain.
        ChainMoves = "chain_moves",
        /// Two independent chain sources answer, and none of them moves. It is no proof of a stopped chain.
        ChainStands = "chain_stands",
        /// No chain source answers either. The fault can be anywhere, also in our own collection.
        NothingArrives = "nothing_arrives",
        /// The chain sources do not allow a statement.
        Unknown = "unknown_cause",
    }
}
/// The answer for one subject at one tick.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct SubjectState {
    /// `network|subject|metric`.
    pub subject: String,
    /// Whether anything can be compared.
    pub coverage: Coverage,
    /// Only when every feed fails.
    pub contrast: Option<Contrast>,
    /// Independent groups that work.
    pub groups: usize,
    /// Every calibrated feed.
    pub feeds: BTreeMap<String, FeedState>,
}
/// A reorganization that somebody reported.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Report {
    /// The network.
    pub network: String,
    /// The removed block.
    pub block: String,
    /// The sources that reported it.
    pub sources: Vec<String>,
    /// The first report.
    pub since: Time,
    /// `evidence_requested`, or `confirmed` by a linked replay or by two independent groups for this very block.
    pub state: &'static str,
}
/// Everything that is said about one tick.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Said {
    /// `dsi.availability/1`.
    pub schema: &'static str,
    /// The tick.
    pub at: Time,
    /// By name.
    pub subjects: Vec<SubjectState>,
    /// Open reports of reorganizations.
    pub reorganizations: Vec<Report>,
}

/// The clocks of one source.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
struct Clocks {
    /// Tick of the last arrival.
    observed: i64,
    /// The newest effective time or the greatest height.
    top: Option<i64>,
    /// Tick at which it was reached.
    event: i64,
    /// Answers in a row without a value.
    blanks: i64,
    /// Whether the newest answer says that nothing happened.
    idle: bool,
    /// The upstream that it named last, when that is not the learned one.
    claims: Option<String>,
    last: Option<shadow::Evidence>,
    progress: Option<shadow::Evidence>,
    latest_blanks: i64,
    latest_idle: bool,
}
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
struct Removal {
    network: String,
    source: String,
    upstream: Option<String>,
    /// Another upstream that the report itself names.
    claims: Option<String>,
    linked: bool,
    known: i64,
    blocks: Vec<String>,
    replacement: String,
    ancestor: Option<i64>,
    evidence: shadow::Evidence,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
struct State {
    schema: String,
    policy: String,
    rhythms: String,
    decided: i64,
    primed: bool,
    feeds: BTreeMap<String, BTreeMap<String, Clocks>>,
    nodes: BTreeMap<String, BTreeMap<String, Clocks>>,
    removals: Vec<Removal>,
    buffer: Vec<Value>,
    refused: BTreeMap<String, u64>,
    chain: String,
}
type Place = (i64, String, String);
fn place(r: &Record) -> Place {
    (r.known(), r.id().to_owned(), r.digest().to_owned())
}

/// The monitor. It holds two clocks for each calibrated source, waiting records and open reports, and nothing else.
#[derive(Clone, Debug)]
pub struct Monitor {
    policy: Policy,
    rhythms: Rhythms,
    state: State,
    buffer: BTreeMap<Place, Record>,
}
impl Monitor {
    /// Decides its first tick after `start`. Every calibrated source counts as heard at `start`, unless [`Monitor::prime`] says more.
    ///
    /// # Errors
    /// When the rhythms were altered or belong to another policy, or when the start is not on a tick or lies in the window.
    pub fn new(rhythms: Rhythms, policy: Policy, start: Time) -> Result<Self> {
        let policy = policy.checked()?;
        if rhythms.schema != RHYTHMS || rhythms.digest != rhythms.sealed()? {
            return Err(Error::drift("rhythms_altered"));
        }
        if rhythms.policy != policy.digest()? {
            return Err(Error::drift("rhythms_of_other_policy"));
        }
        if start.ms.rem_euclid(policy.tick_ms) != 0 {
            return Err(Error::usage("bad_start"));
        }
        if start.ms < rhythms.to.ms {
            return Err(Error::refused("replay_overlaps_calibration"));
        }
        let tick = policy.tick(start.ms);
        let fresh = || Clocks { observed: tick, event: tick, ..Clocks::default() };
        let state = State {
            schema: STATE.into(),
            policy: rhythms.policy.clone(),
            rhythms: rhythms.digest.clone(),
            decided: start.ms,
            primed: false,
            feeds: rhythms.feeds.iter().map(|(k, x)| (k.clone(), x.keys().map(|n| (n.clone(), fresh())).collect())).collect(),
            nodes: rhythms.nodes.iter().map(|(k, x)| (k.clone(), x.keys().map(|n| (n.clone(), fresh())).collect())).collect(),
            removals: vec![],
            buffer: vec![],
            refused: BTreeMap::new(),
            chain: digest(&Value::Null)?,
        };
        Ok(Self { policy, rhythms, state, buffer: BTreeMap::new() })
    }
    /// Once before the first tick, sets the clocks from records known by the start.
    pub fn prime(&mut self, records: &[Record]) {
        if self.state.primed {
            self.refuse("replay_already_started");
            return;
        }
        self.state.primed = true;
        let start = self.state.decided;
        let mut rows: Vec<&Record> = records.iter().filter(|r| r.known() <= start).collect();
        rows.sort_by_key(|r| place(r));
        let mut last: BTreeSet<(String, String)> = BTreeSet::new();
        for r in rows {
            if let Some((key, name)) = Self::name(r)
                && last.insert((key.clone(), name.clone()))
                && let Some(c) = self.clocks(r, &key, &name)
            {
                *c = Clocks::default();
            }
            self.apply(r);
        }
    }
    /// Continues from [`Monitor::snapshot`].
    ///
    /// # Errors
    /// When it is damaged, of another version, or of other rhythms.
    pub fn restore(rhythms: Rhythms, policy: Policy, snapshot: &str) -> Result<Self> {
        let damaged = || Error::drift("snapshot_damaged");
        let [seal, text]: [String; 2] = serde_json::from_str(snapshot).map_err(|_| damaged())?;
        if sha256(text.as_bytes()) != seal {
            return Err(damaged());
        }
        let raw: Value = serde_json::from_str(&text).map_err(|_| damaged())?;
        if raw["schema"] != STATE {
            return Err(Error::drift("snapshot_version"));
        }
        let mut state: State = serde_json::from_value(raw).map_err(|_| damaged())?;
        let fresh = Self::new(rhythms.clone(), policy, Time::at(state.decided))?;
        if state.rhythms != rhythms.digest {
            return Err(Error::drift("snapshot_of_other_rhythms"));
        }
        if state.policy != fresh.state.policy
            || state.buffer.len() > MOST.1
            || state.removals.len() > MOST.0
            || !same_sources(&state.feeds, &fresh.state.feeds)
            || !same_sources(&state.nodes, &fresh.state.nodes)
        {
            return Err(damaged());
        }
        let read = |v: Value| Record::read(&v).map(|r| (place(&r), r));
        let buffer = std::mem::take(&mut state.buffer).into_iter().map(read).collect::<std::result::Result<_, _>>().map_err(|_| damaged())?;
        Ok(Self { state, buffer, ..fresh })
    }
    /// Everything that is needed to continue, sealed with its digest.
    ///
    /// # Errors
    /// Never for a state that this monitor made.
    pub fn snapshot(&self) -> Result<String> {
        let state = State { buffer: self.buffer.values().map(|r| r.to_value()).collect(), ..self.state.clone() };
        let text = serde_json::to_string(&state).map_err(|_| Error::drift("not_serializable"))?;
        serde_json::to_string(&[sha256(text.as_bytes()), text]).map_err(|_| Error::drift("not_serializable"))
    }
    /// Digest over everything said so far.
    #[must_use]
    pub fn digest(&self) -> &str {
        &self.state.chain
    }
    /// Refused records by reason.
    #[must_use]
    pub const fn refused(&self) -> &BTreeMap<String, u64> {
        &self.state.refused
    }
    /// Waiting records and open reports.
    #[must_use]
    pub fn held(&self) -> (usize, usize) {
        (self.buffer.len(), self.state.removals.len())
    }

    /// Offers a record that nobody has checked. A malformed one, for example without a time, is refused and counted. Its source gets no credit for it.
    pub fn push_value(&mut self, v: &Value) -> bool {
        match Record::read(v) {
            Ok(r) => self.push(r),
            Err(_) => self.refuse("malformed"),
        }
    }
    /// Offers a record in any order. It is used at the first tick at which it was known. Returns whether it waits now.
    pub fn push(&mut self, r: Record) -> bool {
        if r.known() <= self.state.decided {
            return self.refuse("time_already_decided");
        }
        if !self.calibrated(&r) {
            return self.refuse("source_not_calibrated");
        }
        if self.buffer.len() >= MOST.1 && !self.buffer.contains_key(&place(&r)) {
            return self.refuse("buffer_full");
        }
        self.buffer.insert(place(&r), r);
        true
    }
    fn refuse(&mut self, reason: &str) -> bool {
        *self.state.refused.entry(reason.to_owned()).or_default() += 1;
        false
    }
    fn calibrated(&self, r: &Record) -> bool {
        match &**r {
            Draft::Observation(o) => self.rhythms.feeds.get(&o.subject_key()).is_some_and(|x| x.contains_key(&o.provider)),
            // A linked replay proves a removal by itself, so it needs no calibration.
            Draft::Chain(c) => c.basis == Basis::Linked || self.rhythms.nodes.get(&c.network).is_some_and(|x| x.contains_key(&c.source)),
        }
    }
    fn name(r: &Record) -> Option<(String, String)> {
        match &**r {
            Draft::Observation(o) => Some((o.subject_key(), o.provider.clone())),
            Draft::Chain(c) if c.event == ChainEvent::Head => Some((c.network.clone(), c.source.clone())),
            Draft::Chain(_) => None,
        }
    }
    fn clocks(&mut self, r: &Record, key: &str, name: &str) -> Option<&mut Clocks> {
        let by = if r.reading().is_some() { &mut self.state.feeds } else { &mut self.state.nodes };
        by.get_mut(key)?.get_mut(name)
    }
    fn apply(&mut self, r: &Record) {
        let (tick, skew) = (self.policy.tick(r.known()), self.policy.clone());
        if let Draft::Chain(c) = &**r
            && c.event == ChainEvent::Reorg
        {
            let mine = |x: &Removal| (&x.network, &x.source) == (&c.network, &c.source);
            // Limited for each source, so a noisy one cannot push out what another one reported.
            if self.state.removals.iter().filter(|x| mine(x)).count() >= MOST.2 {
                self.refuse("too_many_reports");
                return;
            }
            if self.state.removals.len() >= MOST.0 {
                self.refuse("report_buffer_full");
                return;
            }
            let upstream = self.rhythms.nodes.get(&c.network).and_then(|x| x.get(&c.source)).and_then(|n| n.upstream.clone());
            let claims = c.upstream.clone().filter(|u| upstream.as_ref() != Some(u));
            let (known, linked) = (r.known(), c.basis == Basis::Linked);
            self.state.removals.push(Removal {
                network: c.network.clone(),
                source: c.source.clone(),
                upstream,
                claims,
                linked,
                known,
                blocks: c.orphaned.clone(),
                replacement: c.block.hash.clone(),
                ancestor: c.ancestor,
                evidence: shadow::Evidence::of(r),
            });
            return;
        }
        let Some((key, name)) = Self::name(r) else { return };
        let learned = if r.reading().is_some() {
            self.rhythms.feeds.get(&key).and_then(|x| x.get(&name)).and_then(|f| f.upstream.clone())
        } else {
            self.rhythms.nodes.get(&key).and_then(|x| x.get(&name)).and_then(|n| n.upstream.clone())
        };
        let claims = r.upstream().map(str::to_owned).filter(|u| learned.as_ref() != Some(u));
        let Some(clocks) = self.clocks(r, &key, &name) else { return };
        clocks.observed = clocks.observed.max(tick);
        clocks.claims = claims;
        let candidate = shadow::Evidence::of(r);
        let previous = clocks.last.as_ref();
        let newer = previous.is_none_or(|p| candidate.collected_at.ms > p.collected_at.ms);
        let corrected = r
            .reading()
            .is_some_and(|o| previous.is_some_and(|p| candidate.collected_at.ms == p.collected_at.ms && o.correction_of.as_deref() == Some(p.id.as_str())));
        if newer || corrected {
            if let Some(o) = r.reading() {
                clocks.latest_blanks = if matches!(o.status, Status::Missing | Status::Unavailable) {
                    (clocks.latest_blanks + i64::from(newer)).max(1).min(skew.blanks)
                } else {
                    0
                };
                clocks.latest_idle = o.status == Status::NoActivity;
            }
            clocks.last = Some(candidate.clone());
        }
        let top = match &**r {
            Draft::Observation(o) => event_of(o, &skew),
            Draft::Chain(c) => Some(c.block.number),
        };
        // Late history does not move the event clock and does not say how the source is now.
        if top <= clocks.top {
            return;
        }
        (clocks.top, clocks.event) = (top, tick);
        if candidate.event_at.ms <= candidate.collected_at.ms + skew.skew_ms {
            clocks.progress = Some(candidate);
        }
        if let Some(o) = r.reading() {
            clocks.blanks = if matches!(o.status, Status::Missing | Status::Unavailable) { clocks.blanks + 1 } else { 0 };
            clocks.idle = o.status == Status::NoActivity;
        }
    }

    /// Decides every tick up to `until`, also those without a record.
    ///
    /// # Errors
    /// When a tick cannot be digested.
    pub fn advance(&mut self, until: Time, mut sink: impl FnMut(&Said)) -> Result<()> {
        while self.state.decided + self.policy.tick_ms <= until.ms {
            self.state.primed = true;
            let t = self.state.decided + self.policy.tick_ms;
            let later = self.buffer.split_off(&(t + 1, String::new(), String::new()));
            for r in std::mem::replace(&mut self.buffer, later).into_values() {
                self.apply(&r);
            }
            self.state.decided = t;
            let hold = self.policy.hold_ticks * self.policy.tick_ms;
            self.state.removals.retain(|x| t - x.known <= hold);
            let said = self.say(t);
            self.state.chain = digest(&json!([self.state.chain, to_value(&said)?]))?;
            sink(&said);
        }
        Ok(())
    }
    fn say(&self, t: i64) -> Said {
        let subjects = self.rhythms.feeds.iter().map(|(key, feeds)| self.subject(key, feeds, self.policy.tick(t))).collect();
        Said { schema: TICK, at: Time::at(t), subjects, reorganizations: self.reorganizations() }
    }
    fn subject(&self, key: &str, feeds: &BTreeMap<String, Feed>, now: i64) -> SubjectState {
        let clocks = &self.state.feeds[key];
        let states: BTreeMap<String, FeedState> = feeds.iter().map(|(n, f)| (n.clone(), feed_state(f, &clocks[n], now, &self.policy))).collect();
        let working: Vec<(Option<&str>, Option<&str>)> =
            states.iter().filter(|(_, s)| s.works()).map(|(n, _)| (feeds[n].upstream.as_deref(), clocks[n].claims.as_deref())).collect();
        let groups = independent(&working);
        let fails = states.values().any(|s| s.fails());
        let coverage = if !states.is_empty() && states.values().all(|s| s.fails()) {
            Coverage::Dark
        } else if groups < QUORUM {
            Coverage::InsufficientQuorum
        } else if fails {
            Coverage::Degraded
        } else {
            Coverage::Covered
        };
        let network = key.split('|').next().unwrap_or_default();
        SubjectState { subject: key.to_owned(), coverage, contrast: (coverage == Coverage::Dark).then(|| self.contrast(network, now)), groups, feeds: states }
    }
    fn contrast(&self, network: &str, now: i64) -> Contrast {
        let (Some(nodes), Some(clocks)) = (self.rhythms.nodes.get(network), self.state.nodes.get(network)) else { return Contrast::Unknown };
        let (mut moves, mut stands, mut silent, mut open) = (false, vec![], false, false);
        for (name, n) in nodes {
            let c = &clocks[name];
            match (&n.observed, &n.event) {
                (Some(o), _) if now - c.observed > o.limit => silent = true,
                (Some(_), Some(e)) if now - c.event > e.limit => stands.push((n.upstream.as_deref(), c.claims.as_deref())),
                (Some(_), Some(_)) => moves = true,
                _ => open = true,
            }
        }
        if moves {
            Contrast::ChainMoves
        } else if independent(&stands) >= QUORUM {
            Contrast::ChainStands
        } else if silent && stands.is_empty() && !open {
            Contrast::NothingArrives
        } else {
            Contrast::Unknown
        }
    }
    fn reorganizations(&self) -> Vec<Report> {
        let mut by: BTreeMap<(&str, &str), Vec<&Removal>> = BTreeMap::new();
        for x in &self.state.removals {
            for b in &x.blocks {
                by.entry((&x.network, b)).or_default().push(x);
            }
        }
        by.into_iter()
            .map(|((network, block), all)| {
                let groups = independent(&all.iter().map(|x| (x.upstream.as_deref(), x.claims.as_deref())).collect::<Vec<_>>());
                let confirmed = all.iter().any(|x| x.linked) || groups >= QUORUM;
                Report {
                    network: network.to_owned(),
                    block: block.to_owned(),
                    sources: all.iter().map(|x| x.source.clone()).collect::<BTreeSet<_>>().into_iter().collect(),
                    since: Time::at(all.iter().map(|x| x.known).min().unwrap_or(0)),
                    state: if confirmed { "confirmed" } else { "evidence_requested" },
                }
            })
            .collect()
    }
}
fn same_sources(a: &BTreeMap<String, BTreeMap<String, Clocks>>, b: &BTreeMap<String, BTreeMap<String, Clocks>>) -> bool {
    a.len() == b.len() && a.iter().all(|(key, group)| b.get(key).is_some_and(|other| group.keys().eq(other.keys())))
}
fn feed_state(f: &Feed, c: &Clocks, now: i64, p: &Policy) -> FeedState {
    let Some(observed) = &f.observed else { return FeedState::NotJudged };
    if now - c.observed > observed.limit {
        return FeedState::Silent;
    }
    if c.blanks >= p.blanks {
        return FeedState::MissingObservation;
    }
    match &f.event {
        Some(e) if now - c.event > e.limit => FeedState::StaleReport,
        Some(_) if c.idle => FeedState::NoActivity,
        Some(_) => FeedState::Reporting,
        None => FeedState::NotJudged,
    }
}
/// Independent groups behind sources, each with its learned upstream and another one that it names now. A source without a
/// learned upstream does not count, and one that names another joins both, so a claim never adds independence.
fn independent(sources: &[(Option<&str>, Option<&str>)]) -> usize {
    let mut groups: Vec<BTreeSet<&str>> = vec![];
    for (learned, claims) in sources {
        let Some(learned) = learned else { continue };
        let mut mine: BTreeSet<&str> = [*learned].into_iter().chain(*claims).collect();
        groups.retain(|g| {
            let apart = g.is_disjoint(&mine);
            if !apart {
                mine.extend(g);
            }
            apart
        });
        groups.push(mine);
    }
    groups.len()
}
