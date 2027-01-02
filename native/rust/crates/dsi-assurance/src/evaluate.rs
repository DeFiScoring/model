//! Whether a claim still applies, with every reason.
//!
//! `applies` says only that the reviewed code is the code in force, inside its
//! stated scope and period, and that nothing known contradicts that. The first
//! state in [`State::ALL`] that has a reason wins.
use crate::records::{
    Change, Claim, ClaimType, Code, Confidence, Deployment, FindingStatus, Proxy, Record, Register, ReportStatus, Stage, Surface, View, words,
};
use crate::{Error, Result};
use dsi_replay::canonical::compare;
use dsi_replay::evidence::instant;
use serde::Serialize;
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};

/// Shown with every answer.
pub const LIMITATION: &str =
    "Covers the stated scope at the stated version only. It is not a statement that the protocol is safe or that parts outside the scope were reviewed.";
words! {
    /// The answer, worst first.
    State {
        /// Its period has not begun.
        NotYetEffective = "not_yet_effective",
        /// Its author took it back.
        Withdrawn = "withdrawn",
        /// Something that it rests on is no longer so.
        Invalidated = "invalidated",
        /// Sources contradict each other.
        Disputed = "disputed",
        /// Too little is recorded to compare.
        Unverified = "unverified",
        /// A person has to look.
        ReviewRequired = "review_required",
        /// Nothing known speaks against it.
        Applies = "applies",
    }
}
macro_rules! causes {
    ($($(#[$d:meta])* $variant:ident = $text:literal => $state:ident),* $(,)?) => {
        words! {
            /// One reason against a claim.
            Cause { $($(#[$d])* $variant = $text),* }
        }
        impl Cause {
            /// The state that it leads to.
            #[must_use]
            pub const fn state(self) -> State {
                match self { $(Self::$variant => State::$state),* }
            }
        }
    };
}
causes! {
    /// Its period has not begun.
    ReportNotYetEffective = "report_not_yet_effective" => NotYetEffective,
    /// Its author took it back.
    ReportWithdrawn = "report_withdrawn" => Withdrawn,
    /// Other code is in force.
    ImplementationChanged = "implementation_changed" => Invalidated,
    /// Something that the review took as given has changed.
    AssumptionChanged = "assumption_changed" => Invalidated,
    /// Its period is over.
    Expired = "expired" => Invalidated,
    /// A change is contested.
    ChangeDisputed = "change_disputed" => Disputed,
    /// An incident is contested.
    IncidentDisputed = "incident_disputed" => Disputed,
    /// A finding is contested.
    FindingDisputed = "finding_disputed" => Disputed,
    /// A cancelled proposal was executed.
    ExecutionAfterCancellation = "execution_after_cancellation" => Disputed,
    /// Nobody recorded the contract.
    DeploymentUnknown = "deployment_unknown" => Unverified,
    /// Nobody recorded how its code is found.
    ProxyUnresolved = "proxy_unresolved" => Unverified,
    /// The code in force is not known.
    CodeHashUnknown = "code_hash_unknown" => Unverified,
    /// The report does not say which code it read.
    ScopeCodeUnknown = "scope_code_unknown" => Unverified,
    /// The report does not say how the code was built.
    CompilerSettingsUnknown = "compiler_settings_unknown" => Unverified,
    /// The report does not say which source it read.
    SourceRevisionUnknown = "source_revision_unknown" => Unverified,
    /// Something else was reviewed.
    ScopeMismatch = "scope_mismatch" => Unverified,
    /// Nobody recorded the name of the contract.
    ComponentUnknown = "component_unknown" => Unverified,
    /// The report states no period.
    ExpiryUnknown = "expiry_unknown" => Unverified,
    /// The recorded upgrades contradict each other.
    ChangeHistoryInconsistent = "change_history_inconsistent" => Unverified,
    /// An incident happened after the review.
    IncidentAfterReview = "incident_after_review" => ReviewRequired,
    /// A finding is not closed.
    FindingOpen = "finding_open" => ReviewRequired,
    /// Nobody checked a fix.
    RemediationNotReviewed = "remediation_not_reviewed" => ReviewRequired,
    /// Other code was in force for a time.
    RevertedToReviewedCode = "reverted_to_reviewed_code" => ReviewRequired,
    /// Something that the review never mentioned has changed.
    UndeclaredDependencyChanged = "undeclared_dependency_changed" => ReviewRequired,
    /// The list of dependencies was corrected.
    DependencyRecordChanged = "dependency_record_changed" => ReviewRequired,
    /// The reviewer could not know of a change.
    ChangeDisclosedAfterReview = "change_disclosed_after_review" => ReviewRequired,
    /// The reviewer could not know of an incident.
    IncidentDisclosedAfterReview = "incident_disclosed_after_review" => ReviewRequired,
    /// The team reviewed itself.
    NotIndependent = "not_independent" => ReviewRequired,
}

/// One reason, with the record that gives it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Reason {
    /// Why.
    pub cause: Cause,
    /// The state that it leads to.
    pub state: State,
    /// The record.
    pub record_id: String,
    /// When it happened.
    pub effective_at: String,
    /// When it became known.
    pub known_at: String,
    /// The finding, when there is one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub finding: Option<String>,
    /// The part of the scope that does not match.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub field: Option<&'static str>,
    /// What changed.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub surface: Option<Surface>,
    /// How the contract depends on it.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub via: Option<Vec<String>>,
}
impl Reason {
    fn new(cause: Cause, r: &Record) -> Self {
        let state = cause.state();
        Self {
            cause,
            state,
            record_id: r.id.clone(),
            effective_at: r.effective_at.clone(),
            known_at: r.known_at.clone(),
            finding: None,
            field: None,
            surface: None,
            via: None,
        }
    }
    fn part(&self) -> &str {
        self.finding.as_deref().or(self.field).unwrap_or_default()
    }
    fn key(&self) -> (Cause, &str, &str) {
        (self.cause, &self.record_id, self.part())
    }
}
/// A change that is announced and not in force.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Pending {
    /// The record.
    pub record_id: String,
    /// Proposed or queued.
    pub stage: Stage,
    /// What it is about.
    pub surface: Surface,
    /// The contract.
    pub subject_id: String,
}
/// The answer for a claim that is known.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Assessment {
    /// Which revision was read.
    pub claim_revision: i64,
    /// The contract that was reviewed.
    pub deployment_id: String,
    /// The moment that was asked about.
    pub effective_at: String,
    /// What the reader could know.
    pub known_at: String,
    /// What was reviewed.
    pub covers: Vec<String>,
    /// What is deployed.
    pub deployed_component: Option<String>,
    /// Parts of the scope that nobody recorded for the deployed code.
    pub not_compared: Vec<&'static str>,
    /// Announced changes. They alter nothing until they are executed.
    pub pending_changes: Vec<Pending>,
    /// `not_recorded`, `disputed`, `paused` or `unpaused`.
    pub pause_state: &'static str,
    /// [`LIMITATION`].
    pub limitation: &'static str,
}
/// The answer.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Answer {
    /// The claim that was asked for.
    pub claim_id: String,
    /// A name of [`State`], or `unknown_claim`.
    pub state: &'static str,
    /// Every reason, worst first.
    pub reasons: Vec<Reason>,
    /// Only without any reason.
    /// It does not say that everything was compared: read [`crate::completeness`] before you write a sentence.
    pub may_show_as_verified: bool,
    /// Nothing, when the claim is not known.
    #[serde(flatten)]
    pub known: Option<Assessment>,
}

/// Code that was in force from one moment on.
#[derive(Clone, Copy, Debug)]
pub struct Interval<'a> {
    /// The record that says so: the deployment or an upgrade.
    pub by: &'a Record,
    /// The code.
    pub code: &'a Code,
}
fn in_order<'a>(changes: &[(&'a Record, &'a Change)], cut: i64) -> Vec<(&'a Record, &'a Change)> {
    let done = |(r, c): &&(&Record, &Change)| c.stage == Stage::Executed && c.confidence != Confidence::Retracted && r.effective <= cut;
    let mut out: Vec<_> = changes.iter().filter(done).copied().collect();
    out.sort_by_key(|(r, _)| r.effective); // stable, and the view is sorted by id
    out
}
/// Code in force over time for one contract. It follows a beacon when there is one.
///
/// # Errors
/// The cause that prevents an answer.
pub fn code_intervals<'a>(view: &View<'a>, deployment_id: &str, cut: i64) -> std::result::Result<Vec<Interval<'a>>, Cause> {
    code_history(view, deployment_id, cut).map_err(|problem| problem.cause)
}

