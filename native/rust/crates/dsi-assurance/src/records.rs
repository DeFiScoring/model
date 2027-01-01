//! Versioned records of four kinds, all append-only.
//!
//! A deployment is one contract and how its code is resolved. A change is
//! something proposed, executed, cancelled or paused, and only an execution
//! alters what is in force. A claim is dated evidence about a stated scope. An
//! incident is a published event. Each revision has two times: when it happened
//! and when a reader could know. A correction adds a revision, so an earlier
//! answer never changes.
use crate::{Error, Result};
use dsi_replay::canonical::{canonical, compare, is_safe, sha256, whole};
use dsi_replay::evidence::instant;
use serde::Serialize;
use serde_json::{Map, Value};
use std::collections::{HashMap, HashSet};

macro_rules! words {
    ($(#[$doc:meta])* $name:ident { $($(#[$d:meta])* $variant:ident = $text:literal),* $(,)? }) => {
        $(#[$doc])*
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
        pub enum $name { $($(#[$d])* $variant),* }
        impl $name {
            /// Every value.
            pub const ALL: &[Self] = &[$(Self::$variant),*];
            /// The word in a record.
            #[must_use]
            pub const fn name(self) -> &'static str {
                match self { $(Self::$variant => $text),* }
            }
        }
        impl Serialize for $name {
            fn serialize<S: serde::Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
                s.serialize_str(self.name())
            }
        }
    };
}
pub(crate) use words;
words! {
    /// How the code behind an address is found.
    Proxy {
        /// No proxy.
        None = "none",
        /// The proxy names its code.
        Direct = "direct",
        /// A beacon names the code.
        Beacon = "beacon",
        /// Nobody has recorded it.
        Unknown = "unknown",
    }
}
words! {
    /// What happened to a change.
    Stage {
        /// Announced.
        Proposed = "proposed",
        /// Waits for its delay.
        Queued = "queued",
        /// In force.
        Executed = "executed",
        /// Will not happen.
        Cancelled = "cancelled",
        /// The contract was stopped.
        Paused = "paused",
        /// The contract runs again.
        Unpaused = "unpaused",
    }
}
words! {
    /// What a change or an assumption is about.
    Surface {
        /// The code.
        Implementation = "implementation",
        /// Who controls the proxy.
        Admin = "admin",
        /// Roles.
        AccessControl = "access_control",
        /// Prices.
        Oracle = "oracle",
        /// Bridged assets.
        Bridge = "bridge",
        /// Decisions.
        Governance = "governance",
        /// Market depth.
        Liquidity = "liquidity",
        /// A setting.
        Parameter = "parameter",
    }
}
words! {
    /// The kind of review.
    ClaimType {
        /// By somebody else.
        Audit = "audit",
        /// A proof of stated properties.
        FormalVerification = "formal_verification",
        /// By the team itself.
        InternalReview = "internal_review",
    }
}
words! {
    /// Whether a report still stands.
    ReportStatus {
        /// It does.
        Published = "published",
        /// Its author took it back.
        Withdrawn = "withdrawn",
    }
}
words! {
    /// What became of a finding.
    FindingStatus {
        /// Nothing yet.
        Open = "open",
        /// Accepted as it is.
        Acknowledged = "acknowledged",
        /// Changed, and nobody checked the change.
        FixedUnreviewed = "fixed_unreviewed",
        /// Changed and checked.
        FixedReviewed = "fixed_reviewed",
        /// The team denies it.
        Disputed = "disputed",
    }
}
words! {
    /// How sure the record is.
    Confidence {
        /// A reviewed input states the event is confirmed.
        Confirmed = "confirmed",
        /// An incident was directly reported and awaits verification.
        Observed = "observed",
        /// An incident is inferred from indirect evidence and awaits verification.
        Inferred = "inferred",
        /// Sources contradict each other.
        Disputed = "disputed",
        /// It was wrong.
        Retracted = "retracted",
    }
}

/// Compiler settings. `None` says that the value is not known.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Compiler {
    /// Version.
    pub version: Option<String>,
    /// Runs of the optimizer.
    pub optimizer_runs: Option<i64>,
    /// Target of the compiler.
    pub evm_version: Option<String>,
    /// Digest of all settings.
    pub settings_digest: Option<String>,
}
impl Compiler {
    pub(crate) const fn complete(&self) -> bool {
        self.version.is_some() && self.optimizer_runs.is_some() && self.evm_version.is_some() && self.settings_digest.is_some()
    }
    /// Whether a value that both know is not the same.
    pub(crate) fn contradicts(&self, other: &Self) -> bool {
        fn differ<T: PartialEq>(a: Option<&T>, b: Option<&T>) -> bool {
            a.is_some() && b.is_some() && a != b
        }
        differ(self.version.as_ref(), other.version.as_ref())
            || differ(self.optimizer_runs.as_ref(), other.optimizer_runs.as_ref())
            || differ(self.evm_version.as_ref(), other.evm_version.as_ref())
            || differ(self.settings_digest.as_ref(), other.settings_digest.as_ref())
    }
}
/// Which code is meant. `None` says that the value is not known.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Code {
    /// SHA-256 of the code.
    pub hash: Option<String>,
    /// Revision of its source.
    pub source_revision: Option<String>,
    /// How it was built.
    pub compiler: Option<Compiler>,
}
/// One contract on one chain.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Deployment {
    /// The chain, when somebody recorded it: `eip155:1`.
    pub chain_id: Option<String>,
    /// How its code is found.
    pub proxy: Proxy,
    /// The beacon, exactly when `proxy` is `beacon`.
    pub beacon_id: Option<String>,
    /// The code at the start.
    pub code: Code,
    /// The name of the contract in its source.
    pub component: Option<String>,
    /// Other subjects that it relies on.
    pub depends_on: Vec<String>,
}
/// Something that was proposed, executed, cancelled or paused.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Change {
    /// The contract.
    pub subject_id: String,
    /// What it is about.
    pub surface: Surface,
    /// How far it got.
    pub stage: Stage,
    /// How sure the record is.
    pub confidence: Confidence,
    /// Links the steps of one proposal.
    pub proposal_id: Option<String>,
    /// The code after an upgrade.
    pub new_code: Code,
}
impl Change {
    pub(crate) fn proposal_key(&self) -> Option<(&str, Surface, &str)> {
        self.proposal_id.as_deref().map(|id| (self.subject_id.as_str(), self.surface, id))
    }
}
/// One finding of a review.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Finding {
    /// Its name.
    pub id: String,
    /// What became of it.
    pub status: FindingStatus,
}
/// Dated evidence about a stated scope.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Claim {
    /// The kind of review.
    pub claim_type: ClaimType,
    /// Whether it still stands.
    pub report_status: ReportStatus,
    /// The contract that was reviewed.
    pub deployment_id: String,
    /// The end of its period, or `None` when the report states none.
    pub valid_until: Option<String>,
    /// All findings.
    pub findings: Vec<Finding>,
    /// Subjects and surfaces that the review took as given.
    pub assumes: Vec<(String, Surface)>,
    /// The code that was reviewed.
    pub scope: Code,
    /// The contracts that were reviewed, by name.
    pub components: Vec<String>,
}
/// A published event.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Incident {
    /// How sure the record is.
    pub confidence: Confidence,
    /// Everything that it touched.
    pub subject_ids: Vec<String>,
}
/// What a record is about.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Body {
    /// One contract.
    Deployment(Deployment),
    /// One step of a change.
    Change(Change),
    /// One review.
    Claim(Claim),
    /// One event.
    Incident(Incident),
}
/// One revision of one record.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record {
    /// Its name in every revision.
    pub id: String,
    /// From 1.
    pub revision: i64,
    /// When it happened, as written.
    pub effective_at: String,
    /// When a reader could know, as written.
    pub known_at: String,
    /// `effective_at` in milliseconds.
    pub(crate) effective: i64,
    /// `known_at` in milliseconds.
    pub(crate) known: i64,
    /// Where it was read.
    pub evidence: Vec<String>,
    /// The rest.
    pub body: Body,
    /// Digest of the whole record.
    pub digest: String,
    /// Digest of what it says, without revision, time of knowledge and citations.
    pub(crate) facts: String,
}

