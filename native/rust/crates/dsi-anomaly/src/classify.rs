//! The deterministic classifier. [`assess`] reads the state and changes nothing.
//!
//! - `at`: the decision time T. Only slots first delivered by T take part.
//! - `known_by`: K, at T or later. With K = T it is the verdict as it was. A
//!   later K recomputes the same decision with the contents as corrected by K.
//!   Delivery faults (silence, delay, a missing answer) are always judged as of
//!   T, because a later backfill does not undo an outage.
//!
//! Order of explanations: chain, shared upstream, provider, model, real change.
//! Each one needs positive evidence. When a rival explanation cannot be ruled
//! out, the verdict is `unknown` (evidence exists but conflicts) or
//! `insufficient_evidence` (something needed is absent), and names the rivals.
use crate::Result;
use crate::calibrate::{Calibration, NetworkCalibration, ProviderCalibration, SubjectCalibration};
use crate::config::Config;
use crate::observation::{Basis, Finality, Status, Time, names, ppm};
use crate::robust::{Estimator, Half, center};
use crate::state::{Content, LIMITS, Mark, Network, Provider, Ref, Reorg, Subject, Valid, slots_until};
use dsi_replay::canonical::digest;
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use std::cell::{Cell, RefCell};
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

names! {
    /// What explains the readings of one subject at one tick.
    Category {
        /// Nothing needs an explanation.
        Quiet = "none",
        /// One provider is at fault.
        ProviderIncident = "provider_incident",
        /// The network itself reorganized, stopped, or stopped finalizing.
        ChainIncident = "chain_incident",
        /// The model that computes the value changed.
        ModelRevision = "model_revision",
        /// Every provider behind one upstream shows the same fault.
        SharedUpstreamFailure = "shared_upstream_failure",
        /// Independent sources agree on an unusual change.
        LegitimateChange = "legitimate_change",
        /// Something that is needed to decide is absent.
        InsufficientEvidence = "insufficient_evidence",
        /// The evidence is there, but it conflicts or fits more than one cause.
        Unknown = "unknown",
    }
}
impl Category {
    /// Whether the classifier withholds an answer.
    #[must_use]
    pub const fn abstains(self) -> bool {
        matches!(self, Self::InsufficientEvidence | Self::Unknown)
    }
    /// Whether it names a cause.
    #[must_use]
    pub const fn attributes(self) -> bool {
        !matches!(self, Self::Quiet) && !self.abstains()
    }
}
use Category::{ChainIncident, InsufficientEvidence, LegitimateChange, ModelRevision, ProviderIncident, Quiet, SharedUpstreamFailure, Unknown};

names! {
    /// How well a named cause is supported.
    Certainty {
        /// More independent evidence than the rule needs.
        High = "high",
        /// As much as the rule needs.
        Limited = "limited",
    }
}
names! {
    /// Where the independent sources went.
    Direction {
        /// Up.
        Up = "up",
        /// Down.
        Down = "down",
    }
}

const fn certain(high: bool) -> Option<Certainty> {
    Some(if high { Certainty::High } else { Certainty::Limited })
}

/// The kinds of fault, the first of which names the cause.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Fault {
    Outage,
    OutagePartial,
    MissingData,
    TimestampError,
    SchemaChange,
    UnitChange,
    IdentityConflict,
    MissingMetadata,
    BlockLag,
    SourceDelay,
    DelayedIndexing,
    ConflictingRevision,
    HistoricalCorrection,
    Incomplete,
    PrecisionChange,
    StaleFeed,
    Diverging,
    DuplicateDelivery,
}
impl Fault {
    const fn name(self) -> &'static str {
        match self {
            Self::Outage => "outage",
            Self::OutagePartial => "outage_partial",
            Self::MissingData => "missing_data",
            Self::TimestampError => "timestamp_error",
            Self::SchemaChange => "schema_change",
            Self::UnitChange => "unit_change",
            Self::IdentityConflict => "identity_conflict",
            Self::MissingMetadata => "missing_metadata",
            Self::BlockLag => "block_lag",
            Self::SourceDelay => "source_delay",
            Self::DelayedIndexing => "delayed_indexing",
            Self::ConflictingRevision => "conflicting_revision",
            Self::HistoricalCorrection => "historical_correction",
            Self::Incomplete => "incomplete",
            Self::PrecisionChange => "precision_change",
            Self::StaleFeed => "stale_feed",
            Self::Diverging => "diverging",
            Self::DuplicateDelivery => "duplicate_delivery",
        }
    }
    /// The record alone cannot say whose fault it is.
    const fn needs_contrast(self) -> bool {
        matches!(self, Self::Outage | Self::OutagePartial | Self::MissingData | Self::BlockLag | Self::SourceDelay | Self::DelayedIndexing)
    }
}

/// A record that a finding rests on.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Evidence {
    /// Its name.
    pub id: String,
    /// Its digest.
    pub digest: String,
    /// What it shows.
    pub role: &'static str,
}
#[derive(Clone, Copy)]
struct Cite<'a>(&'a Ref, &'static str);

/// One explanation.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Finding {
    /// Kind of explanation.
    pub category: Category,
    /// Exact reason. None when nothing needs one.
    pub cause: Option<&'static str>,
    /// The providers at fault.
    pub providers: Vec<String>,
    /// Support of a named cause.
    pub certainty: Option<Certainty>,
    /// Explanations that an abstention could not rule out.
    pub alternatives: Vec<Category>,
    /// At most 32 records.
    pub evidence: Vec<Evidence>,
}

/// What was measured about one provider.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(untagged)]
pub enum Features {
    /// It delivered nothing.
    Absent {
        /// Always false.
        delivered: bool,
    },
    /// Its newest reading.
    Present(Measured),
}
/// The measurements of [`Features::Present`].
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Measured {
    /// `confirmed_by_others`, when an unknown format is harmless.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub format: Option<&'static str>,
    /// Distance from the usual level.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub deviation_ppm: Option<i64>,
    /// Age of the newest reading.
    pub age_ms: i64,
    /// Time since the last delivery.
    pub since_delivery_ms: i64,
    /// Blocks behind the chain.
    pub block_lag: Option<i64>,
    /// Age of the reading when it was collected.
    pub source_delay_ms: i64,
    /// Time from collection until it was known.
    pub index_delay_ms: i64,
    /// Share of the answer that arrived.
    pub complete_ppm: Option<i64>,
    /// Its revision.
    pub revision: i64,
    /// Its schema.
    pub schema: String,
    /// Repeats that count.
    pub repeats: usize,
    /// Readings that can be compared.
    pub readings: usize,
    /// The largest usual move.
    pub limit_ppm: Option<i64>,
}

/// One verdict for one subject at one tick.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Verdict {
    /// `dsi.anomaly-verdict/1`.
    pub schema: &'static str,
    /// `network|subject|metric`.
    pub subject: String,
    /// The decision time.
    pub at: Time,
    /// The contents are as corrected by this moment.
    pub known_by: Time,
    /// Digest of the calibration.
    pub calibration: String,
    /// The main explanation.
    #[serde(flatten)]
    pub finding: Finding,
    /// Where independent sources went, when they agree on a change.
    pub direction: Option<Direction>,
    /// Whether it rests on blocks that are not final.
    pub provisional: bool,
    /// Further explanations.
    pub findings: Vec<Finding>,
    /// What was measured, for each provider.
    pub features: BTreeMap<String, Features>,
    /// The level that sources agree on now.
    pub valid_now: Option<Valid>,
}
impl Verdict {
    /// Names this verdict.
    ///
    /// # Errors
    /// When a number is not a safe integer.
    pub fn digest(&self) -> Result<String> {
        digest(&serde_json::to_value(self).unwrap_or_default())
    }
    /// The main and the further explanations.
    pub fn all(&self) -> impl Iterator<Item = &Finding> {
        std::iter::once(&self.finding).chain(&self.findings)
    }
}

