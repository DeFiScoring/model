//! Who can change a contract and when, and what a review still covers: `dsi-risk` and `dsi-assurance`.
use super::{Context, Outcome, input, json, stated, whole};
use dsi_assurance::checklist::gap_report;
use dsi_assurance::completeness::Withdrawal;
use dsi_assurance::records::{Register, Surface};
use dsi_replay::{Error, Result};
use dsi_risk::mechanics::governance::{self, Operation, Path};
use serde::Deserialize;
use serde_json::{Value, json as object};
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lock {
    operation: Operation,
    min_delay: u64,
}
pub(crate) fn timelock(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Lock = input(v)?;
    stated(&v["operation"], &["scheduled_at", "executed_at", "cancelled_at"])?;
    let now = u64::try_from(c.seconds()).map_err(|_| Error::usage("as_of_malformed"))?;
    let (stage, ready_at) = governance::operation_state(&q.operation, now, q.min_delay)?;
    Ok(Outcome::Calculated(object!({ "stage": json(&stage)?, "ready_at": ready_at })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Exit {
    paths: Vec<Path>,
    exit_seconds: u64,
    notice_seconds: u64,
}
pub(crate) fn exit_window(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Exit = input(v)?;
    let w = governance::exit_window(&q.paths, q.exit_seconds, q.notice_seconds)?;
    // The spare time is a difference of two seconds and can be larger than a JSON number.
    let out = object!({
        "state": w.state, "needed": w.needed.to_string(), "shortest": w.shortest.as_ref().map(|s| object!({ "id": s.id, "delay": s.delay.to_string() })),
        "spare": w.spare.map(|x| x.to_string()), "unknown": w.unknown, "without_delay": w.without_delay,
    });
    Ok(if w.unknown.is_empty() { Outcome::Calculated(out) } else { Outcome::Partial(out, "delay_unknown") })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Proposal {
    id: String,
    surface: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Review {
    records: Vec<Value>,
    claim_id: String,
    #[serde(default)]
    withdrawn: Vec<Withdrawal>,
    governance_proposal: Option<Proposal>,
}
pub(crate) fn assurance_claim(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Review = input(v)?;
    let mut register = Register::new();
    for r in &q.records {
        register.add(r)?;
    }
    let view = register.view(&c.as_of)?;
    let answer = view.evaluate(&q.claim_id, &c.as_of)?;
    if answer.state == "unknown_claim" {
        return Ok(Outcome::Abstained("claim_unknown"));
    }
    let chain = c.chain()?;
    let p = view.project(&q.claim_id, chain, &c.as_of, &q.withdrawn)?;
    let mut out = json(&answer)?;
    out["completeness"] = object!({
        "schema": p.schema, "statement": json(&p.statement)?, "because": p.because, "compared": json(&p.compared)?, "missing": p.missing,
        "contradicted": p.contradicted, "unrecorded_dependencies": p.unrecorded_dependencies, "citations": json(&p.citations)?, "answer_digest": p.answer_digest,
    });
    if !q.withdrawn.is_empty() {
        out["completeness"]["withdrawn_evidence"] = json(&p.withdrawn_evidence)?;
    }
    if let (Some(proposal), Some(report)) = (q.governance_proposal, &p.report) {
        let surface = Surface::ALL.iter().find(|s| s.name() == proposal.surface).ok_or_else(|| Error::usage("bad_surface"))?;
        out["governance_timeline"] = json(&view.governance_timeline(chain, &report.deployment_id, *surface, &proposal.id, &c.as_of, &q.withdrawn)?)?;
    }
    // An answer such as `expired` is whole. `applies` is not when something was not compared, or when two records differ.
    Ok(match p.because {
        _ if !p.withdrawn_evidence.is_empty() && answer.state == "applies" => Outcome::Partial(out, "evidence_withdrawn"),
        _ if !p.missing.is_empty() => Outcome::Partial(out, "comparison_incomplete"),
        Some(why) if answer.state == "applies" => Outcome::Partial(out, why),
        _ => Outcome::Calculated(out),
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Held {
    deployment_id: String,
    held: BTreeMap<String, Option<String>>,
    max_age_days: u32,
}
pub(crate) fn assurance_gaps(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Held = input(v)?;
    whole(&gap_report(&q.deployment_id, &q.held, &c.as_of, q.max_age_days)?)
}