struct HistoryProblem<'a> {
    cause: Cause,
    evidence: Option<(&'a Record, &'a Record)>,
}

impl From<Cause> for HistoryProblem<'_> {
    fn from(cause: Cause) -> Self {
        Self { cause, evidence: None }
    }
}

fn conflicting_field<'a, T: PartialEq>(simultaneous: &[(&'a Record, &'a Change)], field: impl Fn(&'a Code) -> Option<T>) -> Option<(&'a Record, &'a Record)> {
    let mut known = simultaneous.iter().filter_map(|&(r, c)| field(&c.new_code).map(|value| (r, value)));
    let (first, value) = known.next()?;
    known.find_map(|(later, other)| (other != value).then_some((first, later)))
}

fn conflicting_metadata<'a>(simultaneous: &[(&'a Record, &'a Change)]) -> Option<(&'a Record, &'a Record)> {
    conflicting_field(simultaneous, |code| code.source_revision.as_deref())
        .or_else(|| conflicting_field(simultaneous, |code| code.compiler.as_ref()?.version.as_deref()))
        .or_else(|| conflicting_field(simultaneous, |code| code.compiler.as_ref()?.optimizer_runs))
        .or_else(|| conflicting_field(simultaneous, |code| code.compiler.as_ref()?.evm_version.as_deref()))
        .or_else(|| conflicting_field(simultaneous, |code| code.compiler.as_ref()?.settings_digest.as_deref()))
}