/// The moment of a decision, and what is used for it.
#[derive(Clone, Copy)]
pub struct Moment<'a> {
    /// The decision time T.
    pub at: i64,
    /// Contents are as corrected by this moment.
    pub known_by: i64,
    /// The frozen calibration.
    pub calibration: &'a Calibration,
    /// The settings.
    pub config: &'a Config,
    /// Set when something that this verdict needs is no longer stored.
    pub evicted: &'a Cell<bool>,
}

struct Draft<'a> {
    category: Category,
    cause: Option<&'static str>,
    providers: Vec<&'a str>,
    certainty: Option<Certainty>,
    alternatives: &'static [Category],
    evidence: Vec<Cite<'a>>,
    from_faults: bool,
    direction: Option<Direction>,
}
impl<'a> Draft<'a> {
    fn named(category: Category, cause: &'static str, certainty: Option<Certainty>, evidence: Vec<Cite<'a>>) -> Self {
        Self { category, cause: Some(cause), providers: vec![], certainty, alternatives: &[], evidence, from_faults: false, direction: None }
    }
    fn withheld(category: Category, cause: &'static str, alternatives: &'static [Category], evidence: Vec<Cite<'a>>) -> Self {
        Self { alternatives, ..Self::named(category, cause, None, evidence) }
    }
    fn blaming(self, providers: Vec<&'a str>) -> Self {
        Self { providers, from_faults: true, ..self }
    }
    /// Which explanation comes first.
    fn rank(&self) -> u8 {
        let cause = self.cause.unwrap_or("");
        match self.category {
            ChainIncident => 0,
            _ if cause == "unconfirmed_reorganization" => 1,
            SharedUpstreamFailure => 2,
            _ if self.from_faults => 3,
            ModelRevision => 4,
            _ if cause.starts_with("model_") || cause == "chain_state_conflict" => 4,
            Unknown => 5,
            _ => 6,
        }
    }
    fn finish(self) -> Finding {
        let mut seen = BTreeSet::new();
        let evidence = self.evidence.into_iter().filter(|Cite(r, role)| seen.insert((r.id.as_str(), *role)));
        let evidence = evidence.take(32).map(|Cite(r, role)| Evidence { id: r.id.clone(), digest: r.digest.clone(), role }).collect();
        Finding {
            category: self.category,
            cause: self.cause,
            providers: self.providers.into_iter().map(str::to_owned).collect(),
            certainty: self.certainty,
            alternatives: self.alternatives.to_vec(),
            evidence,
        }
    }
}
const RIVALS: &[Category] = &[ChainIncident, LegitimateChange, ModelRevision, ProviderIncident, SharedUpstreamFailure];

/// A group of sources that are not independent of each other, named by its first upstream.
type Group = Rc<str>;

fn distinct<T: Ord>(xs: impl IntoIterator<Item = T>) -> Vec<T> {
    xs.into_iter().collect::<BTreeSet<_>>().into_iter().collect()
}
/// The value as compared: without the share by which this provider was always off.
fn compared(level: &BigInt, c: &ProviderCalibration) -> BigInt {
    if c.offset_ppm == 0 { level.clone() } else { level * 1_000_000 / (1_000_000 + c.offset_ppm) }
}

/// Decides for one subject.
#[must_use]
pub fn assess(s: &Subject, net: &Network, m: Moment<'_>) -> Verdict {
    let Moment { at: t, known_by: k, calibration, config, .. } = m;
    let finish = |top: Draft<'_>, rest: Vec<Draft<'_>>, features, provisional, valid_now| Verdict {
        schema: "dsi.anomaly-verdict/1",
        subject: s.key.clone(),
        at: Time::at(t),
        known_by: Time::at(k),
        calibration: calibration.digest.clone(),
        direction: top.direction,
        finding: top.finish(),
        provisional,
        findings: rest.into_iter().map(Draft::finish).collect(),
        features,
        valid_now,
    };
    let cal = match calibration.subjects.get(&s.key) {
        Some(c) if c.unit.is_some() && c.protocol.is_some() => c,
        c => {
            let cause = c.map_or("no_calibration", |c| if c.unit.is_some() { "protocol_not_established" } else { "unit_not_established" });
            return finish(Draft::withheld(InsufficientEvidence, cause, RIVALS, newest(s, t, k)), vec![], BTreeMap::new(), false, None);
        }
    };
    let kin = Kinship { s, net, k, calibration, evicted: m.evicted, at: RefCell::default() };
    let family = kin.at(t);
    let heights: Vec<Report<'_>> = cal
        .providers
        .keys()
        .filter_map(|p| {
            let c = height_of(s.providers.get(p)?, t)?;
            let group = family.group(&format!("provider:{p}"))?;
            Some(Report { group: Some(group), number: c.record.block.as_ref()?.number, cite: Cite(&c.cite, "higher_block") })
        })
        .collect();
    let chain = Chain::read(net, calibration.networks.get(&s.network), &kin, heights, m);
    let mut views: Vec<View<'_>> = cal
        .providers
        .iter()
        .map(|(p, c)| View::read(p, s.providers.get(p), Scale { cal, c }, net, &chain, family.group(&format!("provider:{p}")), m))
        .collect();

    let mut findings = chain_findings(&views, &chain);
    let values = Values::of(&views, cal, config.tick_ms);
    let faults = values.faults(&views);
    for (i, change) in faults {
        match change {
            Change::Confirmed => {
                if let Features::Present(f) = &mut views[i].features {
                    f.format = Some("confirmed_by_others");
                }
            }
            Change::Model => views[i].model_only = true,
            Change::Faults(f) => views[i].faults.extend(f),
        }
    }
    // When the chain itself stopped, silence, lag and unchanged values are expected.
    if chain.stalled.is_some() {
        for v in &mut views {
            v.faults.retain(|f| !f.kind.needs_contrast() && f.kind != Fault::StaleFeed && !f.by_block);
        }
    }
    findings.extend(blame(&views, &chain));
    let judged = Judged { views: &views, values: &values, cal };
    findings.extend(judged.changes());
    // Nothing usable, or no scale to judge a change by.
    if findings.is_empty() {
        let usable = judged.usable();
        if usable.is_empty() && !views.iter().any(|v| v.quiet) {
            findings.push(Draft::withheld(InsufficientEvidence, "no_usable_reading", RIVALS, newest(s, t, k)));
        } else if !usable.is_empty() && !usable.iter().any(|v| v.sufficient) {
            findings.push(Draft::withheld(InsufficientEvidence, "insufficient_history", RIVALS, usable.iter().map(|v| v.cite("reading")).collect()));
        }
    }
    findings.sort_by(|a, b| a.rank().cmp(&b.rank()).then_with(|| a.cause.cmp(&b.cause)));
    let valid_now = judged.valid(findings.iter().any(|f| f.category.abstains()));
    let provisional = !findings.is_empty() && judged.usable().iter().any(|v| v.newest.is_some_and(|c| c.finality_at(k) != Finality::Finalized));
    let mut rest = findings.into_iter();
    let top = rest.next().unwrap_or_else(|| Draft {
        cause: None,
        ..Draft::named(Quiet, "", None, views.iter().filter(|v| v.newest.is_some()).map(|v| v.cite("reading")).collect())
    });
    let rest = rest.collect();
    let features = views.iter().map(|v| (v.name.to_owned(), v.features.clone())).collect();
    finish(top, rest, features, provisional, valid_now)
}

/// The newest reading of every provider.
fn newest(s: &Subject, t: i64, k: i64) -> Vec<Cite<'_>> {
    s.providers.values().filter_map(|p| p.slots.get(slots_until(&p.slots, t).checked_sub(1)?)?.at(k)).map(|c| Cite(&c.cite, "reading")).collect()
}
/// The newest block a provider had answered with by `t`.
fn height_of(p: &Provider, t: i64) -> Option<&Content> {
    p.slots[..slots_until(&p.slots, t)].iter().rev().take(4).filter_map(|s| s.at(t)).find(|c| c.record.block.is_some())
}

/// Names of sources that several reports share.
type Names<'a> = Rc<BTreeSet<&'a str>>;

