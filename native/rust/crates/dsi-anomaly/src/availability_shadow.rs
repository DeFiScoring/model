//! Read-only availability evidence for a specialist. This view cannot confirm a chain incident.
use super::{Clocks, Coverage, FeedState, Monitor, Policy, Rhythm, to_value};
use crate::observation::{Observation as Reading, Record, Status, Time};
use crate::{Error, Result};
use dsi_replay::canonical::digest;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// Version of the shadow observation. The existing monitor and classifier output formats are unchanged.
pub const SCHEMA: &str = "dsi.availability-shadow/1";
const MAX_SOURCES: usize = 32;
const MAX_REPORTS: usize = 32;
const MAX_ALIASES: usize = 8;

/// Identifies a record and its three separate clocks.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct Evidence {
    /// Record identifier as seen by the replay.
    pub id: String,
    /// Canonical digest of the record.
    pub digest: String,
    /// Effective time of the reading, or the time of the reported block for a head.
    pub event_at: Time,
    /// When the collector read it.
    pub collected_at: Time,
    /// When the replay could first use it.
    pub known_at: Time,
}
impl Evidence {
    pub(super) fn of(record: &Record) -> Self {
        let [event_at, collected_at, known_at] = record.times();
        let event_at = record.chain().filter(|c| c.event == crate::observation::ChainEvent::Head).map_or(event_at, |c| c.block.time);
        Self { id: record.id().to_owned(), digest: record.digest().to_owned(), event_at, collected_at, known_at }
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
struct Revision {
    evidence: Evidence,
    number: i64,
}

impl Revision {
    fn correct(&mut self, next: &Self, reading: &Reading) -> bool {
        if reading.correction_of.as_deref() != Some(self.evidence.id.as_str())
            || next.number <= self.number
            || next.evidence.event_at != self.evidence.event_at
            || next.evidence.collected_at.ms < self.evidence.collected_at.ms
        {
            return false;
        }
        self.clone_from(next);
        true
    }
}

/// Keep response time and effective time independent of the dates of corrections.
#[derive(Clone, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub(super) struct SourceHistory {
    aliases: BTreeSet<String>,
    lineage_incomplete: bool,
    polled_at: Option<Time>,
    last: Option<Revision>,
    progress: Option<Revision>,
    retracted: bool,
    height: Option<i64>,
    blanks: i64,
    idle: bool,
}

impl SourceHistory {
    pub(super) fn bounded(&self) -> bool {
        self.aliases.len() <= MAX_ALIASES
    }

    pub(super) fn remember_alias(&mut self, alias: Option<&str>) {
        if let Some(alias) = alias.filter(|name| !self.aliases.contains(*name)) {
            if self.aliases.len() < MAX_ALIASES {
                self.aliases.insert(alias.to_owned());
            } else {
                self.lineage_incomplete = true;
            }
        }
    }