fn code_history<'a>(view: &View<'a>, deployment_id: &str, cut: i64) -> std::result::Result<Vec<Interval<'a>>, HistoryProblem<'a>> {
    let (mut id, mut seen) = (deployment_id.to_owned(), HashSet::new());
    loop {
        let (r, d) = view.deployment(&id).filter(|(r, _)| r.effective <= cut).ok_or(Cause::DeploymentUnknown)?;
        if d.proxy == Proxy::Unknown {
            return Err(Cause::ProxyUnresolved.into());
        }
        let mut own = in_order(&view.changes_of(&[&id]), cut);
        own.retain(|(_, c)| c.surface == Surface::Implementation);
        let clash = |w: &[(&Record, &Change)]| w[0].0.effective == w[1].0.effective && w[0].1.new_code.hash != w[1].1.new_code.hash;
        if own.first().is_some_and(|(c, _)| c.effective < r.effective) || own.windows(2).any(clash) {
            return Err(Cause::ChangeHistoryInconsistent.into());
        }
        // A partial observation between two contradictory records cannot settle the disagreement.
        for group in own.chunk_by(|a, b| a.0.effective == b.0.effective).filter(|group| group.len() > 1) {
            if let Some(pair) = conflicting_metadata(group) {
                return Err(HistoryProblem { cause: Cause::ChangeHistoryInconsistent, evidence: Some(pair) });
            }
        }
        if let Some(beacon) = &d.beacon_id {
            // When the proxy itself moved, the recorded beacon no longer explains its code.
            if !own.is_empty() || !seen.insert(id) {
                return Err(Cause::ProxyUnresolved.into());
            }
            if let Some((linked, deployment)) = view.deployment(beacon).filter(|(linked, _)| linked.effective <= cut)
                && d.chain_id != deployment.chain_id
            {
                return Err(HistoryProblem { cause: Cause::ProxyUnresolved, evidence: Some((r, linked)) });
            }
            id = beacon.clone();
            continue;
        }
        let first = Interval { by: r, code: &d.code };
        return Ok([first].into_iter().chain(own.into_iter().map(|(by, c)| Interval { by, code: &c.new_code })).collect());
    }
}