/// Who is independent of whom. It starts from the calibration window. A provider
/// or node that names another upstream than it had is joined to everybody behind
/// either one, so a claim never adds independence.
struct Kinship<'a> {
    s: &'a Subject,
    net: &'a Network,
    k: i64,
    calibration: &'a Calibration,
    evicted: &'a Cell<bool>,
    at: RefCell<BTreeMap<i64, Rc<Family<'a>>>>,
}
struct Family<'a> {
    /// The upstream of each source during calibration.
    groups: BTreeMap<&'a str, &'a str>,
    parent: BTreeMap<&'a str, &'a str>,
    all: BTreeSet<&'a str>,
}
impl<'a> Kinship<'a> {
    fn at(&self, t: i64) -> Rc<Family<'a>> {
        if let Some(f) = self.at.borrow().get(&t) {
            return Rc::clone(f);
        }
        let own = |k: &'a String| k.strip_prefix(self.s.network.as_str())?.strip_prefix('|');
        let from = format!("{}|", self.s.network);
        let calibrated = self.calibration.upstreams.range(from..).map_while(|(k, g)| Some((own(k)?, g.as_deref())));
        let groups: BTreeMap<&str, &str> = calibrated.filter_map(|(k, g)| Some((k, g?))).collect();
        let mut f = Family { all: groups.values().copied().collect(), parent: BTreeMap::new(), groups };
        for (who, group) in f.groups.clone() {
            if let Some(c) = self.claimed(who, t) {
                f.all.insert(c);
                let (a, b) = (f.find(group), f.find(c));
                if a != b {
                    f.parent.insert(a.max(b), a.min(b));
                }
            }
        }
        let f = Rc::new(f);
        self.at.borrow_mut().insert(t, Rc::clone(&f));
        f
    }
    /// The upstream that a source named last by `t`.
    fn claimed(&self, who: &str, t: i64) -> Option<&'a str> {
        if let Some(name) = who.strip_prefix("source:") {
            let s = self.net.sources.get(name)?;
            let c = s.claims.iter().rev().find(|x| x.known <= t);
            if c.is_none() && s.lost[2].is_some() {
                self.evicted.set(true);
            }
            return c?.upstream.as_deref();
        }
        let slots = &self.s.providers.get(who.strip_prefix("provider:")?)?.slots;
        let slot = slots[..slots_until(slots, t)].iter().rev().find(|s| s.at(t).is_some())?;
        slot.at(self.k)?.record.upstream.as_deref()
    }
}
impl<'a> Family<'a> {
    fn find<'b>(&self, mut g: &'b str) -> &'b str
    where
        'a: 'b,
    {
        while let Some(p) = self.parent.get(g) {
            g = p;
        }
        g
    }
    fn group(&self, who: &str) -> Option<Group> {
        self.groups.get(who).map(|g| self.find(g).into())
    }
    /// Every upstream that can be behind this source, with one more that a report names. Empty when nobody knows.
    fn names<'b>(&self, who: &str, also: Option<&'b str>) -> BTreeSet<&'b str>
    where
        'a: 'b,
    {
        let Some(g) = self.groups.get(who).map(|g| self.find(g)) else { return BTreeSet::new() };
        let more = also.map_or(g, |a| self.find(a));
        self.all.iter().copied().chain(also).filter(|x| [g, more].contains(&self.find(x))).collect()
    }
}

