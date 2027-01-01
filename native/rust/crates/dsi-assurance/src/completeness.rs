//! How much of a claim was really compared, for a reader that turns it into a sentence.
//!
//! [`crate::evaluate`] gives `applies` when nothing speaks against a claim. That
//! includes a deployment whose source or compiler nobody recorded. This module
//! gives one row for each part of the comparison, and one [`Statement`] that says
//! how far a sentence may go. It has its own `schema`, and it does not change the
//! answer or its digest. No statement says that a protocol is safe.
use crate::evaluate::{Answer, Cause, LIMITATION, Pending, Reason, State, closure, code_intervals};
use crate::records::{Change, Claim, ClaimType, Code, Compiler, Confidence, Deployment, Record, Register, Stage, Surface, View, words};
use crate::{Error, Result};
use dsi_replay::canonical::{compare, digest};
use dsi_replay::evidence::instant;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// The version of the shape and of the rules. Both change it.
pub const SCHEMA: &str = "dsi.assurance-completeness.v1";

words! {
    /// How far a sentence about the claim may go. The first one that fits is given.
    Statement {
        /// The register does not hold the claim, so there is nothing to say.
        Unavailable = "unavailable",
        /// Something contradicts it, it is not in force, or its evidence was withdrawn. Say only why.
        Withheld = "withheld",
        /// Too little is recorded to know which code was reviewed or which one runs.
        Unverified = "unverified",
        /// A person has to look at the reasons first.
        ReviewRequired = "review_required",
        /// Nothing speaks against it, and the missing parts have to be named.
        Incomplete = "incomplete",
        /// Every part was compared and is equal. It holds for the stated scope and period only.
        CompleteWithinScope = "complete_within_scope",
    }
}
words! {
    /// What became of one part of the comparison.
    Status {
        /// Both sides are recorded and equal.
        Matched = "matched",
        /// Both sides are recorded and not equal.
        Differs = "differs",
        /// The report does not state it.
        MissingInReport = "missing_in_report",
        /// Nobody recorded it for the deployed code.
        MissingInDeployment = "missing_in_deployment",
        /// Neither side has it.
        MissingInBoth = "missing_in_both",
    }
}
/// One part of the comparison.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Row {
    /// What was compared.
    pub field: &'static str,
    /// What came out.
    pub status: Status,
    /// What the report says. For `chain_id` it is the chain of the question, because a report has no field for it.
    pub reviewed: Option<String>,
    /// What is recorded for the code in force.
    pub deployed: Option<String>,
}
/// A source that can no longer be used.
#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Withdrawal {
    /// Its name, as records cite it.
    pub source: String,
    /// When a reader could know.
    pub known_at: String,
}
/// A record that was used and cites a withdrawn source.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize)]
pub struct Lost {
    /// The record.
    pub record_id: String,
    /// The source.
    pub source: String,
}
/// Where a part of the answer was read.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Citation {
    /// The record.
    pub record_id: String,
    /// Its revision.
    pub revision: i64,
    /// Digest of the whole record.
    pub digest: String,
    /// The sources that it names.
    pub sources: Vec<String>,
    /// When it happened.
    pub effective_at: String,
    /// When it became known.
    pub known_at: String,
}

/// One recorded stage with the original confidence and exact source revision.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct GovernanceEvent {
    /// What the record says happened.
    pub stage: Stage,
    /// Standing of that observation.
    pub confidence: Confidence,
    /// Record, revision, digest, sources and both times.
    pub citation: Citation,
}

