//! Finality rules. Each one reads evidence and gives one verdict. Missing
//! evidence never upgrades a verdict.
use crate::profiles::{Rule, network};
use crate::{Error, Result};
use num_bigint::BigUint;
use std::collections::BTreeMap;

/// The canonical chain that is held.
pub trait View {
    /// Hash of the canonical block at a position, if it is held.
    fn hash_at(&self, position: i64) -> Option<&str>;
}
impl View for BTreeMap<i64, String> {
    fn hash_at(&self, position: i64) -> Option<&str> {
        self.get(&position).map(String::as_str)
    }
}

/// How sure a block is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    /// Irreversible under the network's own rule.
    Finalized,
    /// Derived from data on a parent chain that is not final yet.
    Safe,
    /// Buried to the depth that the caller chose. This is never called final.
    PolicyDepth,
    /// On the best chain now, and reversible.
    Observed,
    /// Not on the canonical chain.
    Orphaned,
    /// The evidence is missing or contradictory.
    Unknown,
}
impl Verdict {
    /// Its name in records.
    #[must_use]
    pub const fn name(self) -> &'static str {
        match self {
            Self::Finalized => "finalized",
            Self::Safe => "safe",
            Self::PolicyDepth => "policy_depth",
            Self::Observed => "observed",
            Self::Orphaned => "orphaned",
            Self::Unknown => "unknown",
        }
    }
}

/// A block by position and hash. It counts only when it is on the chain that is held.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Reference {
    /// Its position.
    pub position: i64,
    /// Its hash.
    pub hash: String,
}
impl Reference {
    fn on(&self, chain: &dyn View) -> bool {
        self.position >= 0 && chain.hash_at(self.position) == Some(&self.hash)
    }
}

/// A vote for a block.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Vote {
    /// The block.
    pub block: Reference,
    /// Power that voted for it.
    pub power: u128,
    /// All power.
    pub total: u128,
}
/// A certificate of stake for a block.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Certificate {
    /// The block.
    pub block: Reference,
    /// Stake in the first round.
    pub round_one: Option<u128>,
    /// Stake in the second round.
    pub round_two: Option<u128>,
    /// All stake.
    pub total_stake: u128,
}
/// A batch of layer-2 blocks, and the parent block that carries it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Batch {
    /// First position in it.
    pub first: i64,
    /// Last position in it.
    pub last: i64,
    /// Hash of the last block.
    pub last_hash: Option<String>,
    /// The parent block.
    pub parent: Reference,
}
/// The parent chain as it is held.
#[derive(Clone)]
pub struct Parent<'a> {
    /// Its canonical blocks.
    pub chain: &'a dyn View,
    /// Its final block.
    pub finalized: Option<Reference>,
    /// Its safe block.
    pub safe: Option<Reference>,
}

/// Everything that a rule can read. A rule ignores what is not its own.
#[derive(Clone, Default)]
pub struct Evidence<'a> {
    /// The marked final block.
    pub finalized: Option<Reference>,
    /// The marked safe block.
    pub safe: Option<Reference>,
    /// The latest milestone.
    pub milestone: Option<Vote>,
    /// Attestations of single blocks.
    pub attestations: Vec<Vote>,
    /// The latest rooted slot.
    pub rooted: Option<Reference>,
    /// Certificates of stake.
    pub certificates: Vec<Certificate>,
    /// The last accepted block.
    pub last_accepted: Option<Reference>,
    /// The last executed block.
    pub last_executed: Option<Reference>,
    /// The last block whose state root is settled.
    pub last_settled: Option<Reference>,
    /// Batches of a layer 2.
    pub batches: Vec<Batch>,
    /// The parent chain of a layer 2.
    pub parent: Option<Parent<'a>>,
    /// The best block, for a depth.
    pub tip: Option<Reference>,
    /// The depth that the caller's policy asks for. It has no default.
    pub policy_depth: Option<i64>,
}

/// The block in question.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Asked<'a> {
    /// Its position.
    pub position: i64,
    /// Its hash.
    pub hash: &'a str,
    /// Its epoch, for a network whose rule changed at one.
    pub epoch: Option<i64>,
    /// Its time, for a network whose rule changed at one.
    pub time: Option<&'a str>,
}