/// A height that somebody reported.
#[derive(Clone)]
struct Report<'a> {
    group: Option<Group>,
    number: i64,
    cite: Cite<'a>,
}
fn groups_of(xs: &[Report<'_>]) -> BTreeSet<Group> {
    xs.iter().filter_map(|x| x.group.clone()).collect()
}
struct FinalityStall<'a> {
    groups: usize,
    /// Only one lineage reports finality at all.
    alone: bool,
    /// Enough updates in the calibration window.
    sure: bool,
    evidence: Vec<Cite<'a>>,
}
/// Heads, stalls, finality and reorganizations as known. Two reports count twice only with two upstreams.
struct Chain<'a> {
    net: &'a Network,
    family: Rc<Family<'a>>,
    heights: Vec<Report<'a>>,
    floor: i64,
    evicted: &'a Cell<bool>,
    head: Option<Report<'a>>,
    advancing: Vec<Report<'a>>,
    stalled: Option<(usize, Vec<Cite<'a>>)>,
    finality: Option<FinalityStall<'a>>,
    conflict: Option<Vec<Cite<'a>>>,
    /// Recent ones.
    reorgs: Vec<&'a Reorg>,
    finalized: Vec<&'a Mark>,
    /// Blocks that are proven to be removed.
    gone: BTreeSet<&'a str>,
}
impl<'a> Chain<'a> {
    fn last(&self, name: &str, which: usize, t: i64) -> Option<&'a Mark> {
        let s = self.net.sources.get(name)?;
        let list = if which == 0 { &s.head } else { &s.finalized };
        let x = list.iter().rev().find(|y| y.known <= t);
        if x.is_none() && s.lost[which].is_some() {
            self.evicted.set(true);
        }
        x
    }
    /// The greatest height that a second independent source is near to. One source alone is believed only when it is the only one.
    fn head_at(&self, t: i64) -> Option<Report<'a>> {
        let mut heads: Vec<Report<'a>> = self
            .net
            .sources
            .keys()
            .filter_map(|s| {
                let h = self.last(s, 0, t)?;
                Some(Report { group: self.family.group(&format!("source:{s}")), number: h.number, cite: Cite(&h.cite, "chain_head") })
            })
            .collect();
        heads.sort_by_key(|h| std::cmp::Reverse(h.number));
        let near = |h: &&Report<'a>| {
            let mut others = heads.iter().chain(&self.heights).filter(|x| x.group.is_some() && x.group != h.group).peekable();
            others.peek().is_none() || others.any(|x| x.number >= h.number - self.floor)
        };
        heads.iter().find(near).cloned()
    }
    fn read(net: &'a Network, cal: Option<&NetworkCalibration>, kin: &Kinship<'a>, heights: Vec<Report<'a>>, m: Moment<'a>) -> Self {
        let (t, k) = (m.at, m.known_by);
        let mut out = Self {
            net,
            family: kin.at(t),
            heights,
            floor: m.config.lag_floor_blocks,
            evicted: m.evicted,
            head: None,
            advancing: vec![],
            stalled: None,
            finality: None,
            conflict: None,
            reorgs: vec![],
            finalized: net.sources.values().flat_map(|s| &s.finalized).filter(|x| x.known <= k).collect(),
            gone: BTreeSet::new(),
        };
        out.head = out.head_at(t);
        out.stops(cal, m);
        out.removed(kin, t, k, m.config.hold());
        out
    }

    /// Halts and finality stalls.
    fn stops(&mut self, cal: Option<&NetworkCalibration>, m: Moment<'_>) {
        let t = m.at;
        let (mut stalled, mut late, mut judged) = (vec![], vec![], BTreeSet::new());
        let polled = |x: &Mark| x.seen.iter().rev().find(|s| **s <= t).copied();
        let limits = cal.and_then(|c| Some((c, c.stall_ms?)));
        for name in self.net.sources.keys() {
            let group = self.family.group(&format!("source:{name}"));
            let (h, f) = (self.last(name, 0, t), self.last(name, 1, t));
            let Some((cal, stall_ms)) = limits else { continue };
            let asked = |x: Option<&'a Mark>| x.and_then(|x| Some((x, polled(x).filter(|p| t - p <= stall_ms)?)));
            let (Some(group), Some((h, _))) = (group, asked(h)) else { continue };
            let row = Report { group: Some(Rc::clone(&group)), number: h.top, cite: Cite(&h.cite, "chain_head") };
            if t - h.rise > stall_ms {
                stalled.push(row)
            } else {
                self.advancing.push(row)
            }
            // Finality stalls when old marks are still reported. No report at all says nothing about it. It stalls when the
            // mark stays while the chain makes enough blocks for the missing updates, or when it falls ever further behind.
            let (Some((f, asked)), Some(rhythm)) = (asked(f), &cal.finality) else { continue };
            // Judged at the last moment that the mark was reported. What the head did after that says nothing about a mark that nobody asked for.
            let source = &self.net.sources[name];
            let top_at = |t: i64| source.head.iter().rev().find(|y| y.known <= t).map(|y| y.top);
            let top = top_at(asked).unwrap_or(h.top);
            let then = top_at(f.rise).unwrap_or(if source.lost[0].is_none() { h.top } else { -1 });
            let waited = Half::whole(asked - f.rise) > rhythm.wait_ms;
            let made_enough = Half::whole(top - then) >= rhythm.step_blocks.times(m.config.finality_missed);
            judged.insert(Rc::clone(&group));
            if (waited && made_enough) || Half::whole(top - f.top) > rhythm.lag {
                late.push((group, [Cite(&h.cite, "chain_head"), Cite(&f.cite, "finalized_mark")]));
            }
        }
        let groups = groups_of(&stalled).len();
        if groups >= 2 && self.advancing.is_empty() {
            let top = stalled.iter().map(|x| x.number).max().unwrap_or(0);
            let beyond: Vec<_> = self.heights.iter().filter(|x| x.number > top + self.floor).map(|x| x.cite).collect();
            let evidence = stalled.iter().map(|x| x.cite);
            if beyond.is_empty() {
                self.stalled = Some((groups, evidence.collect()));
            } else {
                self.conflict = Some(evidence.chain(beyond).collect());
            }
        }
        // One lineage alone may be the reason itself. When another one reports ordinary finality there is nothing to say,
        // and when there is no other one, that is what is missing.
        let groups = distinct(late.iter().map(|(g, _)| g)).len();
        let alone = groups == 1 && judged.len() == 1;
        if groups >= 2 || alone {
            let sure = cal.and_then(|c| c.finality.as_ref()).is_some_and(|f| f.sure);
            self.finality = Some(FinalityStall { groups, alone, sure, evidence: late.into_iter().flat_map(|(_, e)| e).collect() });
        }
    }

    /// Confirmed for each removed block, never for each event: two reports that name different blocks do not confirm each
    /// other. A confirmed orphan stays unusable for good.
    fn removed(&mut self, kin: &Kinship<'a>, t: i64, k: i64, hold: i64) {
        let mut by: BTreeMap<&str, (bool, Vec<Names<'_>>)> = BTreeMap::new();
        for r in &self.net.reorgs {
            if r.known > k || r.eff > t {
                continue;
            }
            if t - r.eff <= hold {
                self.reorgs.push(r);
            }
            let names = Rc::new(kin.at(r.known).names(&format!("source:{}", r.source), r.upstream.as_deref()));
            for h in &r.orphaned {
                let x = by.entry(h).or_default();
                x.0 |= r.basis == Basis::Linked;
                if !names.is_empty() {
                    x.1.push(Rc::clone(&names));
                }
            }
        }
        let confirmed = |reports: &[Names<'_>]| reports.iter().enumerate().any(|(i, a)| reports[i + 1..].iter().any(|b| a.is_disjoint(b)));
        self.gone = by.into_iter().filter(|(_, (linked, reports))| *linked || confirmed(reports)).map(|(h, _)| h).collect();
    }
    fn is_gone(&self, c: &Content) -> bool {
        c.record.block.as_ref().is_some_and(|b| self.gone.contains(b.hash.as_str()))
    }
}

fn chain_findings<'a>(views: &[View<'a>], chain: &Chain<'a>) -> Vec<Draft<'a>> {
    let mut findings = vec![];
    let orphaned: Vec<&Content> = views.iter().flat_map(|v| v.orphaned.iter().copied()).collect();
    let proven: Vec<&Content> = orphaned.iter().copied().filter(|c| chain.is_gone(c)).collect();
    let sure = !proven.is_empty();
    let touched = if sure { proven } else { orphaned };
    if !touched.is_empty() {
        let hashes: BTreeSet<&str> = touched.iter().filter_map(|c| c.record.block.as_ref()).map(|b| b.hash.as_str()).collect();
        let reports: Vec<&Reorg> = chain.reorgs.iter().copied().filter(|x| x.orphaned.iter().any(|h| hashes.contains(h.as_str()))).collect();
        let role = |x: &Reorg| if x.basis == Basis::Linked { "linked_reorganization" } else { "reported_reorganization" };
        let mut evidence: Vec<Cite<'_>> = reports.iter().take(8).map(|x| Cite(&x.cite, role(x))).collect();
        evidence.extend(touched.iter().take(8).map(|c| Cite(&c.cite, "orphaned_reading")));
        if sure {
            let broke = chain.finalized.iter().find(|f| chain.gone.contains(f.hash.as_str()) && reports.iter().any(|x| x.orphaned.contains(&f.hash)));
            evidence.extend(broke.map(|f| Cite(&f.cite, "finalized_mark")));
            let cause = if broke.is_some() { "finalized_block_replaced" } else { "reorganization" };
            findings.push(Draft::named(ChainIncident, cause, certain(reports.iter().any(|x| x.basis == Basis::Linked)), evidence));
        } else {
            findings.push(Draft::withheld(InsufficientEvidence, "unconfirmed_reorganization", &[ChainIncident, ProviderIncident], evidence));
        }
    }
    if let Some((groups, evidence)) = &chain.stalled {
        findings.push(Draft::named(ChainIncident, "chain_halt", certain(*groups > 2), evidence.clone()));
    } else if let Some(f) = &chain.finality {
        let evidence = f.evidence.clone();
        findings.push(if !f.sure {
            Draft::withheld(InsufficientEvidence, "finality_rhythm_not_established", &[ChainIncident], evidence)
        } else if f.alone {
            Draft::withheld(InsufficientEvidence, "finality_seen_by_one_source", &[ChainIncident, ProviderIncident], evidence)
        } else {
            Draft::named(ChainIncident, "finality_stall", certain(f.groups > 2), evidence)
        });
    }
    if let Some(evidence) = &chain.conflict {
        findings.push(Draft::withheld(Unknown, "chain_state_conflict", &[ChainIncident, ProviderIncident], evidence.clone()));
    }
    findings
}

struct Found<'a> {
    kind: Fault,
    /// It rests on the time of the block, which a stopped chain explains.
    by_block: bool,
    evidence: Vec<Cite<'a>>,
}
#[derive(Clone, Copy)]
struct Reading<'a> {
    content: &'a Content,
    level: &'a BigInt,
    eff: i64,
}
#[derive(Clone, Copy)]
struct Scale<'a> {
    cal: &'a SubjectCalibration,
    c: &'a ProviderCalibration,
}
/// What one provider shows.
struct View<'a> {
    name: &'a str,
    c: &'a ProviderCalibration,
    group: Option<Group>,
    faults: Vec<Found<'a>>,
    /// Faults of the format. Independent sources can show that they are harmless.
    format: Vec<Found<'a>>,
    orphaned: Vec<&'a Content>,
    usable: bool,
    sufficient: bool,
    quiet: bool,
    /// Direction of an unusual move.
    moved: i64,
    model_changed: bool,
    model_only: bool,
    /// The old and the new model answered for one time.
    overlap: bool,
    /// The step between the models is the one that the overlap shows.
    explained: bool,
    /// Newest first.
    readings: Vec<Reading<'a>>,
    model_evidence: Vec<Cite<'a>>,
    frozen: bool,
    newest: Option<&'a Content>,
    eff: i64,
    /// The level of a reading in an unknown format.
    raw: Option<&'a BigInt>,
    features: Features,
}