/// One subject that a claim depends on.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Reached<'a> {
    pub(crate) id: &'a str,
    /// Position of the subject that names it. `None` for an assumption.
    from: Option<usize>,
}
/// Everything a contract, or anything that a claim assumes, depends on, directly or not. The contract comes first.
pub(crate) fn closure<'a>(deployment: impl Fn(&str) -> Option<&'a Deployment>, start: &'a str, assumed: impl Iterator<Item = &'a str>) -> Vec<Reached<'a>> {
    let (mut found, mut seen) = (vec![Reached { id: start, from: None }], HashSet::from([start]));
    found.extend(assumed.filter(|a| seen.insert(a)).map(|id| Reached { id, from: None }));
    let mut next = 0;
    while let Some(at) = found.get(next) {
        for id in deployment(at.id).into_iter().flat_map(|d| d.depends_on.iter().chain(&d.beacon_id)) {
            if seen.insert(id) {
                found.push(Reached { id, from: Some(next) });
            }
        }
        next += 1;
    }
    found
}
fn path(found: &[Reached<'_>], mut at: usize) -> Vec<String> {
    let mut out = VecDeque::new();
    while let Some(from) = found[at].from {
        out.push_front(found[from].id.to_owned());
        at = from;
    }
    out.into()
}
/// Names of everything that a contract depends on, without the contract itself.
#[must_use]
pub fn dependency_closure<'a>(view: &View<'a>, deployment_id: &'a str, assumed: &[&'a str]) -> Vec<&'a str> {
    closure(|id| view.deployment(id).map(|d| d.1), deployment_id, assumed.iter().copied()).into_iter().skip(1).map(|r| r.id).collect()
}

fn of_the_report(claim: &Claim, r: &Record, cut: i64) -> Vec<Reason> {
    let mut out = vec![];
    let mut add = |cause| out.push(Reason::new(cause, r));
    if r.effective > cut {
        add(Cause::ReportNotYetEffective);
    }
    if claim.report_status == ReportStatus::Withdrawn {
        add(Cause::ReportWithdrawn);
    }
    if claim.scope.source_revision.is_none() {
        add(Cause::SourceRevisionUnknown);
    }
    if !claim.scope.compiler.as_ref().is_some_and(super::records::Compiler::complete) {
        add(Cause::CompilerSettingsUnknown);
    }
    if claim.claim_type == ClaimType::InternalReview {
        add(Cause::NotIndependent);
    }
    match &claim.valid_until {
        None => add(Cause::ExpiryUnknown),
        // The register accepted the time, so it can be read.
        Some(end) if instant(end).is_ok_and(|t| t > cut) => {}
        Some(end) => out.push(Reason { effective_at: end.clone(), ..Reason::new(Cause::Expired, r) }),
    }
    for f in &claim.findings {
        let cause = match f.status {
            FindingStatus::Disputed => Cause::FindingDisputed,
            FindingStatus::Open | FindingStatus::Acknowledged => Cause::FindingOpen,
            FindingStatus::FixedUnreviewed => Cause::RemediationNotReviewed,
            FindingStatus::FixedReviewed => continue,
        };
        out.push(Reason { finding: Some(f.id.clone()), ..Reason::new(cause, r) });
    }
    out
}
/// Which code was reviewed, and whether it is the code in force. Also gives what nobody recorded.
fn of_the_code(view: &View<'_>, claim: &Claim, r: &Record, cut: i64) -> (Vec<Reason>, Vec<&'static str>) {
    let scope = &claim.scope;
    let one = |cause, by| (vec![Reason::new(cause, by)], vec![]);
    let all = match code_history(view, &claim.deployment_id, cut) {
        Err(HistoryProblem { cause, evidence: Some((first, second)) }) => {
            return (vec![Reason::new(cause, first), Reason::new(cause, second)], vec![]);
        }
        Err(HistoryProblem { cause, evidence: None }) => return one(cause, r),
        Ok(all) => all,
    };
    if scope.hash.is_none() {
        return one(Cause::ScopeCodeUnknown, r);
    }
    let Some(now) = all.last() else { return one(Cause::DeploymentUnknown, r) };
    if now.code.hash.is_none() {
        return one(Cause::CodeHashUnknown, now.by);
    }
    if now.code.hash != scope.hash {
        let last = all.iter().rposition(|i| i.code.hash == scope.hash);
        return last.map_or_else(|| one(Cause::ScopeMismatch, now.by), |i| one(Cause::ImplementationChanged, all[i + 1].by));
    }
    let (mut out, mut unread) = (vec![], vec![]);
    if all.windows(2).any(|w| w[0].code.hash != scope.hash && w[1].by.effective > r.effective) {
        out.push(Reason::new(Cause::RevertedToReviewedCode, now.by));
    }
    // Equal code with another stated source or compiler: one of the records is wrong, and nobody has said which.
    let mut compare = |field, known: bool, differs: bool| {
        if !known {
            unread.push(field);
        }
        if differs {
            out.push(Reason { field: Some(field), ..Reason::new(Cause::ScopeMismatch, now.by) });
        }
    };
    let (theirs, ours) = (&now.code.source_revision, &scope.source_revision);
    compare("source_revision", theirs.is_some(), theirs.is_some() && ours.is_some() && theirs != ours);
    let (theirs, ours) = (&now.code.compiler, &scope.compiler);
    compare(
        "compiler",
        theirs.as_ref().is_some_and(super::records::Compiler::complete),
        theirs.as_ref().zip(ours.as_ref()).is_some_and(|(a, b)| a.contradicts(b)),
    );
    (out, unread)
}