/// A verdict with its reason.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Answer {
    /// The verdict.
    pub verdict: Verdict,
    /// Why.
    pub reason: &'static str,
    /// The regime that was applied.
    pub regime: Option<&'static str>,
    /// The position whose evidence decided.
    pub via: Option<i64>,
    /// Why depth was used, and how deep the block is.
    pub depth: Option<(&'static str, Option<i64>)>,
    /// `available`, `pending` or `unknown`: receipts, where they come after finality.
    pub receipts: Option<&'static str>,
    /// `committed`, `pending` or `unknown`: the state root.
    pub state_root: Option<&'static str>,
    /// The parent block that carries the data.
    pub parent: Option<Reference>,
}
const fn say(verdict: Verdict, reason: &'static str) -> Answer {
    Answer { verdict, reason, regime: None, via: None, depth: None, receipts: None, state_root: None, parent: None }
}
use Verdict::{Finalized, Observed, Orphaned, PolicyDepth, Safe, Unknown};

/// Whether `part` is at least `n/d` of a total that is not zero. The products are exact.
fn at_least(part: u128, total: u128, n: u32, d: u32) -> bool {
    total > 0 && part <= total && BigUint::from(part) * d >= BigUint::from(total) * n
}

/// Judges a block on a network.
///
/// # Errors
/// When the block reference or the policy depth is malformed, or the regime cannot be told.
pub fn finality_of(network_id: &str, b: &Asked<'_>, ev: &Evidence<'_>, chain: &dyn View) -> Result<Answer> {
    let Ok(profile) = network(network_id) else { return Ok(say(Unknown, "unsupported_network")) };
    if b.position < 0 || b.hash.is_empty() {
        return Err(Error::usage("invalid_block_reference"));
    }
    match chain.hash_at(b.position) {
        None => return Ok(say(Unknown, "position_not_held")),
        Some(held) if held != b.hash => return Ok(say(Orphaned, "not_on_canonical_chain")),
        Some(_) => {}
    }
    let regime = profile.regime_at(Some(b.position), b.epoch, b.time)?;
    let p = b.position;
    let answer = match regime.rule {
        Rule::CheckpointTag => match &ev.finalized {
            Some(f) if !f.on(chain) => say(Unknown, "finalized_reference_not_on_held_chain"),
            Some(f) if p <= f.position => say(Finalized, "at_or_below_finalized_checkpoint"),
            _ if ev.safe.as_ref().is_some_and(|s| s.on(chain) && p <= s.position) => say(Safe, "at_or_below_safe_head"),
            Some(_) => say(Observed, "above_finalized_checkpoint"),
            None => say(Observed, "finalized_head_unavailable"),
        },
        Rule::Milestone => match &ev.milestone {
            None => say(Observed, "no_milestone"),
            Some(m) if !at_least(m.power, m.total, 2, 3) => say(Observed, "milestone_below_two_thirds"),
            Some(m) if !m.block.on(chain) => say(Unknown, "milestone_hash_not_on_held_chain"),
            Some(m) if p <= m.block.position => say(Finalized, "at_or_below_milestone"),
            Some(_) => say(Observed, "above_milestone"),
        },
        Rule::JustifiedPair => {
            // Final: justified, and its direct child is justified. Ancestors follow.
            let justified: Vec<i64> =
                ev.attestations.iter().filter(|a| at_least(a.power, a.total, 2, 3) && a.block.on(chain)).map(|a| a.block.position).collect();
            if let Some(via) = justified.iter().find(|j| **j >= p && j.checked_add(1).is_some_and(|child| justified.contains(&child))) {
                Answer { via: Some(*via), ..say(Finalized, "justified_with_justified_child") }
            } else if justified.contains(&p) {
                say(Observed, "justified_only")
            } else if ev.policy_depth.is_some() {
                depth(p, ev, chain, "fast_finality_absent")?
            } else {
                say(Observed, "not_justified")
            }
        }
        Rule::WorkDepth => depth(p, ev, chain, "proof_of_work")?,
        Rule::RootedSlot => match &ev.rooted {
            None => say(Observed, "no_rooted_slot"),
            Some(r) if !r.on(chain) => say(Unknown, "root_not_on_held_chain"),
            Some(r) if p <= r.position => say(Finalized, "at_or_below_rooted_slot"),
            Some(_) => say(Observed, "above_rooted_slot"),
        },
        Rule::Certificate => {
            // 80% of the stake in one round, or 60% in each of two rounds. The ancestors of a final block are final with it.
            let has = |round: Option<u128>, percent, total| round.is_some_and(|r| at_least(r, total, percent, 100));
            let judge = |c: &Certificate| {
                let t = c.total_stake;
                let reason = if has(c.round_one, 80, t) {
                    "fast_certificate"
                } else if has(c.round_one, 60, t) && has(c.round_two, 60, t) {
                    "two_round_certificate"
                } else {
                    return None;
                };
                Some(Answer { via: Some(c.block.position), ..say(Finalized, reason) })
            };
            ev.certificates
                .iter()
                .filter(|c| c.block.position >= p && c.block.on(chain))
                .find_map(judge)
                .unwrap_or(say(Observed, "no_finalization_certificate"))
        }
        Rule::Acceptance => match &ev.last_accepted {
            None => say(Unknown, "last_accepted_unavailable"),
            Some(a) if !a.on(chain) => say(Unknown, "last_accepted_not_on_held_chain"),
            Some(a) if p > a.position => say(Observed, "not_accepted"),
            Some(_) if regime.id == "snowman-synchronous" => {
                Answer { receipts: Some("available"), state_root: Some("committed"), ..say(Finalized, "accepted") }
            }
            Some(_) => {
                let reached = |r: &Option<Reference>, yes| r.as_ref().map_or("unknown", |r| if r.on(chain) && p <= r.position { yes } else { "pending" });
                Answer {
                    receipts: Some(reached(&ev.last_executed, "available")),
                    state_root: Some(reached(&ev.last_settled, "committed")),
                    ..say(Finalized, "accepted")
                }
            }
        },
        Rule::ParentDerived => parent_derived(p, ev, chain),
    };
    Ok(Answer { regime: Some(regime.id), ..answer })
}