impl<'a> View<'a> {
    fn cite(&self, role: &'static str) -> Cite<'a> {
        static NOBODY: Ref = Ref { id: String::new(), digest: String::new() };
        Cite(self.newest.map_or(&NOBODY, |c| &c.cite), role)
    }
    fn fault(&mut self, kind: Fault, evidence: Vec<Cite<'a>>) {
        self.faults.push(Found { kind, by_block: false, evidence });
    }

    fn read(name: &'a str, p: Option<&'a Provider>, scale: Scale<'a>, net: &'a Network, chain: &Chain<'a>, group: Option<Group>, m: Moment<'a>) -> Self {
        let Scale { cal, c } = scale;
        let (t, k, config, hold) = (m.at, m.known_by, m.config, m.config.hold());
        let mut v = Self {
            name,
            c,
            group,
            faults: vec![],
            format: vec![],
            orphaned: vec![],
            usable: false,
            sufficient: c.sufficient,
            quiet: false,
            moved: 0,
            model_changed: false,
            model_only: false,
            overlap: false,
            explained: false,
            readings: vec![],
            model_evidence: vec![],
            frozen: false,
            newest: None,
            eff: 0,
            raw: None,
            features: Features::Absent { delivered: false },
        };
        let known_schema = |x: &Content| c.schemas.is_empty() || c.schemas.contains(&x.record.schema_revision);
        let valued = |x: &Content| x.level.is_some() && Some(&x.record.unit) == cal.unit.as_ref() && known_schema(x) && !chain.is_gone(x);
        let slots = p.map_or_else(Vec::new, |p| scan(p, t, k, config.window(), hold, m.evicted, valued));
        let (Some(p), Some(top)) = (p, slots.first().copied()) else {
            v.fault(Fault::Outage, chain.head.iter().map(|h| h.cite).collect());
            return v;
        };
        let asides = p.repeats.iter().chain(&p.suspects).map(|x| x.known).filter(|x| *x <= t);
        let arrived = slots.iter().map(|x| x.first.known()).chain(asides).max().unwrap_or(t);
        let silent = c.silence_ms.is_some_and(|s| t - arrived > s);
        if silent {
            let other = net.deliveries.get(name).and_then(|d| d.iter().rev().find(|x| **x <= t)).copied().unwrap_or(0);
            let kind = if t - other <= c.silence_ms.unwrap_or(0) { Fault::OutagePartial } else { Fault::Outage };
            v.fault(kind, std::iter::once(Cite(&top.first.cite, "last_delivery")).chain(chain.head.iter().map(|h| h.cite)).collect());
        }
        let recent = |known: i64| known <= t && t - known <= hold;
        v.newest = Some(top.now);
        v.eff = top.eff;
        let failed: Vec<Cite<'_>> = slots
            .iter()
            .take(2)
            .filter(|x| matches!(x.first.record.status, Status::Missing | Status::Unavailable))
            .map(|x| Cite(&x.first.cite, "failed_reading"))
            .collect();
        if failed.len() == 2 {
            v.fault(Fault::MissingData, failed);
        }
        // A good reading afterwards ends it.
        let late: Vec<_> = p.suspects.iter().filter(|x| recent(x.known) && x.known > top.first.known()).map(|x| Cite(&x.cite, "impossible_time")).collect();
        if !late.is_empty() {
            v.fault(Fault::TimestampError, late[late.len().saturating_sub(4)..].to_vec());
        }
        v.metadata(top, &slots, cal);
        let lag = v.delays(top, arrived, silent, chain);
        for x in p.conflicts.iter().filter(|x| recent(x.known)).rev().take(2).collect::<Vec<_>>().into_iter().rev() {
            v.fault(Fault::ConflictingRevision, vec![Cite(&x.first, "first_answer"), Cite(&x.second, "second_answer")]);
        }
        if top.now.complete_ppm.zip(c.complete_ppm).is_some_and(|(is, usual)| is < usual) {
            v.fault(Fault::Incomplete, vec![Cite(&top.now.cite, "partial_reading")]);
        }
        // Coarser rounding matters only when one rounding step could look like a disagreement.
        if let (Some(usual), Some(level)) = (c.decimals, &top.now.level)
            && top.now.record.decimals < usual
        {
            let step = BigInt::from(10).pow(u32::try_from(18 - top.now.record.decimals).unwrap_or(0));
            if 2 * ppm(&(level + step), level, &cal.least_base).abs() > cal.divergence_ppm.unwrap_or(0) {
                v.fault(Fault::PrecisionChange, vec![Cite(&top.now.cite, "other_precision")]);
            }
        }
        // Asked again while the chain had no newer block, a provider can only repeat itself. That is not a duplicate.
        let idle = |x: &crate::state::Aside| {
            x.height.is_some_and(|h| x.known - x.first >= config.tick_ms && chain.head_at(x.known).is_some_and(|top| top.number <= h))
        };
        let repeats: Vec<_> = p.repeats.iter().filter(|x| recent(x.known) && !idle(x)).collect();
        if i64::try_from(repeats.len()).is_ok_and(|n| n >= config.repeat_limit + c.repeats) {
            v.fault(Fault::DuplicateDelivery, repeats[repeats.len().saturating_sub(4)..].iter().map(|x| Cite(&x.cite, "repeat")).collect());
        }
        let overlaps = v.corrections(&slots, cal, chain, t, k, hold);
        let old: Vec<_> = p.outside.iter().filter(|x| recent(x.known)).map(|x| Cite(&x.cite, "correction_older_than_history")).collect();
        if !old.is_empty() {
            v.fault(Fault::HistoricalCorrection, old[old.len().saturating_sub(4)..].to_vec());
        }
        v.readings =
            slots.iter().filter(|x| valued(x.now)).filter_map(|x| Some(Reading { content: x.now, level: x.now.level.as_ref()?, eff: x.eff })).collect();
        let deviation_ppm = v.level(&slots, &overlaps, cal, config, k);
        v.quiet = top.first.record.status == Status::NoActivity;
        if !v.format.is_empty() {
            v.usable = false;
            v.newest = Some(top.now);
            v.eff = top.eff;
            v.raw = top.now.level.as_ref().filter(|_| Some(&top.now.record.unit) == cal.unit.as_ref());
        }
        v.features = Features::Present(Measured {
            format: None,
            deviation_ppm,
            age_ms: t - top.eff,
            since_delivery_ms: t - arrived,
            block_lag: lag,
            source_delay_ms: top.first.record.collected_at.ms - top.eff,
            index_delay_ms: top.first.known() - top.first.record.collected_at.ms,
            complete_ppm: top.now.complete_ppm,
            revision: top.now.record.revision,
            schema: top.now.record.schema_revision.clone(),
            repeats: repeats.len(),
            readings: v.readings.len(),
            limit_ppm: c.move_ppm,
        });
        v
    }

    /// Clock, schema, unit, protocol and model of the newest reading.
    fn metadata(&mut self, top: Seen<'a>, slots: &[Seen<'a>], cal: &SubjectCalibration) {
        let (c, now) = (self.c, top.now);
        let said = |role| vec![Cite(&now.cite, role)];
        if let (Some(b), Some(skew)) = (&now.record.block, c.block_skew_ms)
            && (top.eff - b.time.ms).abs() > skew
        {
            self.faults.push(Found { kind: Fault::TimestampError, by_block: true, evidence: said("time_disagrees_with_block") });
        }
        if !c.schemas.is_empty() && !c.schemas.contains(&now.record.schema_revision) {
            let known = slots.iter().find(|x| c.schemas.contains(&x.now.record.schema_revision)).map(|x| Cite(&x.now.cite, "known_schema"));
            self.format.push(Found { kind: Fault::SchemaChange, by_block: false, evidence: said("unknown_schema").into_iter().chain(known).collect() });
        }
        if Some(&now.record.unit) != cal.unit.as_ref() {
            self.fault(Fault::UnitChange, said("other_unit"));
        }
        if now.record.protocol.is_none() {
            self.fault(Fault::MissingMetadata, said("protocol_missing"));
        } else if now.record.protocol != cal.protocol {
            self.fault(Fault::IdentityConflict, said("other_protocol"));
        }
        if now.level.is_some() && now.record.model_revision.is_none() && !c.models.is_empty() {
            self.fault(Fault::MissingMetadata, said("model_missing"));
        }
    }

