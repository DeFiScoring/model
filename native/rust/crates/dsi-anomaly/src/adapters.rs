//! Conversions for the neighbouring modules: alert ledger, bitemporal reads,
//! ingestion ledger, canonical replay and shared evidence. They return plain
//! data, so this crate does not depend on those modules. Tests run them against
//! the real ones where a Rust version exists.
use crate::classify::Category;
use crate::engine::{Decided, Event};
use crate::observation::{Basis, Block, Chain, ChainEvent, Draft, Record, Status, Time};
use crate::{Error, Result};
use dsi_replay::canonical::digest;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

/// Neighbours use whole seconds. Rounding up never makes a fact known earlier than it was.
const fn second(t: Time) -> Time {
    Time::at(-(-t.ms).div_euclid(1_000) * 1_000)
}

/// An alert rule for one subject and category: it opens on two verdicts in a row and closes on two without.
#[must_use]
pub fn alert_rule(subject: &str, category: Category) -> Value {
    json!({
        "id": format!("anomaly:{subject}:{category}"), "tenant": "synthetic", "subject": subject, "direction": "above", "trigger": "0.5", "clear": "0.5",
        "grace_s": 300, "dwell": { "breach": { "ticks": 2, "secs": 0 }, "clear": { "ticks": 2, "secs": 0 } },
    })
}
/// What one event says about one tick of one subject.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Word {
    /// `network|subject|metric`.
    pub subject: String,
    /// The tick.
    pub at: Time,
    /// When it was said.
    pub known_by: Time,
    /// The main explanation.
    pub category: Category,
    /// The further ones.
    pub beside: Vec<Category>,
}
/// The words of events. A restatement that could not be recomputed says nothing.
#[must_use]
pub fn words(events: &[Event]) -> Vec<Word> {
    let one = |e: &Event| {
        let (at, known_by, category, findings) = match e {
            Event::Verdict(v) => (v.verdict.at, v.verdict.known_by, v.verdict.finding.category, &v.verdict.findings),
            Event::Restatement(r) => (r.at?, r.known_by, r.after.as_ref()?.category, &r.after.as_ref()?.findings),
        };
        Some(Word { subject: e.subject().to_owned(), at, known_by, category, beside: findings.iter().map(|f| f.category).collect() })
    };
    events.iter().filter_map(one).collect()
}
/// One reading for the alert ledger.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Reading {
    /// The tick.
    pub at: Time,
    /// When it was said.
    pub known_at: Time,
    /// A restatement is a later revision of its tick.
    pub revision: i64,
    /// 1 while the category holds, 0 otherwise. None in a gap.
    pub value: Option<&'static str>,
    /// The state of the value.
    pub status: Status,
}
/// Words as readings for the alert ledger. An abstention is a gap: it neither raises nor clears an alert.
///
/// # Errors
/// For a category that names nothing.
pub fn alert_readings(words: &[Word], subject: &str, category: Category) -> Result<Vec<Reading>> {
    if !category.attributes() {
        return Err(Error::usage("category_cannot_alert"));
    }
    let mut revision: BTreeMap<i64, i64> = BTreeMap::new();
    let one = |w: &Word| {
        let next = revision.entry(w.at.ms).or_insert(-1);
        *next += 1;
        let held = w.category == category || w.beside.contains(&category);
        let (value, status) = match held {
            true => (Some("1"), Status::Observed),
            false if w.category.abstains() => (None, Status::Unavailable),
            false => (Some("0"), Status::ObservedZero),
        };
        Reading { at: second(w.at), known_at: second(w.known_by), revision: *next, value, status }
    };
    Ok(words.iter().filter(|w| w.subject == subject).map(one).collect())
}
/// One rule with its readings, for each subject and category that ever held.
///
/// # Errors
/// Never.
pub fn alert_histories(words: &[Word]) -> Result<Vec<(Value, Vec<Reading>)>> {
    let subjects: BTreeSet<&str> = words.iter().map(|w| w.subject.as_str()).collect();
    let mut out = vec![];
    for subject in subjects {
        for category in Category::ALL.iter().copied().filter(|c| c.attributes()) {
            let readings = alert_readings(words, subject, category)?;
            if readings.iter().any(|r| r.value == Some("1")) {
                out.push((alert_rule(subject, category), readings));
            }
        }
    }
    Ok(out)
}

