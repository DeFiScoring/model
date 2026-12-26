//! Getting back to a correct state: which chain an endpoint really serves, how
//! to go on after an outage, what a set of partial backfills adds up to, what
//! an indexer changed in its past, and which claims lose their evidence.
//! Nothing here contacts a provider. Every input is a recorded answer.
use crate::finality::{Reference, View};
use crate::history::{Class, Event, Link, Run, completeness, content, event_key};
use crate::profiles::network;
use crate::replay::Finality;
use crate::{Error, Result};
use dsi_replay::canonical::{canonical, compare};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

fn need(ok: bool, code: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(Error::usage(code)) }
}
fn good(b: &Reference) -> bool {
    b.position >= 0 && !b.hash.is_empty()
}

/// Blocks that an endpoint names, with its chain ID.
#[derive(Clone, Debug)]
pub struct Identity {
    /// The chain ID.
    pub chain_id: String,
    /// Final blocks.
    pub blocks: Vec<Reference>,
}
/// Whether an endpoint is the network that its label says.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Confirmation {
    /// - `same`: the ID agrees, and so does the newest final block that we recorded
    /// - `other_history`: the ID agrees and a final block does not
    /// - `other_network`: another ID
    /// - `unproven`: the newest recorded block was not answered. Older ones
    ///   prove little: a fork shares them, and always the first one.
    pub state: &'static str,
    /// Positions where both agree.
    pub agree: Vec<i64>,
    /// Positions where they do not.
    pub differ: Vec<i64>,
}
/// A chain ID alone proves little: a fork or a test copy can keep it. Shared final blocks decide.
///
/// # Errors
/// When either side is malformed.
pub fn confirm_network(id: &str, recorded: &Identity, answered: &Identity) -> Result<Confirmation> {
    network(id)?;
    need(!recorded.chain_id.is_empty() && !answered.chain_id.is_empty(), "chain_id_required")?;
    need(recorded.blocks.iter().chain(&answered.blocks).all(good), "bad_block")?;
    let want: BTreeMap<i64, &str> = recorded.blocks.iter().map(|b| (b.position, b.hash.as_str())).collect();
    need(want.len() == recorded.blocks.len(), "block_listed_twice")?;
    let (mut agree, mut differ) = (vec![], vec![]);
    for b in &answered.blocks {
        if let Some(hash) = want.get(&b.position) {
            if *hash == b.hash { &mut agree } else { &mut differ }.push(b.position);
        }
    }
    agree.sort_unstable();
    differ.sort_unstable();
    let state = if recorded.chain_id != answered.chain_id {
        "other_network"
    } else if !differ.is_empty() {
        "other_history"
    } else if want.last_key_value().is_some_and(|(p, _)| agree.contains(p)) {
        "same"
    } else {
        "unproven"
    };
    Ok(Confirmation { state, agree, differ })
}

/// What a provider still has, and its hashes at our two positions.
#[derive(Clone, Debug)]
pub struct Reach {
    /// Its oldest block.
    pub oldest: i64,
    /// Its head.
    pub head: i64,
    /// Its hash at our final block.
    pub at_finalized: Option<String>,
    /// Its hash at our head.
    pub at_head: Option<String>,
}
/// How to go on after an outage.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Plan {
    /// - `conflict`: it contradicts our final block. Stop and ask a person.
    /// - `provider_behind`: it has not reached our final block, so it cannot confirm anything
    /// - `needs_archive`: it no longer has the blocks from our final block on
    /// - `unconfirmed`: it has the block and gave no hash for it
    /// - `rewind`: our head was replaced. Go back to the final block and read from there.
    /// - `continue`: our head still stands
    pub state: &'static str,
    /// First and last block to read, if there is any.
    pub read: Option<(i64, i64)>,
    /// Requests that this takes.
    pub pages: i64,
    /// Blocks above this position are no longer trusted.
    pub orphan_after: Option<i64>,
}
/// Compares our stored final block and head with what the provider has now. `page` is the most blocks in one request.
///
/// # Errors
/// When an argument is malformed.
pub fn resume_plan(id: &str, finalized: &Reference, head: &Reference, provider: &Reach, page: i64) -> Result<Plan> {
    network(id)?;
    need(good(finalized) && good(head) && head.position >= finalized.position, "bad_stored_state")?;
    need(provider.oldest >= 0 && provider.oldest <= provider.head, "bad_provider_range")?;
    need(page > 0, "page_required")?;
    let stop = |state| Ok(Plan { state, read: None, pages: 0, orphan_after: None });
    if provider.at_finalized.as_ref().is_some_and(|h| *h != finalized.hash) {
        return stop("conflict");
    }
    if provider.head < finalized.position {
        return stop("provider_behind");
    }
    if provider.oldest > finalized.position {
        return stop("needs_archive");
    }
    if provider.at_finalized.is_none() {
        return stop("unconfirmed");
    }
    // A provider that is behind our head has not replaced it. It cannot confirm it either, so nothing is kept above the final block.
    let stands = provider.head >= head.position && provider.at_head.as_ref() == Some(&head.hash);
    let base = if stands { head.position } else { finalized.position };
    let count = (provider.head - base).max(0);
    Ok(Plan {
        state: if stands { "continue" } else { "rewind" },
        read: (count > 0).then(|| (base + 1, provider.head)),
        pages: count / page + i64::from(count % page > 0),
        orphan_after: (!stands).then_some(finalized.position),
    })
}