    /// Returns how far behind the chain it was when it last answered, not how far behind the answer is by now.
    fn delays(&mut self, top: Seen<'a>, arrived: i64, silent: bool, chain: &Chain<'a>) -> Option<i64> {
        let c = self.c;
        let seen = chain.head_at(arrived);
        let lag = top.now.record.block.as_ref().zip(seen.as_ref()).map(|(b, seen)| (seen.number - b.number).max(0));
        let source = top.first.record.collected_at.ms - top.eff;
        let index = top.first.known() - top.first.record.collected_at.ms;
        if silent {
            return lag;
        }
        let above = |x: i64, limit: Option<i64>| limit.is_some_and(|l| x > l);
        if let (Some(behind), Some(seen)) = (lag, seen)
            && above(behind, c.block_lag)
            && !above(index, c.index_delay_ms)
        {
            self.fault(Fault::BlockLag, vec![Cite(&top.now.cite, "behind_head"), seen.cite]);
        }
        if above(source, c.source_delay_ms) && lag != Some(0) && !self.faults.iter().any(|f| f.kind == Fault::TimestampError) {
            self.fault(Fault::SourceDelay, vec![Cite(&top.first.cite, "old_when_read")]);
        }
        if above(index, c.index_delay_ms) {
            self.fault(Fault::DelayedIndexing, vec![Cite(&top.first.cite, "late_after_collection")]);
        }
        lag
    }

    /// Corrections known by `t`, and what they changed. Returns the steps between two models for one time.
    fn corrections(&mut self, slots: &[Seen<'a>], cal: &SubjectCalibration, chain: &Chain<'a>, t: i64, k: i64, hold: i64) -> Vec<i64> {
        let mut overlaps = vec![];
        for x in slots {
            let mut revs: Vec<&Content> = x.revs.iter().filter(|c| c.known() <= t).collect();
            revs.sort_by_key(|c| c.record.revision);
            for pair in revs.windows(2) {
                let [old, new] = [pair[0], pair[1]];
                let (Some(was), Some(is), Some(limit)) = (&old.level, &new.level, self.c.move_ppm) else { continue };
                // An older revision that arrives late corrects nothing.
                if chain.is_gone(old) || new.known() <= old.known() || new.known() < t - hold {
                    continue;
                }
                let step = ppm(is, was, &cal.least_base);
                if step.abs() <= limit {
                    continue;
                }
                if old.record.model_revision == new.record.model_revision {
                    self.fault(Fault::HistoricalCorrection, vec![Cite(&old.cite, "first_value"), Cite(&new.cite, "corrected_value")]);
                } else {
                    self.overlap = true;
                    overlaps.push(step);
                    self.model_evidence.extend([Cite(&old.cite, "same_time_old_model"), Cite(&new.cite, "same_time_new_model")]);
                }
            }
            let removed = |c: &&Content| c.record.block.as_ref().is_some_and(|b| chain.reorgs.iter().any(|r| r.orphaned.contains(&b.hash)));
            self.orphaned.extend(x.revs.iter().filter(|c| c.known() <= k).filter(removed));
        }
        overlaps
    }

    /// The newest comparable reading against the ones before it. Returns the distance from the usual level.
    fn level(&mut self, slots: &[Seen<'a>], overlaps: &[i64], cal: &SubjectCalibration, config: &Config, k: i64) -> Option<i64> {
        let lead = *self.readings.first()?;
        let c = self.c;
        let models: Vec<_> = self.readings.iter().map(|r| r.content.record.model_revision.as_deref()).collect();
        let change = models.iter().position(|m| *m != models[0]);
        self.newest = Some(lead.content);
        self.eff = lead.eff;
        self.usable = true;
        // A missing label is missing metadata, not a new model.
        if let Some(model) = models[0] {
            let mut others = slots.iter().flat_map(|x| x.revs).filter(|r| r.known() <= k).filter_map(|r| r.record.model_revision.as_deref());
            let calibrated = c.models.is_empty() || c.models.iter().any(|m| m == model); // no calibration for this model yet
            self.model_changed = change.is_some() || others.any(|m| m != model) || !calibrated;
        }
        if let Some(i) = change {
            self.model_evidence.insert(0, Cite(&self.readings[i].content.cite, "last_old_model"));
        }
        let levels = |of: &[Reading<'_>]| of.iter().rev().map(|r| r.level.clone()).collect::<Vec<_>>();
        let mut deviation = None;
        match (center(&levels(&self.readings[1..]), config.estimator), c.move_ppm) {
            (Some(usual), Some(limit)) if self.readings.len() > config.window() => {
                let d = ppm(lead.level, &usual, &cal.least_base);
                deviation = Some(d);
                self.moved = if d.abs() > limit { d.signum() } else { 0 };
            }
            _ => self.sufficient = false,
        }
        // The step from the old model's readings to the new one's has to be the step that both models show for one time.
        self.explained = self.overlap
            && match change {
                None => self.moved == 0,
                Some(i) => {
                    let middle = |of| center(&levels(of), Estimator::Mad).unwrap_or_default();
                    let step = ppm(&middle(&self.readings[..i]), &middle(&self.readings[i..]), &cal.least_base);
                    c.move_ppm.is_some_and(|limit| overlaps.iter().any(|o| (step - o).abs() <= limit))
                }
            };
        self.frozen = usize::try_from(config.frozen).is_ok_and(|n| self.readings.len() >= n && self.readings[..n].iter().all(|r| r.level == lead.level));
        deviation
    }
}

/// One slot as a read sees it.
#[derive(Clone, Copy)]
struct Seen<'a> {
    eff: i64,
    revs: &'a [Content],
    /// As known at the decision time.
    first: &'a Content,
    /// As corrected later.
    now: &'a Content,
}
/// Newest first. Times without a usable value do not use up the window, so the earlier level survives a quiet spell or a fault.
fn scan<'a>(p: &'a Provider, t: i64, k: i64, window: usize, hold: i64, evicted: &Cell<bool>, valued: impl Fn(&Content) -> bool) -> Vec<Seen<'a>> {
    let mut out = vec![];
    let mut values = 0;
    let mut left = slots_until(&p.slots, t);
    for s in p.slots[..left].iter().rev().take(LIMITS.scan) {
        if values > window {
            break;
        }
        left -= 1;
        if let (Some(first), Some(now)) = (s.at(t), s.at(k)) {
            values += usize::from(valued(now));
            out.push(Seen { eff: s.eff, revs: &s.revs, first, now });
        }
    }
    let ran_out = left == 0 && values <= window && p.lost.slots.is_some();
    if ran_out || p.lost.sides.is_some_and(|l| l >= t - hold) {
        evicted.set(true);
    }
    out
}