/// One reading for a bitemporal read. None when it carries no value or its clock is impossible.
#[must_use]
pub fn to_validation_observation(r: &Record) -> Option<Value> {
    let o = r.reading()?;
    let value = o.value.as_ref()?;
    if o.effective_at.ms % 1_000 != 0 || o.effective_at.ms > o.first_known_at.ms {
        return None;
    }
    Some(json!({
        "id": o.id, "entity": format!("{}|{}", o.subject_key(), o.provider), "field": o.metric, "value": value, "unit": o.unit,
        "as_of": Time::at(o.effective_at.ms), "known_at": second(o.first_known_at), "source": o.provider, "revision": o.revision,
    }))
}
/// One item for the ingestion ledger. Its revisions start at 1 and it has no status for an affirmed quiet period.
///
/// # Errors
/// For a chain record.
pub fn to_ledger_item(r: &Record, licence: &str, owner: &str) -> Result<Value> {
    let o = r.reading().ok_or(Error::usage("not_an_observation"))?;
    let quiet = o.status == Status::NoActivity;
    let status = if quiet { Status::Missing } else { o.status };
    let reason = o.missing_reason.as_deref().map(|why| if quiet { "no_activity" } else { why });
    Ok(json!({
        "source_id": o.provider, "partition": o.network, "subject_id": o.subject, "event_id": o.metric, "observed_at": o.effective_at,
        "source_revision": o.revision + 1, "status": status, "value": o.value, "reason": reason.filter(|_| o.value.is_none()), "raw_digest": r.digest(),
        "chain_ref": o.block.as_ref().map(|b| json!({ "network": o.network, "position": b.number, "hash": b.hash })),
        "upstream_group": o.upstream, "licence": licence, "owner": owner,
    }))
}
/// A reorganization that a canonical replay found.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Found {
    /// The last common block.
    pub ancestor: i64,
    /// Blocks that left.
    pub orphaned: Vec<String>,
    /// The last block that came.
    pub block: Block,
    /// All blocks that came.
    pub replaced_by: Vec<String>,
    /// When the replay knew it.
    pub known_at: Time,
}
/// The same as a chain record. The replay followed hash-linked headers, so the
/// basis is `linked`. A halt is not converted: a stopped projection proves
/// nothing about the chain.
///
/// # Errors
/// When the result is not a valid record.
pub fn chain_record(f: &Found, network: &str, source: &str, upstream: Option<&str>) -> Result<Record> {
    let name = digest(&json!([network, f.ancestor, f.orphaned, f.replaced_by]))?;
    let c = Draft::Chain(Chain {
        id: format!("chain.replay.reorg.{}", &name[..24]),
        network: network.to_owned(),
        event: ChainEvent::Reorg,
        source: source.to_owned(),
        upstream: upstream.map(str::to_owned),
        basis: Basis::Linked,
        block: f.block.clone(),
        ancestor: Some(f.ancestor),
        orphaned: f.orphaned.clone(),
        effective_at: f.known_at,
        collected_at: f.known_at,
        first_known_at: f.known_at,
    });
    c.read().map_err(|field| Error::usage("bad_anomaly_record").with(field))
}
/// A verdict as shared evidence. It stays a candidate: nothing here admits it.
///
/// # Errors
/// When it does not meet the shared contract.
pub fn to_evidence(d: &Decided) -> Result<Value> {
    let f = &d.verdict.finding;
    let parents: BTreeSet<&str> = f.evidence.iter().map(|e| e.id.as_str()).collect();
    let cause = f.cause.map_or(String::new(), |c| format!(" ({c})"));
    let e = json!({
        "schema": "dsi.evidence.v1", "id": format!("anomaly.{}", d.digest), "kind": "computation", "trust": "deterministic", "admission": "candidate",
        "classification": "public", "summary": format!("Synthetic anomaly verdict: {}{cause}", f.category), "content_digest": d.digest, "citations": [],
        "produced_by": { "id": "dsi.anomalies", "role": "data-integrity-analyst", "kind": "tool" }, "produced_at": d.verdict.at,
        "parents": parents.into_iter().take(64).collect::<Vec<_>>(),
    });
    dsi_contracts::contract::assert_contract("evidence", &e).map_err(|_| Error::usage("contract_violation").with("evidence"))?;
    Ok(e)
}