impl View<'_> {
    /// Whether the claim applies at `effective_at`, from what this view knows.
    ///
    /// # Errors
    /// When the time is malformed.
    pub fn evaluate(&self, claim_id: &str, effective_at: &str) -> Result<Answer> {
        let cut = instant(effective_at).map_err(|_| Error::usage("bad_time"))?;
        let Some((r, claim)) = self.get(claim_id).and_then(|r| r.claim().map(|c| (r, c))) else {
            return Ok(Answer { claim_id: claim_id.into(), state: "unknown_claim", reasons: vec![], may_show_as_verified: false, known: None });
        };
        let mut reasons = of_the_report(claim, r, cut);
        // The reviewed contract is named. The same bytes under another name are not what the reviewer looked at.
        let target = self.deployment(&claim.deployment_id);
        let component = target.and_then(|(_, d)| d.component.clone());
        if let Some((t, _)) = target {
            match &component {
                None => reasons.push(Reason::new(Cause::ComponentUnknown, t)),
                Some(c) if !claim.components.contains(c) => reasons.push(Reason { field: Some("component"), ..Reason::new(Cause::ScopeMismatch, t) }),
                Some(_) => {}
            }
        }
        let (code, not_compared) = of_the_code(self, claim, r, cut);
        reasons.extend(code);
        let assumed = || claim.assumes.iter().map(|a| a.0.as_str());
        let reach = closure(|id| self.deployment(id).map(|d| d.1), &claim.deployment_id, assumed());
        let subjects: Vec<&str> = reach.iter().map(|x| x.id).collect();
        let mine: Vec<_> = self.changes_of(&subjects);
        self.of_changes(claim, r, cut, &reach, &mine, &mut reasons);
        self.of_incidents(r, cut, &subjects, &mut reasons);
        if let Some((t, d)) = target {
            // What the first revision of the claim could rest on.
            let first = self.register.history(claim_id).first().map_or(r.known, |x| x.known);
            let then = |id: &str| self.register.as_known(id, first).and_then(Record::deployment);
            let names = |d: &Deployment| {
                let mut all = d.depends_on.clone();
                all.sort_unstable();
                (all, d.beacon_id.clone())
            };
            let sorted = |found: Vec<Reached<'_>>| {
                let mut all: Vec<_> = found.iter().map(|x| x.id.to_owned()).collect();
                all.sort_unstable();
                all
            };
            if then(&claim.deployment_id)
                .is_some_and(|old| names(old) != names(d) || sorted(closure(then, &claim.deployment_id, assumed())) != sorted(reach.clone()))
            {
                reasons.push(Reason::new(Cause::DependencyRecordChanged, t));
            }
        }
        let rank = |s: State| State::ALL.iter().position(|x| *x == s);
        let text = |x: &Reason| format!("{}{}{}", x.cause.name(), x.record_id, x.part());
        reasons.sort_by(|a, b| rank(a.state).cmp(&rank(b.state)).then_with(|| compare(&text(a), &text(b))));
        let (pending_changes, pause_state) = announced(claim, &mine, cut);
        Ok(Answer {
            claim_id: claim_id.into(),
            state: reasons.first().map_or(State::Applies, |x| x.state).name(),
            may_show_as_verified: reasons.is_empty(),
            reasons,
            known: Some(Assessment {
                claim_revision: r.revision,
                deployment_id: claim.deployment_id.clone(),
                effective_at: effective_at.into(),
                known_at: self.known_at.clone(),
                covers: claim.components.clone(),
                deployed_component: component,
                not_compared,
                pending_changes,
                pause_state,
                limitation: LIMITATION,
            }),
        })
    }
    /// Whether the reviewer could not have read the record in this form. A revision that this view does not know is not used.
    fn late(&self, r: &Record, claim: &Record) -> bool {
        self.register.as_known(&r.id, claim.effective.min(self.cut)).is_none_or(|then| then.facts != r.facts)
    }
    /// Changes to what the claim assumes, and to dependencies that it never mentioned.
    fn of_changes(&self, claim: &Claim, r: &Record, cut: i64, reach: &[Reached<'_>], mine: &[(&Record, &Change)], out: &mut Vec<Reason>) {
        let place: HashMap<&str, usize> = reach.iter().enumerate().map(|(i, x)| (x.id, i)).collect();
        let assumed: HashSet<(&str, Surface)> = claim.assumes.iter().map(|(s, x)| (s.as_str(), *x)).collect();
        let mut own = HashSet::from([claim.deployment_id.as_str()]);
        let mut at = claim.deployment_id.as_str();
        while let Some(beacon) = self.deployment(at).and_then(|(_, d)| d.beacon_id.as_deref()).filter(|b| own.insert(b)) {
            at = beacon;
        }
        let by_code = |c: &Change| c.surface == Surface::Implementation && own.contains(c.subject_id.as_str()); // judged by its hash
        for (x, c) in in_order(mine, cut) {
            let mut add = |cause, via| out.push(Reason { surface: Some(c.surface), via, ..Reason::new(cause, x) });
            if c.confidence == Confidence::Disputed {
                add(Cause::ChangeDisputed, None);
            } else if x.effective < r.effective {
                if !by_code(c) && self.late(x, r) {
                    add(Cause::ChangeDisclosedAfterReview, None);
                }
            } else if assumed.contains(&(c.subject_id.as_str(), c.surface)) {
                add(Cause::AssumptionChanged, None);
            } else if !by_code(c) {
                add(Cause::UndeclaredDependencyChanged, Some(place.get(c.subject_id.as_str()).map_or_else(Vec::new, |i| path(reach, *i))));
            }
        }
        let valid = |(x, c): &&(&Record, &Change)| c.confidence != Confidence::Retracted && x.effective <= cut;
        let mut executed: HashMap<&str, Vec<&Record>> = HashMap::new();
        for (x, c) in mine.iter().filter(valid).filter(|(_, c)| c.stage == Stage::Executed) {
            c.proposal_id.iter().for_each(|p| executed.entry(p).or_default().push(x));
        }
        for (x, c) in mine.iter().filter(valid).filter(|(_, c)| c.stage == Stage::Cancelled) {
            let after = c.proposal_id.as_ref().and_then(|p| executed.get(p.as_str())).and_then(|all| all.iter().find(|y| y.effective >= x.effective));
            out.extend(after.map(|y| Reason::new(Cause::ExecutionAfterCancellation, y)));
        }
    }
    fn of_incidents(&self, claim: &Record, cut: i64, subjects: &[&str], out: &mut Vec<Reason>) {
        for (x, i) in self.incidents_of(subjects) {
            if i.confidence == Confidence::Retracted || x.effective > cut {
                continue;
            }
            if i.confidence == Confidence::Disputed {
                out.push(Reason::new(Cause::IncidentDisputed, x));
            } else if x.effective >= claim.effective {
                out.push(Reason::new(Cause::IncidentAfterReview, x));
            } else if self.late(x, claim) {
                out.push(Reason::new(Cause::IncidentDisclosedAfterReview, x));
            }
        }
    }
}
/// Announced changes, and whether the contract is paused.
fn announced(claim: &Claim, mine: &[(&Record, &Change)], cut: i64) -> (Vec<Pending>, &'static str) {
    let valid: Vec<_> = mine.iter().filter(|(x, c)| c.confidence != Confidence::Retracted && x.effective <= cut).collect();
    let settled: HashSet<&String> =
        valid.iter().filter(|(_, c)| matches!(c.stage, Stage::Executed | Stage::Cancelled)).filter_map(|(_, c)| c.proposal_id.as_ref()).collect();
    let open = |c: &Change| matches!(c.stage, Stage::Proposed | Stage::Queued) && !c.proposal_id.as_ref().is_some_and(|p| settled.contains(p));
    let pending = valid.iter().filter(|(_, c)| open(c)).map(|(x, c)| Pending {
        record_id: x.id.clone(),
        stage: c.stage,
        surface: c.surface,
        subject_id: c.subject_id.clone(),
    });
    let pauses = valid.iter().filter(|(_, c)| matches!(c.stage, Stage::Paused | Stage::Unpaused) && c.subject_id == claim.deployment_id);
    let last = pauses.max_by_key(|(x, _)| x.effective); // the last of equal ones
    (pending.collect(), last.map_or("not_recorded", |(_, c)| if c.confidence == Confidence::Disputed { "disputed" } else { c.stage.name() }))
}