/// The largest agreeing set of independent groups around one time.
#[derive(Clone, Default)]
struct Agreement {
    center: Option<BigInt>,
    /// Indices of the views that agree with it, and of those that do not.
    with: Vec<usize>,
    apart: Vec<usize>,
    split: bool,
    /// The reading of each view that was compared.
    used: BTreeMap<usize, usize>,
    groups: usize,
}
enum Change<'a> {
    Confirmed,
    Model,
    Faults(Vec<Found<'a>>),
}
/// Readings compared at one common time, so a source that reads less often is not blamed for what happened since its last reading.
struct Values<'a> {
    cal: &'a SubjectCalibration,
    /// Tick length.
    tick_ms: i64,
    /// Indices of the views that can be compared.
    usable: Vec<usize>,
    rows: Vec<Row<'a>>,
    now: Agreement,
    before: Agreement,
    /// The newest time is one that two groups share.
    current: bool,
}
/// The part of a view that a comparison needs.
struct Row<'a> {
    name: &'a str,
    group: Option<Group>,
    sufficient: bool,
    model_changed: bool,
    readings: Vec<(i64, BigInt)>,
}
impl<'a> Values<'a> {
    fn of(views: &[View<'a>], cal: &'a SubjectCalibration, tick_ms: i64) -> Self {
        let rows = views.iter().map(|v| Row {
            name: v.name,
            group: v.group.clone(),
            sufficient: v.c.sufficient,
            model_changed: v.model_changed,
            readings: if v.usable { v.readings.iter().map(|r| (r.eff, compared(r.level, v.c))).collect() } else { vec![] },
        });
        let usable = views.iter().enumerate().filter(|(_, v)| v.usable && v.faults.is_empty()).map(|(i, _)| i).collect();
        let mut out = Self { cal, tick_ms, usable, rows: rows.collect(), now: Agreement::default(), before: Agreement::default(), current: false };
        let mut times = distinct(out.usable.iter().flat_map(|i| out.rows[*i].readings.iter().map(|r| r.0)));
        times.reverse();
        let mut shared = times.iter().map(|t| (*t, out.at(*t))).filter(|(_, a)| a.groups >= 2);
        if let Some((t, now)) = shared.next() {
            // Half a tick is not always whole, so both sides are doubled.
            let before = shared.find(|(b, _)| 2 * (t - b) > tick_ms).map(|(_, a)| a);
            out.current = 2 * (times[0] - t) <= tick_ms;
            (out.now, out.before) = (now, before.unwrap_or_else(|| out.at(-1)));
        } else {
            drop(shared);
            (out.now, out.before) = (out.at(times.first().copied().unwrap_or(0)), out.at(-1));
        }
        out
    }
    fn near(&self, a: &BigInt, b: &BigInt) -> bool {
        self.cal.divergence_ppm.is_some_and(|most| ppm(a, b, &self.cal.least_base).abs() <= most)
    }
    /// It needs two groups and more than half of those that read near `t`. Only providers with enough calibration count as a
    /// group. A provider with a new model measures something else, so it has no vote where two others can decide.
    fn at(&self, t: i64) -> Agreement {
        let mut rows: Vec<(usize, &BigInt)> = vec![];
        let mut used = BTreeMap::new();
        for &i in &self.usable {
            let nearest = self.rows[i].readings.iter().enumerate().filter(|(_, r)| 2 * (r.0 - t).abs() <= self.tick_ms).min_by_key(|(_, r)| (r.0 - t).abs());
            if let Some((j, r)) = nearest {
                rows.push((i, &r.1));
                used.insert(i, j);
            }
        }
        let count = |rows: &[&(usize, &BigInt)]| {
            let independent = |(i, _): &&&(usize, &BigInt)| self.rows[*i].sufficient;
            rows.iter().filter(independent).filter_map(|(i, _)| self.rows[*i].group.clone()).collect::<BTreeSet<_>>().len()
        };
        let voters: Vec<_> = rows.iter().filter(|(i, _)| !self.rows[*i].model_changed).collect();
        let all_vote = count(&voters) < 2;
        let groups_in = |rows: &[&(usize, &BigInt)]| {
            let voting: Vec<_> = rows.iter().copied().filter(|(i, _)| all_vote || !self.rows[*i].model_changed).collect();
            count(&voting)
        };
        let groups = groups_in(&rows.iter().collect::<Vec<_>>());
        let none = Agreement { used, groups, ..Agreement::default() };
        if self.cal.divergence_ppm.is_none() || rows.is_empty() {
            return none;
        }
        let mut order: Vec<_> = rows.iter().collect();
        order.sort_by(|a, b| a.1.cmp(b.1).then_with(|| self.rows[a.0].name.cmp(self.rows[b.0].name)));
        let mut best: Option<&BigInt> = None;
        let (mut size, mut rival) = (0, false);
        for &(_, c) in order {
            let n = groups_in(&rows.iter().filter(|(_, x)| self.near(x, c)).collect::<Vec<_>>());
            if n > size {
                (size, rival, best) = (n, false, Some(c));
            } else if n == size && best.is_some_and(|b| !self.near(c, b)) {
                rival = true;
            }
        }
        match best {
            Some(c) if size >= 2 && size * 2 > groups && !rival => {
                let (with, apart): (Vec<_>, Vec<_>) = rows.iter().partition(|(_, x)| self.near(x, c));
                let views = |rows: Vec<(usize, &BigInt)>| rows.into_iter().map(|(i, _)| i).collect();
                Agreement { center: Some(c.clone()), with: views(with), apart: views(apart), ..none }
            }
            _ => {
                let differ = |a: &(usize, &BigInt), b: &(usize, &BigInt)| self.rows[a.0].group != self.rows[b.0].group && !self.near(a.1, b.1);
                Agreement { split: rows.iter().any(|a| rows.iter().any(|b| differ(a, b))), ..none }
            }
        }
    }
    /// What the comparison says about single providers.
    fn faults(&self, views: &[View<'a>]) -> Vec<(usize, Change<'a>)> {
        let mut out = vec![];
        // An unknown format is harmless while independent sources confirm the value. It never confirms anything itself.
        for (i, v) in views.iter().enumerate().filter(|(_, v)| !v.format.is_empty()) {
            let there = self.at(v.eff);
            let confirmed = v.raw.zip(there.center.as_ref()).is_some_and(|(raw, c)| self.near(&compared(raw, v.c), c));
            let faults = v.format.iter().map(|f| Found { kind: f.kind, by_block: false, evidence: f.evidence.clone() });
            out.push((i, if confirmed { Change::Confirmed } else { Change::Faults(faults.collect()) }));
        }
        for &i in &self.usable {
            let v = &views[i];
            let [a, b, ..] = v.readings.as_slice() else { continue };
            let there = self.at(a.eff);
            // One reading apart may only be a different read time.
            if !there.apart.contains(&i) || !self.at(b.eff).apart.contains(&i) {
                continue;
            }
            if v.model_changed {
                out.push((i, Change::Model));
                continue;
            }
            let agreeing = there.with.iter().map(|w| Cite(&views[*w].readings[there.used[w]].content.cite, "agreeing_source"));
            let kind = if v.frozen { Fault::StaleFeed } else { Fault::Diverging };
            out.push((i, Change::Faults(vec![Found { kind, by_block: false, evidence: std::iter::once(v.cite("outlier")).chain(agreeing).collect() }])));
        }
        out
    }
}

/// The views after every fault is known.
struct Judged<'v, 'a> {
    views: &'v [View<'a>],
    values: &'v Values<'a>,
    cal: &'a SubjectCalibration,
}
impl<'v, 'a> Judged<'v, 'a> {
    /// Those that could be compared, also when the comparison showed a fault.
    fn usable(&self) -> Vec<&'v View<'a>> {
        self.values.usable.iter().map(|i| &self.views[*i]).collect()
    }
    /// Model revisions, real changes and conflicts.
    fn changes(&self) -> Vec<Draft<'a>> {
        let mut findings = vec![];
        let usable = self.usable();
        let groups = |vs: &[&View<'a>]| vs.iter().filter_map(|v| v.group.clone()).collect::<BTreeSet<_>>().len();
        let cites = |vs: &[&View<'a>], role| vs.iter().map(|v| v.cite(role)).collect::<Vec<_>>();
        let now = &self.values.now;
        let well = |v: &&View<'a>| v.faults.is_empty();
        let agreed: Vec<&View<'a>> =
            if now.center.is_some() { now.with.iter().map(|i| &self.views[*i]).filter(well).collect() } else { usable.iter().copied().filter(well).collect() };
        let (still, moved): (Vec<_>, Vec<_>) = agreed.into_iter().filter(|v| !v.model_changed).partition(|v| v.moved == 0);
        let revised: Vec<_> = usable.iter().copied().filter(well).filter(|v| v.model_changed && (v.moved != 0 || v.model_only || v.overlap)).collect();
        if !revised.is_empty() {
            let shown = revised.iter().flat_map(|v| std::iter::once(v.cite("new_model")).chain(v.model_evidence.iter().copied()));
            let evidence = shown.chain(still.iter().chain(&moved).map(|v| v.cite("unchanged_model"))).collect();
            let contrast = still.iter().any(|v| v.group.is_some());
            findings.push(if !moved.is_empty() && still.is_empty() {
                Draft::withheld(Unknown, "model_and_level_changed", &[LegitimateChange, ModelRevision], evidence)
            } else if contrast || revised.iter().all(|v| v.explained) {
                let certainty = certain(contrast && revised.iter().any(|v| v.explained));
                Draft { providers: revised.iter().map(|v| v.name).collect(), ..Draft::named(ModelRevision, "model_revision", certainty, evidence) }
            } else {
                Draft::withheld(Unknown, "model_change_not_separated", &[LegitimateChange, ModelRevision], evidence)
            });
        } else if !moved.is_empty() {
            findings.extend(self.moves(&usable, &still, &moved, groups));
        }
        // Several sources and no known spread between them: a wrong one could not be noticed.
        if self.cal.divergence_ppm.is_none() && groups(&usable) > 1 && usable.iter().any(|v| v.sufficient) {
            findings.push(Draft::withheld(InsufficientEvidence, "no_comparison_scale", RIVALS, cites(&usable, "reading")));
        }
        if now.center.is_none() && now.split && self.values.before.split {
            findings.push(Draft::withheld(Unknown, "conflicting_sources", &[LegitimateChange, ProviderIncident], cites(&usable, "conflicting_reading")));
        }
        findings
    }
    fn moves(&self, usable: &[&View<'a>], still: &[&View<'a>], moved: &[&View<'a>], groups: impl Fn(&[&View<'a>]) -> usize) -> Option<Draft<'a>> {
        // Sources that hardly moved and agree now say that the level was always here: the others only came back to it.
        let hardly = |v: &View<'a>| match &v.features {
            Features::Present(f) => f.deviation_ppm.zip(v.c.move_ppm).is_some_and(|(d, limit)| 2 * d.abs() < limit),
            Features::Absent { .. } => false,
        };
        let steady: Vec<_> = still.iter().copied().filter(|v| hardly(v)).collect();
        let (up, down): (Vec<_>, Vec<_>) = moved.iter().copied().partition(|v| v.moved > 0);
        let (ups, downs) = (groups(&up), groups(&down));
        let (movers, direction) = if ups >= downs { (ups, Direction::Up) } else { (downs, Direction::Down) };
        let earlier = |v: &View<'a>| v.readings.get(1).map(|r| Cite(&r.content.cite, "earlier_level"));
        let evidence = moved.iter().flat_map(|v| std::iter::once(v.cite("moved")).chain(earlier(v))).collect();
        if movers >= 2 && groups(&steady) >= movers {
            return None; // a return to the usual level explains itself
        }
        let withheld = |cause| Draft::withheld(InsufficientEvidence, cause, &[LegitimateChange, ProviderIncident], vec![]);
        if movers >= 2 && self.values.now.center.is_some() {
            let change = Draft::named(LegitimateChange, "independent_agreement", certain(movers > 2), evidence);
            return Some(Draft { direction: Some(direction), ..change });
        }
        let cause = if groups(usable) < 2 {
            if usable.len() > 1 { "dependent_observations" } else { "single_source" }
        } else if movers < 2 && moved.iter().any(|v| self.values.at(v.eff).groups < 2) {
            "other_sources_not_current"
        } else {
            return None;
        };
        Some(Draft { evidence, ..withheld(cause) })
    }
    /// The newest level that sources agree on, or that nothing speaks against.
    fn valid(&self, doubt: bool) -> Option<Valid> {
        let now = &self.values.now;
        let healthy = |i: &&usize| self.views[**i].faults.is_empty();
        let level = |i: &usize| Some((&self.views[*i], if now.center.is_some() { now.used[i] } else { 0 }));
        let valid: Vec<(&View<'a>, usize)> = if now.center.is_some() && (self.values.current || !doubt) {
            now.with.iter().filter(healthy).filter_map(level).collect()
        } else if !now.split && !doubt {
            self.values.usable.iter().filter(healthy).map(|i| (&self.views[*i], 0)).collect()
        } else {
            vec![]
        };
        let (v, r) = valid.into_iter().map(|(v, i)| (v, &v.readings[i])).reduce(|a, x| if x.1.eff > a.1.eff { x } else { a })?;
        let c = r.content;
        Some(Valid {
            value: c.record.value.clone(),
            unit: c.record.unit.clone(),
            effective_at: Time::at(r.eff),
            provider: v.name.to_owned(),
            id: c.cite.id.clone(),
            digest: c.cite.digest.clone(),
        })
    }
}