fn parent_derived(p: i64, ev: &Evidence<'_>, chain: &dyn View) -> Answer {
    let mut covering = ev.batches.iter().filter(|x| (x.first..=x.last).contains(&p));
    let Some(batch) = covering.next() else { return say(Observed, "not_in_a_posted_batch") };
    if covering.any(|other| other != batch) {
        return say(Unknown, "batch_evidence_conflict");
    }
    let Some(last_hash) = &batch.last_hash else { return say(Unknown, "batch_hash_missing") };
    if chain.hash_at(batch.last) != Some(last_hash) {
        return say(Unknown, "batch_does_not_match_held_l2_chain");
    }
    let Some(l1) = &ev.parent else { return say(Unknown, "l1_view_unavailable") };
    if !batch.parent.on(l1.chain) {
        return say(Unknown, "batch_block_not_on_l1_canonical_chain");
    }
    if l1.finalized.as_ref().is_some_and(|r| !r.on(l1.chain)) {
        return say(Unknown, "l1_finalized_reference_not_on_held_chain");
    }
    let within = |r: &Option<Reference>| r.as_ref().is_some_and(|r| r.on(l1.chain) && batch.parent.position <= r.position);
    let (verdict, reason) = if within(&l1.finalized) {
        (Finalized, "batch_in_finalized_l1_block")
    } else if within(&l1.safe) {
        (Safe, "batch_in_safe_l1_block")
    } else {
        (Observed, "batch_posted_l1_not_safe")
    };
    Answer { parent: Some(batch.parent.clone()), ..say(verdict, reason) }
}

fn depth(p: i64, ev: &Evidence<'_>, chain: &dyn View, basis: &'static str) -> Result<Answer> {
    let of = |verdict, reason, confirmations| Answer { depth: Some((basis, confirmations)), ..say(verdict, reason) };
    let Some(policy) = ev.policy_depth else { return Ok(of(Observed, "no_depth_policy", None)) };
    if policy < 1 {
        return Err(Error::usage("invalid_policy_depth"));
    }
    let Some(tip) = ev.tip.as_ref().filter(|t| t.on(chain)) else { return Ok(of(Unknown, "tip_not_on_held_chain", None)) };
    if tip.position < p {
        return Ok(of(Unknown, "tip_below_requested_block", None));
    }
    let confirmations = (tip.position - p).saturating_add(1); // neither one is negative
    Ok(if confirmations >= policy { of(PolicyDepth, "probabilistic", Some(confirmations)) } else { of(Observed, "below_policy_depth", Some(confirmations)) })
}