/// Whether a claim applies at `effective_at`, from what was known at `known_at`.
///
/// # Errors
/// When a time is malformed.
pub fn evaluate(register: &Register, claim_id: &str, effective_at: &str, known_at: &str) -> Result<Answer> {
    register.view(known_at)?.evaluate(claim_id, effective_at)
}

/// Dates of one proposal. A date that nobody recorded stays `None`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Timeline {
    /// Announced.
    pub proposed_at: Option<String>,
    /// Waits for its delay.
    pub queued_at: Option<String>,
    /// In force.
    pub executed_at: Option<String>,
    /// Will not happen.
    pub cancelled_at: Option<String>,
}
/// Collects the dates of one proposal.
#[must_use]
pub fn timeline(view: &View<'_>, proposal_id: &str) -> Timeline {
    let steps: Vec<_> = view
        .records()
        .iter()
        .filter_map(|r| r.change().map(|c| (r, c)))
        .filter(|(_, c)| c.proposal_id.as_deref() == Some(proposal_id) && c.confidence != Confidence::Retracted)
        .collect();
    let at = |stage| steps.iter().find(|(_, c)| c.stage == stage).map(|(r, _)| r.effective_at.clone());
    Timeline { proposed_at: at(Stage::Proposed), queued_at: at(Stage::Queued), executed_at: at(Stage::Executed), cancelled_at: at(Stage::Cancelled) }
}