/// Whose fault it is.
fn blame<'a>(views: &[View<'a>], chain: &Chain<'a>) -> Vec<Draft<'a>> {
    let faulty: Vec<&View<'a>> = views.iter().filter(|v| !v.faults.is_empty()).collect();
    if faulty.is_empty() {
        return vec![];
    }
    let healthy = |v: &&View<'a>| v.faults.is_empty() && (v.usable || v.quiet || !v.format.is_empty());
    let well: BTreeSet<Group> = views.iter().filter(healthy).filter_map(|v| v.group.clone()).collect();
    let cause_of = |v: &View<'a>| v.faults.iter().map(|f| f.kind).min().unwrap_or(Fault::DuplicateDelivery);
    let evidence = |vs: &[&View<'a>]| vs.iter().flat_map(|v| v.faults.iter().flat_map(|f| f.evidence.iter().copied())).collect::<Vec<_>>();
    let contrast: Vec<Cite<'a>> = views.iter().filter(|v| v.faults.is_empty() && v.usable).map(|v| v.cite("healthy_source")).collect();
    let groups: BTreeSet<Group> = faulty.iter().filter_map(|v| v.group.clone()).collect();
    let moving: Vec<Cite<'a>> = chain.advancing.iter().filter(|h| h.group.as_ref().is_some_and(|g| !groups.contains(g))).map(|h| h.cite).collect();
    let everybody = |category, cause, alternatives| {
        let cited = evidence(&faulty).into_iter().chain(contrast.iter().copied()).collect();
        vec![Draft::withheld(category, cause, alternatives, cited).blaming(faulty.iter().map(|v| v.name).collect())]
    };
    let all_say = |f: Fault| faulty.iter().all(|v| cause_of(v) == f);
    if all_say(Fault::MissingMetadata) && well.is_empty() {
        return everybody(InsufficientEvidence, "missing_metadata", &[ProviderIncident, SharedUpstreamFailure]);
    }
    if faulty.iter().any(|v| cause_of(v).needs_contrast()) && well.is_empty() && moving.is_empty() {
        return everybody(InsufficientEvidence, "no_independent_contrast", &[ChainIncident, ProviderIncident, SharedUpstreamFailure]);
    }
    if faulty.len() > 1 && faulty.iter().any(|v| v.group.is_none()) {
        return everybody(Unknown, "lineage_unknown", &[ProviderIncident, SharedUpstreamFailure]);
    }
    if groups.len() > 1 && well.is_empty() {
        return if all_say(Fault::HistoricalCorrection) {
            everybody(Unknown, "all_sources_restated", &[LegitimateChange, ProviderIncident, SharedUpstreamFailure])
        } else {
            everybody(Unknown, "all_sources_failed", &[ChainIncident, ProviderIncident, SharedUpstreamFailure])
        };
    }
    let certainty = certain(well.len() >= 2);
    let has_contrast = !well.is_empty();
    let extra = if has_contrast { &contrast } else { &moving };
    let mut found = vec![];
    // Here every faulty provider has a group, or there is only one of them.
    let named: Vec<Option<Group>> = if groups.is_empty() { vec![None] } else { groups.into_iter().map(Some).collect() };
    for g in named {
        let mine: Vec<&View<'a>> = faulty.iter().copied().filter(|v| v.group == g).collect();
        let members = views.iter().filter(|v| g.is_some() && v.group == g).count();
        let causes = distinct(mine.iter().map(|v| cause_of(v)));
        // A shared failure needs an independent source without it. A moving chain is one only for silence and delay.
        if members > 1 && mine.len() == members && causes.len() == 1 {
            let names = mine.iter().map(|v| v.name).collect();
            found.push(if has_contrast || (causes[0].needs_contrast() && !moving.is_empty()) {
                let cited = evidence(&mine).into_iter().chain(extra.iter().copied()).collect();
                Draft::named(SharedUpstreamFailure, causes[0].name(), certainty, cited).blaming(names)
            } else {
                Draft::withheld(InsufficientEvidence, "no_independent_contrast", &[ProviderIncident, SharedUpstreamFailure], evidence(&mine)).blaming(names)
            });
            continue;
        }
        for v in mine {
            let cited = evidence(&[v]).into_iter().chain(extra.iter().copied()).collect();
            found.push(Draft::named(ProviderIncident, cause_of(v).name(), certainty, cited).blaming(vec![v.name]));
        }
    }
    found
}