    pub(super) fn observe(&mut self, record: &Record, policy: &Policy) {
        let evidence = Evidence::of(record);
        if evidence.event_at.ms > evidence.known_at.ms || evidence.event_at.ms > evidence.collected_at.ms + policy.skew_ms {
            return;
        }
        let reading = record.reading();
        let next = Revision { evidence, number: reading.map_or(0, |o| o.revision) };
        let supplies_value =
            reading.is_some_and(|o| matches!(o.status, Status::Observed | Status::ObservedZero) && o.completeness.is_none_or(|c| c.received == c.expected));
        if let Some(o) = reading.filter(|o| o.revision > 0) {
            if self.last.as_mut().is_some_and(|last| last.correct(&next, o)) {
                self.idle = o.status == Status::NoActivity;
                self.blanks = if supplies_value || self.idle { 0 } else { self.blanks.max(1) };
            }
            if self.progress.as_mut().is_some_and(|progress| progress.correct(&next, o)) {
                self.retracted = !supplies_value;
            }
            return;
        }
        if self.polled_at.is_none_or(|poll| next.evidence.collected_at.ms > poll.ms) {
            self.polled_at = Some(next.evidence.collected_at);
            self.last = Some(next.clone());
            self.idle = reading.is_some_and(|o| o.status == Status::NoActivity);
            self.blanks = if reading.is_some() && !supplies_value && !self.idle { (self.blanks + 1).min(policy.blanks) } else { 0 };
        }
        let newer = self.progress.as_ref().is_none_or(|p| next.evidence.event_at.ms > p.evidence.event_at.ms);
        if let Some(head) = record.chain() {
            if self.height.is_none_or(|height| head.block.number > height)
                && self.progress.as_ref().is_none_or(|p| next.evidence.event_at.ms >= p.evidence.event_at.ms)
            {
                self.height = Some(head.block.number);
                self.progress = Some(next);
            }
        } else if supplies_value && newer {
            self.progress = Some(next);
            self.retracted = false;
        }
    }
}

/// One source's availability and the evidence that supports it.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct Source {
    /// Feed or node identifier.
    pub source: String,
    /// Frozen upstream identity, if established in calibration.
    pub upstream: Option<String>,
    /// Availability without an assertion about the chain.
    pub status: FeedState,
    /// Latest distinct collection or a correction of it.
    pub last: Option<Evidence>,
    /// Last effective reading or advancing head, including a correction to that reading.
    pub progress: Option<Evidence>,
}

/// Reports concerning one orphaned block. Reports can corroborate a claim without establishing finality.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct RemovalReport {
    /// Block the sources describe as removed.
    pub block: String,
    /// `evidence_requested`, `conflicting_reports` or `corroborated_report`.
    pub status: &'static str,
    /// Independent calibrated origins agreeing on replacement hash, height, block time and ancestor position.
    pub groups: usize,
    /// All active records naming the block.
    pub evidence: Vec<Evidence>,
}

/// Scoped, bounded output at one decision time.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct Observation {
    /// Schema of this observation.
    pub schema: &'static str,
    /// Canonical chain identity.
    pub network: String,
    /// The monitored `network|subject|metric`.
    pub subject: String,
    /// The decision time. All evidence was known by this time.
    pub at: Time,
    /// Coverage among the monitored feeds.
    pub coverage: Coverage,
    /// Independently sourced feeds still working.
    pub feed_groups: usize,
    /// Independently sourced nodes still reporting a head.
    pub node_groups: usize,
    /// Independently sourced nodes with timely advancing heads.
    pub advancing_groups: usize,
    /// What the available nodes establish about observed progress.
    pub chain_progress: &'static str,
    /// Availability failures that share an upstream. These are associations, without assigned cause.
    pub shared_failure_groups: Vec<Vec<String>>,
    /// Per-feed status and evidence.
    pub feeds: Vec<Source>,
    /// Per-node status and evidence.
    pub nodes: Vec<Source>,
    /// Reported removals in the same network.
    pub removals: Vec<RemovalReport>,
    /// Evidence still needed to resolve uncertainty.
    pub unresolved: Vec<&'static str>,
    /// Rejected inputs in this replay, by reason.
    pub refusals: BTreeMap<String, u64>,
    /// Frozen calibration and policy used for the replay.
    pub rhythms_digest: String,
    /// Digest of the ordinary availability replay through this tick.
    pub replay_digest: String,
    /// Digest of the current ordinary availability observation, for comparing the projections.
    pub availability_digest: String,
}

/// Build all alias components before filtering for healthy or failing sources. A silent mirror can still link two upstreams.
#[derive(Default)]
struct Origins<'a>(Vec<BTreeSet<&'a str>>);
impl<'a> Origins<'a> {
    fn add(&mut self, learned: Option<&'a str>, aliases: impl IntoIterator<Item = &'a str>) {
        let mut group: BTreeSet<_> = learned.into_iter().chain(aliases).collect();
        if group.is_empty() {
            return;
        }
        self.0.retain(|existing| {
            let apart = group.is_disjoint(existing);
            if !apart {
                group.extend(existing);
            }
            apart
        });
        self.0.push(group);
    }