/// A new reason against a claim, for the owners of dossiers.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Notice {
    /// The claim.
    pub claim_id: String,
    /// Why.
    pub cause: Cause,
    /// The state of the claim now.
    pub state: &'static str,
    /// The record that gives the reason.
    pub record_id: String,
    /// When it happened.
    pub effective_at: String,
    /// When it became known.
    pub known_at: String,
    /// Dossiers that show the claim, sorted.
    pub affected_dossier_ids: Vec<String>,
}
/// Every new reason between two moments. It covers claims that were published in between and claims that were blocked already.
///
/// # Errors
/// When a time is malformed.
pub fn invalidations(register: &Register, from: &str, to: &str, dossiers: &BTreeMap<String, Vec<String>>) -> Result<Vec<Notice>> {
    let (before, after, mut out) = (register.view(from)?, register.view(to)?, vec![]);
    for r in after.records().iter().filter(|r| r.claim().is_some()) {
        let (old, new) = (before.evaluate(&r.id, from)?, after.evaluate(&r.id, to)?);
        let had: HashSet<_> = old.reasons.iter().map(Reason::key).collect();
        for x in new.reasons.iter().filter(|x| x.cause != Cause::ReportNotYetEffective && !had.contains(&x.key())) {
            let mut ids = dossiers.get(&r.id).cloned().unwrap_or_default();
            ids.sort_by(|a, b| compare(a, b));
            out.push(Notice {
                claim_id: r.id.clone(),
                cause: x.cause,
                state: new.state,
                record_id: x.record_id.clone(),
                effective_at: x.effective_at.clone(),
                known_at: x.known_at.clone(),
                affected_dossier_ids: ids,
            });
        }
    }
    Ok(out)
}