/// Observations for one proposal within one deployment and control surface.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct GovernanceTimeline {
    /// Shape of this evidence projection.
    pub schema: &'static str,
    /// Chain on which the subject was checked.
    pub chain_id: String,
    /// Name of the deployment.
    pub deployment_id: String,
    /// Control surface under review.
    pub surface: Surface,
    /// Proposal reference scoped to the deployment and surface.
    pub proposal_id: String,
    /// Cutoff for events in force.
    pub effective_at: String,
    /// Cutoff for records and withdrawals.
    pub known_at: String,
    /// `recorded`, `unavailable` or `withheld`. Recorded events do not prove complete coverage.
    pub status: &'static str,
    /// Why the result is unavailable or withheld.
    pub reason: Option<&'static str>,
    /// Verified deployment record at the cutoff.
    pub deployment: Option<Citation>,
    /// Observations in effective order, with their original standing.
    pub events: Vec<GovernanceEvent>,
    /// Source withdrawals that affect the deployment or its recorded stages.
    pub withdrawn_evidence: Vec<Lost>,
}

/// What the claim says about itself.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Report {
    /// Its revision.
    pub revision: i64,
    /// The contract that was reviewed.
    pub deployment_id: String,
    /// The names of what was reviewed.
    pub covers: Vec<String>,
    /// The end of its period.
    pub valid_until: Option<String>,
    /// `by_somebody_else`, `by_the_team` or `not_stated`. A proof does not say who made it.
    pub independence: &'static str,
    /// How many findings have each status. A status without a finding is left out.
    pub findings: BTreeMap<&'static str, usize>,
}
/// How far a sentence may go, with everything that it has to name.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Projection {
    /// [`SCHEMA`]. A reader that does not know it has to refuse.
    pub schema: &'static str,
    /// The claim that was asked for.
    pub claim_id: String,
    /// The chain of the question.
    pub chain_id: String,
    /// The moment that was asked about.
    pub effective_at: String,
    /// What the reader could know.
    pub known_at: String,
    /// How far a sentence may go.
    pub statement: Statement,
    /// Why it goes no further. Nothing only with `complete_within_scope`.
    pub because: Option<&'static str>,
    /// The state of the unchanged answer.
    pub state: &'static str,
    /// Digest of the unchanged answer.
    pub answer_digest: String,
    /// `not_compared` of the unchanged answer. It stays empty where the comparison ended early, so read `missing`.
    pub not_compared: Vec<&'static str>,
    /// Every part of the comparison, always all of them.
    pub compared: Vec<Row>,
    /// Everything that nobody recorded. A sentence has to name each.
    pub missing: Vec<&'static str>,
    /// Parts where both sides are recorded and not equal.
    pub contradicted: Vec<&'static str>,
    /// Subjects that the contract or the claim relies on and that have no record, sorted.
    pub unrecorded_dependencies: Vec<String>,
    /// Records that were used and cite a withdrawn source.
    pub withdrawn_evidence: Vec<Lost>,
    /// What the claim says about itself.
    pub report: Option<Report>,
    /// Every reason of the unchanged answer, worst first.
    pub reasons: Vec<Reason>,
    /// Changes that are announced and not in force.
    pub pending_changes: Vec<Pending>,
    /// `not_recorded`, `disputed`, `paused` or `unpaused`.
    pub pause_state: &'static str,
    /// The claim, the contract, the code in force and every record behind a reason, by name.
    pub citations: Vec<Citation>,
    /// [`LIMITATION`]. It belongs to every sentence.
    pub limitation: &'static str,
}