/// One partial backfill.
#[derive(Clone, Debug)]
pub struct Part {
    /// Who gave it.
    pub source: String,
    /// Its headers.
    pub headers: Vec<Link>,
    /// Blocks whose events are complete in it.
    pub bodies: Vec<String>,
}
/// Several hashes for one position, each with its sources.
pub type Dispute = (i64, Vec<(String, Vec<String>)>);
/// Partial backfills as one range.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Joined {
    /// `disputed`, or a state of [`completeness`].
    pub state: &'static str,
    /// End of the unbroken, complete part that starts at `from`.
    pub usable_to: Option<i64>,
    /// Where the parts contradict each other.
    pub disputed: Vec<Dispute>,
    /// The runs, unless something is disputed.
    pub ranges: Option<Vec<Run>>,
}
/// Joins partial backfills. A later complete part behind a gap is counted and
/// is not usable: what is missing before it could change every total.
///
/// # Errors
/// When a part or the range is malformed.
pub fn join_backfill(id: &str, from: i64, to: i64, parts: &[Part], retained_from: i64) -> Result<Joined> {
    let mut held: BTreeMap<i64, Vec<(&Link, BTreeSet<&str>)>> = BTreeMap::new();
    let (mut conflicts, mut bodies) = (BTreeSet::new(), HashSet::new());
    for p in parts {
        need(!p.source.is_empty(), "source_required")?;
        for h in &p.headers {
            need(h.position >= 0 && !h.hash.is_empty() && !h.parent.is_empty(), "bad_header")?;
            let at = held.entry(h.position).or_default();
            match at.iter_mut().find(|(old, _)| old.hash == h.hash) {
                Some((old, sources)) => {
                    if **old != *h {
                        conflicts.insert(h.position);
                    }
                    sources.insert(&p.source);
                }
                None => at.push((h, BTreeSet::from([p.source.as_str()]))),
            }
            if at.len() > 1 {
                conflicts.insert(h.position);
            }
        }
        bodies.extend(p.bodies.iter().map(String::as_str));
    }
    let names = |xs: &BTreeSet<&str>| {
        let mut v: Vec<String> = xs.iter().map(|s| (*s).to_string()).collect();
        v.sort_by(|a, b| compare(a, b));
        v
    };
    let dispute = |position: &i64| {
        let mut claims: Vec<_> = held[position].iter().map(|(h, sources)| (h.hash.clone(), names(sources))).collect();
        claims.sort_by(|a, b| compare(&a.0, &b.0));
        (*position, claims)
    };
    let disputed: Vec<Dispute> = conflicts.iter().map(dispute).collect();
    if !disputed.is_empty() {
        return Ok(Joined { state: "disputed", usable_to: None, disputed, ranges: None });
    }
    let headers: Vec<Link> = held.into_values().flatten().map(|(h, _)| h.clone()).collect();
    let c = completeness(id, from, to, &headers, &bodies, retained_from)?;
    let broken = c.broken.first().map_or(i64::MAX, |b| b.0);
    let mut usable_to = None;
    for (class, _, end) in &c.ranges {
        if !matches!(class, Class::Complete | Class::Skipped) {
            break;
        }
        usable_to = Some((*end).min(broken - 1));
        if broken <= *end {
            break;
        }
    }
    Ok(Joined { state: c.state, usable_to: usable_to.filter(|e| *e >= from), disputed, ranges: Some(c.ranges) })
}

