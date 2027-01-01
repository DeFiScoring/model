//! Do several providers describe the same chain? Hashes are compared, never
//! heights alone, and nothing is decided by majority: two brands can resell one
//! upstream, and a wrong majority is still wrong.
use crate::finality::Reference;
use crate::profiles::network;
use crate::{Error, Result};
use dsi_replay::canonical::{compare, is_safe};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

/// What one provider answered.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Report {
    /// Its name.
    pub provider: String,
    /// Its declared upstream.
    pub upstream: Option<String>,
    /// The network it was asked about.
    pub network: String,
    /// Its head.
    pub head: Reference,
    /// Its final block.
    pub finalized: Option<Reference>,
    /// Other blocks.
    pub headers: Vec<Reference>,
}

/// What the reports say together, worst first.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    /// A final hash is contradicted. Stop and ask a person.
    FinalizedConflict,
    /// One provider gives two hashes for one position.
    Equivocation,
    /// Two hashes above finality. Wait or rewind.
    Fork,
    /// Fewer independent upstreams than required cover the same positions.
    Insufficient,
    /// Higher-head providers corroborate the lower heads at the required quorum.
    Lagging,
    /// Agreement.
    Agree,
}

/// Several hashes for one position.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Conflict {
    /// The position.
    pub position: i64,
    /// Providers whose final block is at or above it.
    pub finalized_by: Vec<String>,
    /// Each hash with its providers and the number of independent upstreams.
    pub claims: Vec<(String, Vec<String>, usize)>,
}

/// The comparison.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Comparison {
    /// The verdict.
    pub verdict: Verdict,
    /// The highest position below every conflict that enough upstreams confirm, with its hash and their number.
    pub agreed_to: Option<(i64, String, usize)>,
    /// Independent upstreams among the reports.
    pub independent_upstreams: usize,
    /// The conflicts, lowest first.
    pub conflicts: Vec<Conflict>,
    /// Providers that contradict themselves.
    pub equivocating: Vec<String>,
    /// Providers behind the highest head, and by how much.
    pub behind: Vec<(String, i64)>,
}

fn sorted<'a>(xs: impl IntoIterator<Item = &'a str>) -> Vec<String> {
    let mut v: Vec<String> = xs.into_iter().map(String::from).collect();
    v.sort_by(|a, b| compare(a, b));
    v
}

/// Compares the reports. Agreement needs one hash from `min_independent` independent upstreams.
///
/// # Errors
/// When a report is malformed or of another network, or fewer than two upstreams are asked for.
pub fn compare_providers(reports: &[Report], id: &str, min_independent: usize) -> Result<Comparison> {
    let profile = network(id)?;
    let need = |ok: bool, code| if ok { Ok(()) } else { Err(Error::usage(code)) };
    need(min_independent >= 2, "at_least_two_independent_upstreams")?;
    need(reports.iter().map(|r| &r.provider).collect::<HashSet<_>>().len() == reports.len(), "provider_listed_twice")?;
    let mut seen: BTreeMap<i64, BTreeMap<&str, BTreeSet<&str>>> = BTreeMap::new();
    let (mut equivocating, mut group) = (BTreeSet::new(), HashMap::new());
    for r in reports {
        need(!r.provider.is_empty(), "provider_required")?;
        need(r.network == id, "wrong_chain")?;
        // An undeclared upstream might resell any of the declared ones. Keep
        // its contradictions visible, but do not use it to establish a quorum.
        if let Some(upstream) = r.upstream.as_deref().map(str::trim).filter(|u| !u.is_empty()) {
            group.insert(r.provider.as_str(), upstream);
        }
        for h in r.headers.iter().chain([&r.head]).chain(&r.finalized) {
            need(h.position >= 0 && is_safe(h.position) && !h.hash.is_empty(), "header_required")?;
            let at = seen.entry(h.position).or_default();
            if at.iter().any(|(hash, who)| *hash != h.hash && who.contains(r.provider.as_str())) {
                equivocating.insert(r.provider.as_str());
            }
            at.entry(&h.hash).or_default().insert(&r.provider);
        }
        if let Some(finalized) = &r.finalized {
            need(!profile.by_work(), "no_protocol_finality")?;
            need(finalized.position <= r.head.position, "finalized_after_head")?;
        }
    }
    let groups = |who: &BTreeSet<&str>| who.iter().filter_map(|p| group.get(p)).collect::<HashSet<_>>().len();
    let conflict = |(position, at): (&i64, &BTreeMap<&str, BTreeSet<&str>>)| {
        let named = |r: &&Report| r.finalized.as_ref().is_some_and(|f| f.position >= *position) && at.values().any(|w| w.contains(r.provider.as_str()));
        let mut claims: Vec<_> = at.iter().map(|(hash, who)| ((*hash).to_string(), sorted(who.iter().copied()), groups(who))).collect();
        claims.sort_by(|a, b| compare(&a.0, &b.0));
        Conflict { position: *position, finalized_by: sorted(reports.iter().filter(named).map(|r| r.provider.as_str())), claims }
    };
    let conflicts: Vec<_> = seen.iter().filter(|(_, at)| at.len() > 1).map(conflict).collect();
    let limit = conflicts.first().map_or(i64::MAX, |c| c.position);
    let shared = |(p, at): (&i64, &BTreeMap<&str, BTreeSet<&str>>)| at.iter().next().map(|(hash, who)| (*p, (*hash).to_string(), groups(who)));
    let agreed_to = seen.range(..limit).rev().filter_map(shared).find(|a| a.2 >= min_independent);
    let top = reports.iter().map(|r| r.head.position).max().unwrap_or(0);
    let mut behind: Vec<_> = reports.iter().filter(|r| r.head.position < top).map(|r| (r.provider.clone(), top - r.head.position)).collect();
    behind.sort_by(|a, b| compare(&a.0, &b.0));
    let verdict = if conflicts.iter().any(|c| !c.finalized_by.is_empty()) {
        Verdict::FinalizedConflict
    } else if !equivocating.is_empty() {
        Verdict::Equivocation
    } else if !conflicts.is_empty() {
        Verdict::Fork
    } else if agreed_to.is_none() {
        Verdict::Insufficient
    } else if !behind.is_empty() {
        let heads: HashMap<_, _> = reports.iter().map(|r| (r.provider.as_str(), r.head.position)).collect();
        let lower: BTreeSet<_> = reports.iter().filter(|r| r.head.position < top).map(|r| r.head.position).collect();
        let confirmed = lower.into_iter().all(|position| {
            seen[&position].values().any(|who| groups(who) >= min_independent && who.iter().any(|p| group.contains_key(p) && heads[p] > position))
        });
        if confirmed { Verdict::Lagging } else { Verdict::Insufficient }
    } else {
        Verdict::Agree
    };
    let independent_upstreams = group.values().collect::<HashSet<_>>().len();
    Ok(Comparison { verdict, agreed_to, independent_upstreams, conflicts, equivocating: sorted(equivocating), behind })
}