fn row(field: &'static str, reviewed: Option<String>, deployed: Option<String>) -> Row {
    let status = match (&reviewed, &deployed) {
        (Some(a), Some(b)) if a == b => Status::Matched,
        (Some(_), Some(_)) => Status::Differs,
        (None, Some(_)) => Status::MissingInReport,
        (Some(_), None) => Status::MissingInDeployment,
        (None, None) => Status::MissingInBoth,
    };
    Row { field, status, reviewed, deployed }
}
fn rows(chain_id: &str, claim: &Claim, deployed: Option<&Deployment>, code: Option<&Code>) -> Vec<Row> {
    let name = deployed.and_then(|d| d.component.clone());
    let same = name.clone().filter(|n| claim.components.contains(n));
    let (scope, theirs) = (&claim.scope, code.and_then(|c| c.compiler.as_ref()));
    let ours = scope.compiler.as_ref();
    let compiler = |field, get: fn(&Compiler) -> Option<String>| row(field, ours.and_then(get), theirs.and_then(get));
    vec![
        row("chain_id", Some(chain_id.to_owned()), deployed.and_then(|d| d.chain_id.clone())),
        row("component", same.or_else(|| Some(claim.components.join(", "))), name),
        row("code_hash", scope.hash.clone(), code.and_then(|c| c.hash.clone())),
        row("source_revision", scope.source_revision.clone(), code.and_then(|c| c.source_revision.clone())),
        compiler("compiler.version", |c| c.version.clone()),
        compiler("compiler.optimizer_runs", |c| c.optimizer_runs.map(|n| n.to_string())),
        compiler("compiler.evm_version", |c| c.evm_version.clone()),
        compiler("compiler.settings_digest", |c| c.settings_digest.clone()),
    ]
}
fn report(r: &Record, claim: &Claim) -> Report {
    let independence = match claim.claim_type {
        ClaimType::Audit => "by_somebody_else",
        ClaimType::InternalReview => "by_the_team",
        ClaimType::FormalVerification => "not_stated",
    };
    let mut findings = BTreeMap::new();
    for f in &claim.findings {
        *findings.entry(f.status.name()).or_default() += 1;
    }
    let (covers, valid_until) = (claim.components.clone(), claim.valid_until.clone());
    Report { revision: r.revision, deployment_id: claim.deployment_id.clone(), covers, valid_until, independence, findings }
}
fn citation(r: &Record) -> Citation {
    Citation {
        record_id: r.id.clone(),
        revision: r.revision,
        digest: r.digest.clone(),
        sources: r.evidence.clone(),
        effective_at: r.effective_at.clone(),
        known_at: r.known_at.clone(),
    }
}
fn known_withdrawals(withdrawn: &[Withdrawal], known: i64) -> Result<BTreeSet<&str>> {
    let mut gone = BTreeSet::new();
    for w in withdrawn {
        if w.source.is_empty() {
            return Err(Error::usage("withdrawal_source_required"));
        }
        if instant(&w.known_at).map_err(|_| Error::usage("bad_time"))? <= known {
            gone.insert(w.source.as_str());
        }
    }
    Ok(gone)
}

fn lost<'a>(record: &'a Record, gone: &'a BTreeSet<&str>) -> impl Iterator<Item = Lost> + 'a {
    record.evidence.iter().filter(|s| gone.contains(s.as_str())).map(|s| Lost { record_id: record.id.clone(), source: s.clone() })
}

/// What the parts add up to. The order of the rules is the order of [`Statement`].
fn conclude(p: &Projection) -> (Statement, Option<&'static str>) {
    let first = p.reasons.first();
    let blocked = |r: &&Reason| {
        matches!(r.state, State::NotYetEffective | State::Withdrawn | State::Invalidated | State::Disputed) || r.cause == Cause::ChangeHistoryInconsistent
    };
    if p.report.is_none() {
        (Statement::Unavailable, Some("claim_unknown"))
    } else if let Some(r) = first.filter(blocked) {
        (Statement::Withheld, Some(r.cause.name()))
    } else if !p.withdrawn_evidence.is_empty() {
        (Statement::Withheld, Some("evidence_withdrawn"))
    } else if !p.contradicted.is_empty() {
        (Statement::Withheld, Some("records_contradict"))
    } else if let Some(r) = first {
        let to = if r.state == State::Unverified { Statement::Unverified } else { Statement::ReviewRequired };
        (to, Some(r.cause.name()))
    } else if !p.missing.is_empty() {
        (Statement::Incomplete, Some("comparison_incomplete"))
    } else {
        (Statement::CompleteWithinScope, None)
    }
}

