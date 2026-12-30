//! Read-only availability evidence for a specialist. This view cannot confirm a chain incident.
use super::{Clocks, Coverage, FeedState, Monitor, Policy, Rhythm, to_value};
use crate::observation::{Record, Time};
use crate::{Error, Result};
use dsi_replay::canonical::digest;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// Version of the shadow observation. The existing monitor and classifier output formats are unchanged.
pub const SCHEMA: &str = "dsi.availability-shadow/1";
const MAX_SOURCES: usize = 32;
const MAX_REPORTS: usize = 32;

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
    /// Last effective reading or advancing head.
    pub progress: Option<Evidence>,
}

/// Reports concerning one orphaned block. Reports can corroborate a claim without establishing finality.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct RemovalReport {
    /// Block the sources describe as removed.
    pub block: String,
    /// `evidence_requested`, `conflicting_reports` or `corroborated_report`.
    pub status: &'static str,
    /// Independent calibrated origins describing the same replacement and ancestor.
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
    fn add(&mut self, learned: Option<&'a str>, alias: Option<&'a str>) {
        let Some(learned) = learned else { return };
        let mut group: BTreeSet<_> = [learned].into_iter().chain(alias).collect();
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

fn status(c: &Clocks, observed: Option<&Rhythm>, event: Option<&Rhythm>, now: i64, p: &Policy, node: bool) -> FeedState {
    let Some(observed) = observed else { return FeedState::NotJudged };
    let Some(last) = &c.last else { return FeedState::NotJudged };
    if now - p.tick(last.collected_at.ms) > observed.limit {
        return FeedState::Silent;
    }
    if !node && c.latest_blanks >= p.blanks {
        return FeedState::MissingObservation;
    }
    if !node && c.latest_idle {
        return FeedState::NoActivity;
    }
    match (event, &c.progress) {
        (Some(rhythm), Some(progress)) if now - p.tick(progress.event_at.ms) > rhythm.limit || now - c.event > rhythm.limit => FeedState::StaleReport,
        (Some(_), Some(_)) => FeedState::Reporting,
        _ => FeedState::NotJudged,
    }
}

impl Monitor {
    /// Projects the current tick of one calibrated subject without changing the state or the ordinary availability digest.
    ///
    /// # Errors
    /// If this subject is unknown or the bounded view would omit source or removal evidence.
    pub fn shadow(&self, subject: &str) -> Result<Observation> {
        let network = subject.split('|').next().unwrap_or_default();
        let feeds = self.rhythms.feeds.get(subject).ok_or_else(|| Error::usage("unknown_shadow_subject"))?;
        let nodes = self.rhythms.nodes.get(network);
        if feeds.len() + nodes.map_or(0, BTreeMap::len) > MAX_SOURCES {
            return Err(Error::refused("too_many_shadow_sources"));
        }
        let mut origins = Origins::default();
        let now = self.policy.tick(self.state.decided);
        let source = |name: &str, upstream: &Option<String>, c: &Clocks, status| Source {
            source: name.to_owned(),
            upstream: upstream.clone(),
            status,
            last: c.last.clone(),
            progress: c.progress.clone(),
        };
        let feeds: Vec<_> = feeds
            .iter()
            .map(|(name, f)| {
                let c = &self.state.feeds[subject][name];
                origins.add(f.upstream.as_deref(), c.claims.as_deref());
                source(name, &f.upstream, c, status(c, f.observed.as_ref(), f.event.as_ref(), now, &self.policy, false))
            })
            .collect();
        let nodes: Vec<_> = nodes
            .into_iter()
            .flatten()
            .map(|(name, n)| {
                let c = &self.state.nodes[network][name];
                origins.add(n.upstream.as_deref(), c.claims.as_deref());
                source(name, &n.upstream, c, status(c, n.observed.as_ref(), n.event.as_ref(), now, &self.policy, true))
            })
            .collect();
        let removals = self.shadow_removals(network, &mut origins)?;
        let groups =
            |sources: &[Source], include: fn(FeedState) -> bool| origins.count(sources.iter().filter(|s| include(s.status)).map(|s| s.upstream.as_deref()));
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
        if !self.refused().is_empty() {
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

    fn shadow_removals<'a>(&'a self, network: &str, origins: &mut Origins<'a>) -> Result<Vec<RemovalReport>> {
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
                let mut transitions = BTreeMap::<(&str, Option<i64>), Vec<Option<&str>>>::new();
                for r in reports.iter().filter(|r| !r.linked) {
                    transitions.entry((&r.replacement, r.ancestor)).or_default().push(r.upstream.as_deref());
                }
                let groups = transitions.values().map(|u| origins.count(u.iter().copied())).max().unwrap_or(0);
                let status = if transitions.len() > 1 {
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