    fn component(&self, learned: Option<&str>) -> Option<usize> {
        let learned = learned?;
        self.0.iter().position(|g| g.contains(learned))
    }

    fn count<'b>(&self, learned: impl IntoIterator<Item = Option<&'b str>>) -> usize {
        learned.into_iter().filter_map(|u| self.component(u)).collect::<BTreeSet<_>>().len()
    }
}

fn status(c: &SourceHistory, observed: Option<&Rhythm>, event: Option<&Rhythm>, now: i64, p: &Policy) -> FeedState {
    let Some(observed) = observed else { return FeedState::NotJudged };
    let Some(poll) = c.polled_at else { return FeedState::NotJudged };
    if now - p.tick(poll.ms) > observed.limit {
        // A recent revision is evidence of a response about history, without any fresh polling.
        let revision_received = c.last.iter().chain(&c.progress).any(|r| r.number > 0 && now - p.tick(r.evidence.collected_at.ms) <= observed.limit);
        return match (revision_received, c.retracted) {
            (true, true) => FeedState::MissingObservation,
            (true, false) => FeedState::StaleReport,
            _ => FeedState::Silent,
        };
    }
    if c.retracted || c.blanks >= p.blanks {
        return FeedState::MissingObservation;
    }
    if c.idle {
        return FeedState::NoActivity;
    }
    match (event, &c.progress) {
        (Some(rhythm), Some(progress)) if now - p.tick(progress.evidence.event_at.ms) > rhythm.limit => FeedState::StaleReport,
        (Some(_), Some(_)) => FeedState::Reporting,
        _ => FeedState::NotJudged,
    }
}