/// One read of an indexer.
#[derive(Clone, Debug)]
pub struct Read {
    /// How far it says it is.
    pub indexed_to: i64,
    /// Its rows.
    pub rows: Vec<Event>,
}
/// What happened to one row between two reads.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RowChange {
    /// `vanished`, `altered` or `appeared`.
    pub kind: &'static str,
    /// Key of the event.
    pub event: String,
    /// Position of its block.
    pub position: i64,
    /// Whether that position was final.
    pub is_final: bool,
    /// `canonical`, `orphaned` or `unknown`: the block that the row names.
    pub block: &'static str,
}
/// What an indexer changed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Revision {
    /// - `rewrote_final_history`: a row of a final block changed, vanished or
    ///   appeared. The first read was wrong, or this one is. A person has to look.
    /// - `corrected`: only rows above our final position changed, or the block they name was orphaned
    /// - `went_back`: it now covers less than before
    /// - `extended`, `unchanged`
    pub state: &'static str,
    /// The highest position that both reads cover.
    pub compared_to: i64,
    /// The changes, by position.
    pub changes: Vec<RowChange>,
}
/// Compares two reads of an indexer. `finalized` is our final position at the first one, and `chain` is what we hold now.
///
/// # Errors
/// When a read is malformed.
pub fn indexer_revision(id: &str, before: &Read, after: &Read, finalized: i64, fields: &[&str], chain: &dyn View) -> Result<Revision> {
    network(id)?;
    need(before.indexed_to >= 0 && after.indexed_to >= 0 && finalized >= 0, "positions_required")?;
    need(!fields.is_empty(), "fields_required")?;
    let index = |read: &Read| {
        let mut m = HashMap::new();
        for r in &read.rows {
            if r.network.as_ref().is_some_and(|n| n != id) {
                return Err(Error::refused("wrong_chain"));
            }
            let mut text = content(r, fields)?;
            text.push(r.position.into());
            if m.insert(event_key(id, r)?, (r.position, r.block_hash.clone(), canonical(&text.into())?)).is_some() {
                return Err(Error::refused("row_repeated"));
            }
        }
        Ok(m)
    };
    let (a, b) = (index(before)?, index(after)?);
    let compared_to = before.indexed_to.min(after.indexed_to);
    let mut changes = vec![];
    let mut note = |kind, event: &String, (position, block_hash, _): &(i64, String, String)| {
        if *position <= compared_to {
            let block = match chain.hash_at(*position) {
                None => "unknown",
                Some(ours) if ours == block_hash => "canonical",
                Some(_) => "orphaned",
            };
            changes.push(RowChange { kind, event: event.clone(), position: *position, is_final: *position <= finalized, block });
        }
    };
    for (k, x) in &a {
        match b.get(k) {
            None => note("vanished", k, x),
            Some(y) if y.2 != x.2 => note("altered", k, x),
            Some(_) => {}
        }
    }
    for (k, x) in b.iter().filter(|(k, _)| !a.contains_key(*k)) {
        note("appeared", k, x);
    }
    changes.sort_by(|x, y| x.position.cmp(&y.position).then_with(|| compare(&x.event, &y.event)));
    // Removing a row of an orphaned block is a repair at any height, and adding one is an error.
    let bad = |c: &RowChange| {
        let orphan = c.block == "orphaned";
        !(c.kind == "vanished" && orphan) && (c.is_final || (c.kind == "appeared" && orphan))
    };
    let state = if changes.iter().any(bad) {
        "rewrote_final_history"
    } else if !changes.is_empty() {
        "corrected"
    } else if after.indexed_to < before.indexed_to {
        "went_back"
    } else if after.indexed_to > before.indexed_to {
        "extended"
    } else {
        "unchanged"
    };
    Ok(Revision { state, compared_to, changes })
}

/// A claim and the blocks that it rests on.
#[derive(Clone, Debug)]
pub struct Claim {
    /// Its name.
    pub id: String,
    /// Network and block hash.
    pub evidence: Vec<(String, String)>,
}
/// Whether a claim still holds: how final it is, or every reason against it.
pub type Standing = std::result::Result<Finality, Vec<String>>;
/// Which claims still hold. A claim holds only while every block behind it
/// does, and it is only as final as the weakest of them. `supports` is the
/// answer of a fleet or a replay.
///
/// # Errors
/// When a claim is malformed or listed twice.
pub fn claim_support(claims: &[Claim], supports: impl Fn(&str, &str) -> std::result::Result<Finality, String>) -> Result<Vec<(String, Standing)>> {
    need(claims.iter().map(|c| &c.id).collect::<HashSet<_>>().len() == claims.len(), "claim_listed_twice")?;
    let judge = |c: &Claim| {
        need(c.evidence.iter().all(|(n, h)| !n.is_empty() && !h.is_empty()), "bad_evidence")?;
        let (mut lost, mut weakest) = (BTreeSet::new(), Finality::Finalized);
        for (network, hash) in &c.evidence {
            match supports(network, hash) {
                Ok(Finality::Finalized) => {}
                Ok(Finality::Observed) => weakest = Finality::Observed,
                Err(why) => drop(lost.insert(why)),
            }
        }
        if c.evidence.is_empty() {
            lost.insert("no_evidence".into());
        }
        Ok((c.id.clone(), if lost.is_empty() { Ok(weakest) } else { Err(lost.into_iter().collect()) }))
    };
    claims.iter().map(judge).collect()
}