impl<'a> View<'a> {
    /// Dated evidence for a proposal under the given deployment, chain and surface.
    /// Open observations, conflicts and withdrawn sources remain explicit.
    ///
    /// # Errors
    /// When the chain, proposal reference or time is malformed.
    pub fn governance_timeline(
        &self,
        chain: &str,
        deployment: &str,
        surface: Surface,
        proposal: &str,
        effective_at: &str,
        withdrawn: &[Withdrawal],
    ) -> Result<GovernanceTimeline> {
        if !crate::records::is_chain(chain) {
            return Err(Error::usage("bad_chain"));
        }
        if proposal.is_empty() {
            return Err(Error::usage("bad_proposal"));
        }
        let cut = instant(effective_at).map_err(|_| Error::usage("bad_time"))?;
        let gone = known_withdrawals(withdrawn, self.cut)?;
        let mut timeline = GovernanceTimeline {
            schema: "dsi.assurance-governance-timeline.v1",
            chain_id: chain.into(),
            deployment_id: deployment.into(),
            surface,
            proposal_id: proposal.into(),
            effective_at: effective_at.into(),
            known_at: self.known_at.clone(),
            status: "unavailable",
            reason: Some("deployment_chain_unverified"),
            deployment: None,
            events: vec![],
            withdrawn_evidence: vec![],
        };
        let Some((target, _)) = self.deployment_at(deployment, cut).filter(|(_, d)| d.chain_id.as_deref() == Some(chain)) else { return Ok(timeline) };
        timeline.deployment = Some(citation(target));
        let mut excluded: BTreeSet<_> = lost(target, &gone).collect();
        let mut effective = self.changes_of(&[deployment]);
        effective.retain(|(r, c)| {
            if r.effective > cut || c.confidence == Confidence::Retracted || c.surface != surface || c.proposal_id.as_deref() != Some(proposal) {
                return false;
            }
            let record_lost: Vec<_> = lost(r, &gone).collect();
            let admitted = record_lost.is_empty();
            excluded.extend(record_lost);
            admitted
        });
        effective.sort_by_key(|(r, _)| r.effective);
        let cancellation = effective.iter().find(|(_, c)| c.stage == Stage::Cancelled).map(|(r, _)| r.effective);
        let execution_conflicts = cancellation.is_some_and(|at| effective.iter().any(|(r, c)| c.stage == Stage::Executed && r.effective >= at));
        (timeline.status, timeline.reason) = if !excluded.is_empty() {
            ("withheld", Some("evidence_withdrawn"))
        } else if execution_conflicts {
            ("withheld", Some("execution_after_cancellation"))
        } else if effective.iter().any(|(_, c)| c.confidence == Confidence::Disputed) {
            ("withheld", Some("change_disputed"))
        } else if effective.is_empty() {
            ("unavailable", Some("proposal_not_observed"))
        } else {
            ("recorded", None)
        };
        if !excluded.iter().any(|lost| lost.record_id == target.id) {
            timeline.events = effective.iter().map(|(r, c)| GovernanceEvent { stage: c.stage, confidence: c.confidence, citation: citation(r) }).collect();
        }
        timeline.withdrawn_evidence = excluded.into_iter().collect();
        Ok(timeline)
    }