impl Monitor {
    /// Projects the current tick of one calibrated subject without changing the state or the ordinary availability digest.
    ///
    /// # Errors
    /// If this subject is unknown or the bounded view would omit source or removal evidence.
    pub fn shadow<'a>(&'a self, subject: &str) -> Result<Observation> {
        let network = subject.split('|').next().unwrap_or_default();
        let feeds = self.rhythms.feeds.get(subject).ok_or_else(|| Error::usage("unknown_shadow_subject"))?;
        let nodes = self.rhythms.nodes.get(network);
        if feeds.len() + nodes.map_or(0, BTreeMap::len) > MAX_SOURCES {
            return Err(Error::refused("too_many_shadow_sources"));
        }
        let mut origins = Origins::default();
        let mut lineage_incomplete = false;
        let now = self.policy.tick(self.state.decided);
        let mut source = |name: &str, upstream: &'a Option<String>, c: &'a Clocks, observed: Option<&Rhythm>, event: Option<&Rhythm>| {
            let c = &c.shadow;
            lineage_incomplete |= c.lineage_incomplete;
            origins.add(upstream.as_deref(), c.aliases.iter().map(String::as_str));
            Source {
                source: name.to_owned(),
                upstream: upstream.clone(),
                status: status(c, observed, event, now, &self.policy),
                last: c.last.as_ref().map(|r| r.evidence.clone()),
                progress: c.progress.as_ref().map(|r| r.evidence.clone()),
            }
        };
        let feeds: Vec<_> = feeds
            .iter()
            .map(|(name, f)| {
                let c = &self.state.feeds[subject][name];
                source(name, &f.upstream, c, f.observed.as_ref(), f.event.as_ref())
            })
            .collect();
        let nodes: Vec<_> = nodes
            .into_iter()
            .flatten()
            .map(|(name, n)| {
                let c = &self.state.nodes[network][name];
                source(name, &n.upstream, c, n.observed.as_ref(), n.event.as_ref())
            })
            .collect();
        let removals = self.shadow_removals(network, &mut origins, lineage_incomplete)?;
        let groups = |sources: &[Source], include: fn(FeedState) -> bool| {
            if lineage_incomplete { 0 } else { origins.count(sources.iter().filter(|s| include(s.status)).map(|s| s.upstream.as_deref())) }
        };
        let feed_groups = groups(&feeds, FeedState::works);
        let node_groups = groups(&nodes, |s| matches!(s, FeedState::Reporting | FeedState::StaleReport));
        let advancing_groups = groups(&nodes, |s| s == FeedState::Reporting);
        let chain_progress = if advancing_groups >= super::QUORUM {
            "progress_observed"
        } else if node_groups >= super::QUORUM {
            "progress_unconfirmed"
        } else {
            "insufficient_quorum"
        };
        let coverage = if feeds.iter().all(|s| s.status.fails()) {
            Coverage::Dark
        } else if feed_groups < super::QUORUM {
            Coverage::InsufficientQuorum
        } else if feeds.iter().any(|s| !s.status.works()) {
            Coverage::Degraded
        } else {
            Coverage::Covered
        };
        let mut failed = BTreeMap::<usize, Vec<String>>::new();
        for (kind, sources) in [("feed", &feeds), ("node", &nodes)] {
            for s in sources.iter().filter(|s| s.status.fails()) {
                if let Some(group) = origins.component(s.upstream.as_deref()) {
                    failed.entry(group).or_default().push(format!("{kind}:{0}", s.source));
                }
            }
        }
        let mut unresolved = vec![];
        if coverage != Coverage::Covered {
            unresolved.push("fresh_independent_feed_observations");
        }
        if chain_progress != "progress_observed" {
            unresolved.push("independent_current_chain_heads");
        }
        if !removals.is_empty() {
            unresolved.push("verified_hash_linked_replay");
        }
        if lineage_incomplete || !self.refused().is_empty() {
            unresolved.push("more_complete_replay");
        }
        Ok(Observation {
            schema: SCHEMA,
            subject: subject.to_owned(),
            network: network.to_owned(),
            at: Time::at(self.state.decided),
            coverage,
            feed_groups,
            node_groups,
            advancing_groups,
            chain_progress,
            shared_failure_groups: failed.into_values().filter(|g| g.len() > 1).collect(),
            feeds,
            nodes,
            removals,
            unresolved,
            refusals: self.refused().clone(),
            rhythms_digest: self.rhythms.digest.clone(),
            replay_digest: self.digest().to_owned(),
            availability_digest: digest(&to_value(&self.say(self.state.decided))?)?,
        })
    }

    fn shadow_removals<'a>(&'a self, network: &str, origins: &mut Origins<'a>, lineage_incomplete: bool) -> Result<Vec<RemovalReport>> {
        let mut by = BTreeMap::<&str, Vec<&super::Removal>>::new();
        for r in self.state.removals.iter().filter(|r| r.network == network) {
            origins.add(r.upstream.as_deref(), r.claims.as_deref());
            for block in &r.blocks {
                by.entry(block).or_default().push(r);
                if by.len() > MAX_REPORTS || by.get(block.as_str()).is_some_and(|reports| reports.len() > MAX_SOURCES) {
                    return Err(Error::refused("too_many_shadow_reports"));
                }
            }
        }
        Ok(by
            .into_iter()
            .map(|(block, reports)| {
                let mut claims = BTreeSet::new();
                let mut transitions = BTreeMap::<_, Vec<Option<&str>>>::new();
                for r in &reports {
                    let claim = (r.replacement.as_str(), r.ancestor);
                    claims.insert(claim);
                    // A restored report with no header coordinates remains evidence, without a vote.
                    if let Some(coordinates) = r.replacement_coordinates {
                        let votes = transitions.entry((claim, coordinates)).or_default();
                        if !lineage_incomplete && !r.linked && r.ancestor.is_some() {
                            votes.push(r.upstream.as_deref());
                        }
                    }
                }
                let groups = transitions.values().map(|u| origins.count(u.iter().copied())).max().unwrap_or(0);
                let status = if claims.len() > 1 || transitions.len() > 1 {
                    "conflicting_reports"
                } else if groups >= super::QUORUM {
                    "corroborated_report"
                } else {
                    "evidence_requested"
                };
                RemovalReport { block: block.to_owned(), status, groups, evidence: reports.iter().map(|r| r.evidence.clone()).collect() }
            })
            .collect())
    }
}
