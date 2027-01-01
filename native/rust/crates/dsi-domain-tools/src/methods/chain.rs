//! Blocks and events: `dsi-chain`. The network is always the one of the question.
use super::{Context, Outcome, input, json};
use dsi_chain::finality::{Asked, Batch, Certificate, Evidence, Parent, Reference, Vote, finality_of};
use dsi_chain::history::{Class, Link, completeness};
use dsi_chain::providers::{Report, Verdict, compare_providers};
use dsi_chain::replay::{Limits, Replay, Start, Status, Through};
use dsi_replay::evidence::instant;
use dsi_replay::{Error, Result};
use serde::Deserialize;
use serde_json::{Value, json as object};
use std::collections::{BTreeMap, HashSet};

/// Records of one replay. A longer history goes on from a checkpoint.
const MAX_RECORDS: usize = 200_000;

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct At {
    position: i64,
    hash: String,
}
impl From<At> for Reference {
    fn from(x: At) -> Self {
        Self { position: x.position, hash: x.hash }
    }
}
fn number(s: &str) -> Result<u128> {
    let plain = !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) && (s == "0" || !s.starts_with('0'));
    s.parse().ok().filter(|_| plain).ok_or(Error::usage("input_malformed"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Votes {
    block: At,
    power: String,
    total: String,
}
impl Votes {
    fn read(self) -> Result<Vote> {
        Ok(Vote { power: number(&self.power)?, total: number(&self.total)?, block: self.block.into() })
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Stake {
    block: At,
    #[serde(deserialize_with = "Option::deserialize")]
    round_one: Option<String>,
    #[serde(deserialize_with = "Option::deserialize")]
    round_two: Option<String>,
    total_stake: String,
}
impl Stake {
    fn read(self) -> Result<Certificate> {
        let part = |s: Option<String>| s.as_deref().map(number).transpose();
        Ok(Certificate {
            round_one: part(self.round_one)?,
            round_two: part(self.round_two)?,
            total_stake: number(&self.total_stake)?,
            block: self.block.into(),
        })
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Posted {
    first: i64,
    last: i64,
    #[serde(deserialize_with = "Option::deserialize")]
    last_hash: Option<String>,
    parent: At,
}
/// The parent chain of a layer 2 as it is held.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Below {
    chain: Vec<At>,
    #[serde(deserialize_with = "Option::deserialize")]
    finalized: Option<At>,
    #[serde(deserialize_with = "Option::deserialize")]
    safe: Option<At>,
}
#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Marks {
    finalized: Option<At>,
    safe: Option<At>,
    milestone: Option<Votes>,
    attestations: Vec<Votes>,
    rooted: Option<At>,
    certificates: Vec<Stake>,
    last_accepted: Option<At>,
    last_executed: Option<At>,
    last_settled: Option<At>,
    tip: Option<At>,
    policy_depth: Option<i64>,
    batches: Vec<Posted>,
    parent: Option<Below>,
}
fn held(blocks: Vec<At>) -> Result<BTreeMap<i64, String>> {
    let mut all = BTreeMap::new();
    for b in blocks {
        if all.insert(b.position, b.hash).is_some() {
            return Err(Error::usage("position_listed_twice"));
        }
    }
    Ok(all)
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Question {
    block: At,
    #[serde(deserialize_with = "Option::deserialize")]
    epoch: Option<i64>,
    #[serde(deserialize_with = "Option::deserialize")]
    time: Option<String>,
    /// The canonical blocks that are held.
    chain: Vec<At>,
    marks: Marks,
}
pub(crate) fn finality(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Question = input(v)?;
    let chain = held(q.chain)?;
    let m = q.marks;
    let to = |x: Option<At>| x.map(Reference::from);
    let below = m.parent.map(|p| Ok((held(p.chain)?, to(p.finalized), to(p.safe)))).transpose()?;
    let batches = m.batches.into_iter().map(|b| Batch { first: b.first, last: b.last, last_hash: b.last_hash, parent: b.parent.into() });
    let evidence = Evidence {
        finalized: to(m.finalized),
        safe: to(m.safe),
        milestone: m.milestone.map(Votes::read).transpose()?,
        attestations: m.attestations.into_iter().map(Votes::read).collect::<Result<_>>()?,
        rooted: to(m.rooted),
        certificates: m.certificates.into_iter().map(Stake::read).collect::<Result<_>>()?,
        last_accepted: to(m.last_accepted),
        last_executed: to(m.last_executed),
        last_settled: to(m.last_settled),
        batches: batches.collect(),
        parent: below.as_ref().map(|(chain, finalized, safe)| Parent { chain, finalized: finalized.clone(), safe: safe.clone() }),
        tip: to(m.tip),
        policy_depth: m.policy_depth,
    };
    let asked = Asked { position: q.block.position, hash: &q.block.hash, epoch: q.epoch, time: q.time.as_deref() };
    let a = finality_of(c.chain()?, &asked, &evidence, &chain)?;
    let out = object!({
        "verdict": a.verdict.name(), "reason": a.reason, "regime": a.regime, "via": a.via, "receipts": a.receipts, "state_root": a.state_root,
        "parent": a.parent.map(|p| object!({ "position": p.position, "hash": p.hash })),
        "depth": a.depth.map(|(basis, n)| object!({ "basis": basis, "confirmations": n })),
    });
    Ok(if a.verdict.name() == "unknown" { Outcome::Partial(out, "finality_unknown") } else { Outcome::Calculated(out) })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OneReport {
    provider: String,
    #[serde(deserialize_with = "Option::deserialize")]
    upstream: Option<String>,
    network: String,
    head: At,
    #[serde(deserialize_with = "Option::deserialize")]
    finalized: Option<At>,
    headers: Vec<At>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reports {
    reports: Vec<OneReport>,
    min_independent: usize,
}
pub(crate) fn providers(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Reports = input(v)?;
    let reports: Vec<Report> = q
        .reports
        .into_iter()
        .map(|r| Report {
            provider: r.provider,
            upstream: r.upstream,
            network: r.network,
            head: r.head.into(),
            finalized: r.finalized.map(Into::into),
            headers: r.headers.into_iter().map(Into::into).collect(),
        })
        .collect();
    let x = compare_providers(&reports, c.chain()?, q.min_independent)?;
    let (name, why) = match x.verdict {
        Verdict::FinalizedConflict => ("finalized_conflict", Some("providers_contradict")),
        Verdict::Equivocation => ("equivocation", Some("providers_contradict")),
        Verdict::Fork => ("fork", Some("providers_contradict")),
        Verdict::Insufficient => ("insufficient", Some("too_few_independent_sources")),
        Verdict::Lagging => ("lagging", None),
        Verdict::Agree => ("agree", None),
    };
    let conflicts = x.conflicts.iter().map(|k| {
        let claims: Vec<Value> = k.claims.iter().map(|(hash, who, n)| object!({ "hash": hash, "providers": who, "independent": n })).collect();
        object!({ "position": k.position, "finalized_by": k.finalized_by, "claims": claims })
    });
    let out = object!({
        "verdict": name, "independent_upstreams": x.independent_upstreams, "conflicts": conflicts.collect::<Vec<_>>(), "equivocating": x.equivocating,
        "agreed_to": x.agreed_to.as_ref().map(|(position, hash, n)| object!({ "position": position, "hash": hash, "independent": n })),
        "behind": x.behind.iter().map(|(who, by)| object!({ "provider": who, "by": by })).collect::<Vec<_>>(),
    });
    Ok(why.map_or(Outcome::Calculated(out.clone()), |why| Outcome::Partial(out, why)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Header {
    position: i64,
    hash: String,
    parent: String,
    #[serde(deserialize_with = "Option::deserialize")]
    parent_position: Option<i64>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Range {
    from: i64,
    to: i64,
    headers: Vec<Header>,
    bodies: Vec<String>,
    retained_from: i64,
}
pub(crate) fn history_completeness(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Range = input(v)?;
    let links = q.headers.into_iter().map(|h| Link { position: h.position, hash: h.hash, parent: h.parent, parent_position: h.parent_position });
    let bodies: HashSet<&str> = q.bodies.iter().map(String::as_str).collect();
    let r = completeness(c.chain()?, q.from, q.to, &links.collect::<Vec<_>>(), &bodies, q.retained_from)?;
    let class = |x: Class| match x {
        Class::Complete => "complete",
        Class::HeaderOnly => "header_only",
        Class::Skipped => "skipped",
        Class::Missing => "missing",
        Class::Pruned => "pruned",
    };
    let out = object!({
        "state": r.state, "ranges": r.ranges.iter().map(|(k, from, to)| object!({ "class": class(*k), "from": from, "to": to })).collect::<Vec<_>>(),
        "broken_links": r.broken.iter().map(|(at, parent, held)| object!({ "position": at, "parent": parent, "held": held })).collect::<Vec<_>>(),
    });
    Ok(if r.state == "complete" { Outcome::Calculated(out) } else { Outcome::Partial(out, "history_incomplete") })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Beginning {
    position: i64,
    hash: String,
    #[serde(deserialize_with = "Option::deserialize")]
    total_work: Option<String>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Saved {
    text: String,
    digest: String,
}
#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum End {
    Head,
    Finalized,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Tape {
    /// Either the trusted block, or where an earlier replay stopped.
    #[serde(deserialize_with = "Option::deserialize")]
    start: Option<Beginning>,
    #[serde(deserialize_with = "Option::deserialize")]
    checkpoint: Option<Saved>,
    #[serde(deserialize_with = "Option::deserialize")]
    max_rewind: Option<usize>,
    messages: Vec<Value>,
    through: End,
    return_checkpoint: bool,
}
fn beginning(c: &Context, q: &Tape) -> Result<Replay> {
    let id = c.chain()?;
    match (&q.start, &q.checkpoint, q.max_rewind) {
        (Some(s), None, Some(max_rewind)) => {
            let start = Start { position: s.position, hash: s.hash.clone(), total_work: s.total_work.as_deref().map(number).transpose()? };
            Replay::new(id, start, Limits { max_rewind, max_records: MAX_RECORDS })
        }
        (None, Some(saved), None) => {
            let replay = Replay::restore(&saved.text, &saved.digest, id, MAX_RECORDS)?;
            let observed = c
                .evidence
                .iter()
                .filter(|e| e.basis == crate::call::Basis::Observed && e.chain_id.as_deref() == Some(id) && e.digest == saved.digest)
                .filter_map(|e| instant(&e.observed_at).ok())
                .min()
                .ok_or(Error::refused("checkpoint_evidence_required"))?;
            replay.verify_as_of(observed)?;
            Ok(replay)
        }
        _ => Err(Error::usage("start_or_checkpoint")),
    }
}
/// A message that was seen after the question cannot be a part of its answer.
fn in_time(c: &Context, m: &Value) -> Result<()> {
    for k in ["observed_at", "effective_at"] {
        if m[k].as_str().is_some_and(|t| instant(t).is_ok_and(|t| t > c.now)) {
            return Err(Error::refused("message_after_as_of"));
        }
    }
    Ok(())
}
pub(crate) fn replay(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Tape = input(v)?;
    let mut r = beginning(c, &q)?;
    for m in &q.messages {
        in_time(c, m)?;
        r.apply_json(m)?;
    }
    let s = r.snapshot();
    let through = match q.through {
        End::Head => Through::Head,
        End::Finalized => Through::Finalized,
    };
    let block = |(position, hash): &(i64, String)| object!({ "position": position, "hash": hash });
    let checkpoint = r.checkpoint();
    let mut out = object!({
        "status": r.status().to_value(), "finalized": block(&s.finalized), "orphans": s.orphans, "incidents": json(&s.incidents)?, "projection": null,
        "checkpoint": { "digest": checkpoint.digest, "text": q.return_checkpoint.then_some(checkpoint.text) },
    });
    let p = match r.projection(through) {
        Err(_) => return Ok(Outcome::Partial(out, "replay_halted")),
        Ok(p) => p,
    };
    let balances = p.balances.iter().map(|(account, balance)| object!({ "account": account, "balance": balance.to_string() }));
    out["projection"] = object!({ "complete": p.complete, "tip": block(&p.tip), "balances": balances.collect::<Vec<_>>(), "digest": p.digest });
    Ok(match (p.complete, p.status) {
        (true, _) => Outcome::Calculated(out),
        (false, Status::Halted(_)) => Outcome::Partial(out, "replay_halted"),
        (false, _) => Outcome::Partial(out, "history_incomplete"),
    })
}