/// The form of a chain name: a family and a name in it. It says nothing about support.
pub(crate) fn is_chain(s: &str) -> bool {
    let part = |t: &str, most: usize| (1..=most).contains(&t.len()) && t.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-');
    s.split_once(':').is_some_and(|(family, name)| part(family, 8) && part(name, 32))
}
struct Fields<'a>(&'a Map<String, Value>);
impl<'a> Fields<'a> {
    fn of(v: &'a Value, code: &'static str) -> Result<Self> {
        v.as_object().map(Self).ok_or(Error::usage(code))
    }
    fn only(&self, names: &[&[&str]]) -> Result<()> {
        let known = |k: &String| names.iter().any(|n| n.contains(&k.as_str()));
        self.0.keys().find(|k| !known(k)).map_or(Ok(()), |k| Err(Error::usage("unknown_field").with(k.clone())))
    }
    /// Text that is there and not empty.
    fn text(&self, k: &str, code: &'static str) -> Result<String> {
        self.0.get(k).and_then(Value::as_str).filter(|s| !s.is_empty()).map(Into::into).ok_or(Error::usage(code))
    }
    /// The same, or absent, or `null`.
    fn maybe(&self, k: &str, code: &'static str) -> Result<Option<String>> {
        if self.0.get(k).is_none_or(Value::is_null) { Ok(None) } else { self.text(k, code).map(Some) }
    }
    /// The same, but `null` has to be written.
    fn stated(&self, k: &str, code: &'static str) -> Result<Option<String>> {
        if self.0.contains_key(k) { self.maybe(k, code) } else { Err(Error::usage(code)) }
    }
    fn word<T: Copy>(&self, k: &str, all: &[T], name: fn(T) -> &'static str, code: &'static str) -> Result<T> {
        let s = self.0.get(k).and_then(Value::as_str);
        all.iter().copied().find(|x| Some(name(*x)) == s).ok_or(Error::usage(code))
    }
    fn list(&self, k: &str, code: &'static str) -> Result<&'a [Value]> {
        self.0.get(k).and_then(Value::as_array).map(Vec::as_slice).ok_or(Error::usage(code))
    }
    fn texts(&self, k: &str, code: &'static str) -> Result<Vec<String>> {
        let text = |v: &Value| v.as_str().filter(|s| !s.is_empty()).map(Into::into).ok_or(Error::usage(code));
        self.list(k, code)?.iter().map(text).collect()
    }
    fn hash(&self, k: &str, required: bool) -> Result<Option<String>> {
        let code = "bad_code_hash";
        let h = if required { self.stated(k, code) } else { self.maybe(k, code) }?;
        let hex = |s: &String| s.len() == 64 && s.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
        if h.as_ref().is_none_or(hex) { Ok(h) } else { Err(Error::usage(code)) }
    }
    fn compiler(&self, k: &str) -> Result<Option<Compiler>> {
        let code = "compiler_settings_incomplete";
        let Some(v) = self.0.get(k).filter(|v| !v.is_null()) else { return Ok(None) };
        let c = Fields::of(v, code)?;
        let runs = c.0.get("optimizer_runs").ok_or(Error::usage(code))?;
        let optimizer_runs = if runs.is_null() { None } else { Some(whole(runs).filter(|n| *n >= 0).ok_or(Error::usage(code))?) };
        let out = Compiler {
            version: c.stated("version", code)?,
            optimizer_runs,
            evm_version: c.stated("evm_version", code)?,
            settings_digest: c.stated("settings_digest", code)?,
        };
        c.only(&[&["version", "optimizer_runs", "evm_version", "settings_digest"]])?;
        Ok(Some(out))
    }
}

const COMMON: &[&str] = &["kind", "id", "revision", "effective_at", "known_at", "evidence", "citations"];
fn deployment(f: &Fields<'_>) -> Result<Body> {
    f.only(&[COMMON, &["proxy", "beacon_id", "code_hash", "depends_on", "component", "source_revision", "compiler", "chain_id"]])?;
    let chain_id = f.maybe("chain_id", "bad_chain")?;
    if chain_id.as_deref().is_some_and(|c| !is_chain(c)) {
        return Err(Error::usage("bad_chain"));
    }
    let component = f.maybe("component", "bad_component")?;
    let source_revision = f.maybe("source_revision", "bad_source_revision")?;
    let compiler = f.compiler("compiler")?;
    let proxy = f.word("proxy", Proxy::ALL, Proxy::name, "bad_proxy")?;
    let beacon_id = f.maybe("beacon_id", "bad_beacon")?;
    if (proxy == Proxy::Beacon) != beacon_id.is_some() {
        return Err(Error::usage("bad_beacon"));
    }
    let code = Code { hash: f.hash("code_hash", true)?, source_revision, compiler };
    Ok(Body::Deployment(Deployment { chain_id, proxy, beacon_id, code, component, depends_on: f.texts("depends_on", "depends_on_required")? }))
}
fn change(f: &Fields<'_>, happened_before_it_was_known: bool) -> Result<Body> {
    f.only(&[COMMON, &["subject_id", "surface", "stage", "confidence", "proposal_id", "new_code_hash", "new_source_revision", "new_compiler"]])?;
    let stage = f.word("stage", Stage::ALL, Stage::name, "bad_stage")?;
    let surface = f.word("surface", Surface::ALL, Surface::name, "bad_surface")?;
    let confidence = f.word("confidence", Confidence::ALL, Confidence::name, "bad_confidence")?;
    if matches!(confidence, Confidence::Observed | Confidence::Inferred) {
        return Err(Error::usage("bad_confidence"));
    }
    let subject_id = f.text("subject_id", "bad_subject")?;
    if !happened_before_it_was_known && !matches!(stage, Stage::Proposed | Stage::Queued) {
        return Err(Error::usage("known_before_it_happened"));
    }
    let source_revision = f.maybe("new_source_revision", "bad_source_revision")?;
    let compiler = f.compiler("new_compiler")?;
    // An upgrade says which code it brought, or says that nobody knows.
    let hash = f.hash("new_code_hash", stage == Stage::Executed && surface == Surface::Implementation)?;
    let proposal_id = f.maybe("proposal_id", "bad_proposal")?;
    Ok(Body::Change(Change { subject_id, surface, stage, confidence, proposal_id, new_code: Code { hash, source_revision, compiler } }))
}
fn claim(f: &Fields<'_>) -> Result<Body> {
    f.only(&[COMMON, &["claim_type", "report_status", "deployment_id", "valid_until", "findings", "assumes", "scope"]])?;
    let claim_type = f.word("claim_type", ClaimType::ALL, ClaimType::name, "bad_claim_type")?;
    let report_status = f.word("report_status", ReportStatus::ALL, ReportStatus::name, "bad_report_status")?;
    let deployment_id = f.text("deployment_id", "bad_deployment")?;
    let scope = f.0.get("scope").and_then(Value::as_object).map(Fields).ok_or(Error::usage("scope_required"))?;
    const SCOPE: &[&str] = &["source_revision", "code_hash", "compiler", "components"];
    if let Some(k) = SCOPE.iter().find(|k| !scope.0.contains_key(**k)) {
        return Err(Error::usage("scope_incomplete").with(*k));
    }
    scope.only(&[SCOPE])?;
    let code = Code {
        compiler: scope.compiler("compiler")?,
        hash: scope.hash("code_hash", true)?,
        source_revision: scope.stated("source_revision", "bad_source_revision")?,
    };
    let components = scope.texts("components", "components_required")?;
    if components.is_empty() {
        return Err(Error::usage("components_required"));
    }
    let finding = |v: &Value| {
        let x = Fields::of(v, "bad_finding")?;
        x.only(&[&["id", "status"]])?;
        Ok(Finding { id: x.text("id", "bad_finding")?, status: x.word("status", FindingStatus::ALL, FindingStatus::name, "bad_finding")? })
    };
    let findings = f.list("findings", "findings_required")?.iter().map(finding).collect::<Result<_>>()?;
    let assumption = |v: &Value| {
        let x = Fields::of(v, "assumes_required")?;
        x.only(&[&["subject_id", "surface"]])?;
        let surface = x.word("surface", Surface::ALL, Surface::name, "bad_surface")?;
        Ok((x.text("subject_id", "bad_subject")?, surface))
    };
    let assumes = f.list("assumes", "assumes_required")?.iter().map(assumption).collect::<Result<_>>()?;
    let valid_until = f.stated("valid_until", "bad_time")?;
    if let Some(t) = &valid_until {
        instant(t).map_err(|_| Error::usage("bad_time"))?;
    }
    Ok(Body::Claim(Claim { claim_type, report_status, deployment_id, valid_until, findings, assumes, scope: code, components }))
}
fn incident(f: &Fields<'_>) -> Result<Body> {
    f.only(&[COMMON, &["confidence", "subject_ids"]])?;
    let confidence = f.word("confidence", Confidence::ALL, Confidence::name, "bad_confidence")?;
    let subject_ids = f.texts("subject_ids", "bad_subject")?;
    if subject_ids.is_empty() { Err(Error::usage("bad_subject")) } else { Ok(Body::Incident(Incident { confidence, subject_ids })) }
}

impl Record {
    /// Reads and checks one record. A field that nothing reads is refused, because it would look like a check that was made.
    ///
    /// # Errors
    /// Names the first problem. The detail holds the id of the record.
    pub fn read(v: &Value) -> Result<Self> {
        let f = Fields::of(v, "record_required")?;
        let id = f.text("id", "bad_id")?;
        Self::parse(v, &f, id.clone()).map_err(|e| if e.detail.is_none() { e.with(id) } else { e })
    }
    fn parse(v: &Value, f: &Fields<'_>, id: String) -> Result<Self> {
        let revision = f.0.get("revision").and_then(whole).filter(|n| *n >= 1 && is_safe(*n)).ok_or(Error::usage("bad_revision"))?;
        let time = |k: &str| {
            let t = f.text(k, "bad_time")?;
            instant(&t).map(|ms| (t, ms)).map_err(|_| Error::usage("bad_time"))
        };
        let ((known_at, known), (effective_at, effective)) = (time("known_at")?, time("effective_at")?);
        let evidence = f.texts("evidence", "evidence_required")?;
        if evidence.is_empty() {
            return Err(Error::usage("evidence_required"));
        }
        let body = match f.0.get("kind").and_then(Value::as_str) {
            Some("deployment") => deployment(f)?,
            Some("change") => change(f, effective <= known)?,
            Some("claim") => claim(f)?,
            Some("incident") => incident(f)?,
            _ => return Err(Error::usage("bad_kind")),
        };
        let says: Map<String, Value> =
            f.0.iter().filter(|(k, _)| !["revision", "known_at", "citations"].contains(&k.as_str())).map(|(k, v)| (k.clone(), v.clone())).collect();
        let sum = |v: &Value| Ok::<_, Error>(sha256(canonical(v)?.as_bytes()));
        Ok(Self { id, revision, effective_at, known_at, effective, known, evidence, body, digest: sum(v)?, facts: sum(&Value::Object(says))? })
    }
    /// The contract, when the record is about one.
    #[must_use]
    pub const fn deployment(&self) -> Option<&Deployment> {
        if let Body::Deployment(d) = &self.body { Some(d) } else { None }
    }
    pub(crate) const fn change(&self) -> Option<&Change> {
        if let Body::Change(c) = &self.body { Some(c) } else { None }
    }
    pub(crate) const fn claim(&self) -> Option<&Claim> {
        if let Body::Claim(c) = &self.body { Some(c) } else { None }
    }
}

/// All records that were ever added.
#[derive(Clone, Debug, Default)]
pub struct Register {
    /// Revisions of each record, in order.
    by_id: HashMap<String, Vec<Record>>,
    rows: usize,
}
impl Register {
    /// An empty register.
    #[must_use]
    pub fn new() -> Self {
        Self::default()
    }
    /// How many revisions it holds.
    #[must_use]
    pub const fn len(&self) -> usize {
        self.rows
    }
    /// Whether it holds nothing.
    #[must_use]
    pub const fn is_empty(&self) -> bool {
        self.rows == 0
    }
    /// Appends one revision and gives its digest. The same revision again changes nothing.
    ///
    /// # Errors
    /// When the record is malformed or contradicts what is held. A refused record leaves nothing behind.
    pub fn add(&mut self, record: &Value) -> Result<String> {
        let r = Record::read(record)?;
        let no = |code| Err(Error::refused(code).with(r.id.clone()));
        let same = self.by_id.get(&r.id).map_or(&[][..], Vec::as_slice);
        let place = match same.binary_search_by_key(&r.revision, |x| x.revision) {
            Ok(i) if same[i].digest == r.digest => return Ok(r.digest),
            Ok(_) => return no("revision_conflict"),
            Err(i) => i,
        };
        if same.first().is_some_and(|x| std::mem::discriminant(&x.body) != std::mem::discriminant(&r.body)) {
            return no("kind_changed");
        }
        // A later revision may be learned at the same moment, and never earlier.
        if place.checked_sub(1).is_some_and(|i| same[i].known > r.known) || same.get(place).is_some_and(|x| x.known < r.known) {
            return no("revision_order_conflicts_with_known_at");
        }
        // A deployment revision corrects the record. Something that happened later is a change record.
        if r.deployment().is_some() && same.iter().any(|x| x.effective < r.effective) {
            return no("record_a_change_instead");
        }
        let digest = r.digest.clone();
        self.by_id.entry(r.id.clone()).or_default().insert(place, r);
        self.rows += 1;
        Ok(digest)
    }
    /// Every revision of one record, in order.
    #[must_use]
    pub fn history(&self, id: &str) -> &[Record] {
        self.by_id.get(id).map_or(&[], Vec::as_slice)
    }
    /// One record as it was known at a moment.
    #[must_use]
    pub(crate) fn as_known(&self, id: &str, at: i64) -> Option<&Record> {
        self.history(id).iter().rev().find(|r| r.known <= at)
    }
    /// Every moment at which something became known, in order.
    #[must_use]
    pub fn known_times(&self) -> Vec<&str> {
        let mut all: Vec<_> = self.by_id.values().flatten().map(|r| (r.known, r.known_at.as_str())).collect();
        all.sort_unstable();
        all.dedup();
        all.into_iter().map(|t| t.1).collect()
    }
    /// What a reader could know at `known_at`. Ask it many questions: it is built once.
    ///
    /// # Errors
    /// When the time is malformed.
    pub fn view(&self, known_at: &str) -> Result<View<'_>> {
        let cut = instant(known_at).map_err(|_| Error::usage("bad_time"))?;
        let mut records: Vec<&Record> = self.by_id.keys().filter_map(|id| self.as_known(id, cut)).collect();
        records.sort_unstable_by(|a, b| compare(&a.id, &b.id));
        let mut v = View {
            register: self,
            known_at: known_at.into(),
            cut,
            by_id: HashMap::with_capacity(records.len()),
            changes: HashMap::new(),
            incidents: HashMap::new(),
            records,
        };
        for (i, r) in v.records.iter().enumerate() {
            v.by_id.insert(&r.id, i);
            match &r.body {
                Body::Change(c) => v.changes.entry(&c.subject_id).or_default().push(i),
                Body::Incident(x) => {
                    let mut seen = HashSet::new();
                    for s in x.subject_ids.iter().filter(|s| seen.insert(s.as_str())) {
                        v.incidents.entry(s).or_default().push(i);
                    }
                }
                Body::Deployment(_) | Body::Claim(_) => {}
            }
        }
        Ok(v)
    }
}