    /// How far a sentence about the claim may go at `effective_at`, from what this view knows.
    /// A withdrawal that became known later than this view is left out.
    ///
    /// # Errors
    /// When a time or the chain is malformed.
    pub fn project(&self, claim_id: &str, chain_id: &str, effective_at: &str, withdrawn: &[Withdrawal]) -> Result<Projection> {
        if !crate::records::is_chain(chain_id) {
            return Err(Error::usage("bad_chain"));
        }
        let gone = known_withdrawals(withdrawn, self.cut)?;
        let cut = instant(effective_at).map_err(|_| Error::usage("bad_time"))?;
        let answer = self.evaluate(claim_id, effective_at)?;
        let answer_digest = digest(&serde_json::to_value(&answer).map_err(|_| Error::usage("answer_not_json"))?)?;
        let Answer { claim_id, state, reasons, known, .. } = answer;
        let mut p = Projection {
            schema: SCHEMA,
            claim_id,
            chain_id: chain_id.into(),
            effective_at: effective_at.into(),
            known_at: self.known_at.clone(),
            statement: Statement::Unavailable,
            because: None,
            state,
            answer_digest,
            not_compared: vec![],
            compared: vec![],
            missing: vec![],
            contradicted: vec![],
            unrecorded_dependencies: vec![],
            withdrawn_evidence: vec![],
            report: None,
            reasons,
            pending_changes: vec![],
            pause_state: "not_recorded",
            citations: vec![],
            limitation: LIMITATION,
        };
        if let Some(a) = known {
            (p.not_compared, p.pending_changes, p.pause_state) = (a.not_compared, a.pending_changes, a.pause_state);
        }
        if let Some((r, claim)) = self.get(&p.claim_id).and_then(|r| r.claim().map(|c| (r, c))) {
            self.fill(&mut p, r, claim, cut, &gone);
        }
        (p.statement, p.because) = conclude(&p);
        Ok(p)
    }
    fn fill(&self, p: &mut Projection, r: &'a Record, claim: &'a Claim, cut: i64, gone: &BTreeSet<&str>) {
        // A contract that is not there yet is not there, as for the answer itself.
        let at = |id: &str| self.deployment_at(id, cut);
        let target = at(&claim.deployment_id);
        let now = code_intervals(self, &claim.deployment_id, cut).ok().and_then(|all| all.last().copied());
        p.compared = rows(&p.chain_id, claim, target.map(|t| t.1), now.map(|n| n.code));
        let about = report(r, claim);
        p.contradicted = p.compared.iter().filter(|x| x.status == Status::Differs).map(|x| x.field).collect();
        p.missing = p.compared.iter().filter(|x| !matches!(x.status, Status::Matched | Status::Differs)).map(|x| x.field).collect();
        let assumed = claim.assumes.iter().map(|a| a.0.as_str());
        let reach: Vec<&str> = closure(|id| at(id).map(|d| d.1), &claim.deployment_id, assumed).iter().map(|x| x.id).collect();
        // What lies behind a subject without a record cannot be followed.
        p.unrecorded_dependencies = reach.iter().skip(1).filter(|id| at(id).is_none()).map(|id| (*id).to_owned()).collect();
        p.unrecorded_dependencies.sort_by(|a, b| compare(a, b));
        for (gap, field) in [
            (claim.valid_until.is_none(), "valid_until"),
            (about.independence == "not_stated", "independence"),
            (!p.unrecorded_dependencies.is_empty(), "dependencies"),
        ] {
            if gap {
                p.missing.push(field);
            }
        }
        p.report = Some(about);
        let counts = |x: &Record, c: Confidence| c != Confidence::Retracted && x.effective <= cut;
        let changes = self.changes_of(&reach).into_iter().filter(|(x, c): &(&Record, &Change)| counts(x, c.confidence)).map(|x| x.0);
        let incidents = self.incidents_of(&reach).into_iter().filter(|(x, i)| counts(x, i.confidence)).map(|x| x.0);
        let used = reach.iter().filter_map(|id| at(id)).map(|d| d.0).chain([r]).chain(changes).chain(incidents);
        let lost: BTreeSet<_> = used.flat_map(|x| lost(x, gone)).collect();
        p.withdrawn_evidence = lost.into_iter().collect();
        let named = p.reasons.iter().filter_map(|x| self.get(&x.record_id));
        let cited: BTreeMap<&str, &Record> = named.chain([r]).chain(target.map(|t| t.0)).chain(now.map(|n| n.by)).map(|x| (x.id.as_str(), x)).collect();
        p.citations = cited.into_values().map(citation).collect();
        p.citations.sort_by(|a, b| compare(&a.record_id, &b.record_id));
    }
}
/// How far a sentence about the claim may go at `effective_at`, from what was known at `known_at`.
///
/// # Errors
/// When a time or the chain is malformed.
pub fn project(r: &Register, claim_id: &str, chain_id: &str, effective_at: &str, known_at: &str, withdrawn: &[Withdrawal]) -> Result<Projection> {
    r.view(known_at)?.project(claim_id, chain_id, effective_at, withdrawn)
}