/// The latest revision of each record that was known at one moment.
#[derive(Clone, Debug)]
pub struct View<'a> {
    pub(crate) register: &'a Register,
    pub(crate) known_at: String,
    pub(crate) cut: i64,
    records: Vec<&'a Record>,
    by_id: HashMap<&'a str, usize>,
    changes: HashMap<&'a str, Vec<usize>>,
    incidents: HashMap<&'a str, Vec<usize>>,
}
impl<'a> View<'a> {
    /// All records, sorted by id.
    #[must_use]
    pub fn records(&self) -> &[&'a Record] {
        &self.records
    }
    /// One record.
    #[must_use]
    pub fn get(&self, id: &str) -> Option<&'a Record> {
        self.by_id.get(id).map(|i| self.records[*i])
    }
    pub(crate) fn deployment(&self, id: &str) -> Option<(&'a Record, &'a Deployment)> {
        self.get(id).and_then(|r| r.deployment().map(|d| (r, d)))
    }
    pub(crate) fn deployment_at(&self, id: &str, effective: i64) -> Option<(&'a Record, &'a Deployment)> {
        self.deployment(id).filter(|(r, _)| r.effective <= effective)
    }
    fn about(&self, index: &HashMap<&'a str, Vec<usize>>, subjects: &[&str]) -> Vec<&'a Record> {
        let mut at: Vec<usize> = subjects.iter().filter_map(|s| index.get(s)).flatten().copied().collect();
        at.sort_unstable();
        at.dedup();
        at.into_iter().map(|i| self.records[i]).collect()
    }
    /// Changes of any of these subjects, each once, in the order of the view.
    pub(crate) fn changes_of(&self, subjects: &[&str]) -> Vec<(&'a Record, &'a Change)> {
        self.about(&self.changes, subjects).into_iter().filter_map(|r| r.change().map(|c| (r, c))).collect()
    }
    /// The same for incidents.
    pub(crate) fn incidents_of(&self, subjects: &[&str]) -> Vec<(&'a Record, &'a Incident)> {
        let incident = |r: &'a Record| if let Body::Incident(x) = &r.body { Some((r, x)) } else { None };
        self.about(&self.incidents, subjects).into_iter().filter_map(incident).collect()
    }
}
