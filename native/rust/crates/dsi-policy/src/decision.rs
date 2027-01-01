//! Checks one signed authorization against the operation that is about to run.
//! The request comes from the code that performs the operation, built from its
//! own facts. Every bound field is compared; the first difference in a fixed
//! order gives the code.
use crate::envelope::{AUTHORIZATION, keyid_of, open};
use crate::principals::Kind;
use crate::shapes::{as_count, has_exact_keys, is_digest, is_id, is_repo, is_revision, strings, valid};
use crate::trust::{Rule, Trust, assurance, rule, scoped_purpose};
use dsi_contracts::digest;
use dsi_contracts::time::utc_millis;
use serde_json::{Value, json};

/// Bound field and the code for a difference, in the order of comparison.
const BOUND: [(&str, &str); 9] = [
    ("operation", "wrong_operation"),
    ("audience", "wrong_audience"),
    ("purpose", "wrong_purpose"),
    ("actor", "wrong_actor"),
    ("task_id", "wrong_task"),
    ("repo", "wrong_repository"),
    ("revision", "revision_changed"),
    ("input_digest", "input_changed"),
    ("patch_digest", "patch_changed"),
];

/// `^[a-z][a-z0-9_-]{0,79}$`
fn is_purpose(s: &str) -> bool {
    s.len() <= 80 && s.starts_with(|c: char| c.is_ascii_lowercase()) && s.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_' | b'-'))
}

#[derive(Clone, Debug, PartialEq, Eq)]
/// What somebody asks the authority to allow.
pub struct Request {
    /// One of the operations in [`crate::trust::OPERATIONS`].
    pub operation: String,
    /// The service that performs it.
    pub audience: String,
    /// Why it is needed.
    pub purpose: String,
    /// The registered name of the one who acts.
    pub actor: String,
    /// The task that it belongs to.
    pub task_id: String,
    /// The number of the issue.
    pub issue: i64,
    /// `owner/name`.
    pub repo: String,
    /// The full commit ID.
    pub revision: String,
    /// Covers everything that makes the effect.
    pub input_digest: String,
    /// None when the operation has no patch.
    pub patch_digest: Option<String>,
    /// What the decision is about, such as `patch`.
    pub subject_kind: String,
    /// The digest of that subject.
    pub subject_digest: String,
    /// Registered names of everyone who made what is being decided on.
    pub authors: Vec<String>,
}

impl Request {
    /// None unless every field is there, well formed and fits the operation.
    pub fn from_value(v: &Value) -> Option<Self> {
        const KEYS: [&str; 12] =
            ["operation", "audience", "purpose", "actor", "task_id", "repo", "revision", "input_digest", "patch_digest", "issue", "subject", "authors"];
        if !has_exact_keys(v, &KEYS) || !has_exact_keys(&v["subject"], &["kind", "digest"]) {
            return None;
        }
        let s = |x: &Value| x.as_str().map(str::to_owned);
        let r = Self {
            operation: s(&v["operation"])?,
            audience: s(&v["audience"])?,
            purpose: s(&v["purpose"])?,
            actor: s(&v["actor"])?,
            task_id: s(&v["task_id"])?,
            issue: as_count(&v["issue"])?,
            repo: s(&v["repo"])?,
            revision: s(&v["revision"])?,
            input_digest: s(&v["input_digest"])?,
            patch_digest: if v["patch_digest"].is_null() { None } else { Some(s(&v["patch_digest"])?) },
            subject_kind: s(&v["subject"]["kind"])?,
            subject_digest: s(&v["subject"]["digest"])?,
            authors: strings(&v["authors"])?.into_iter().map(str::to_owned).collect(),
        };
        r.is_valid().then_some(r)
    }
    /// The same check for a request that Rust code has put together.
    pub fn is_valid(&self) -> bool {
        rule(&self.operation).is_some_and(|o| o.audience == self.audience && o.subjects.contains(&self.subject_kind.as_str()))
            && scoped_purpose(&self.operation)
                .is_none_or(|purpose| self.purpose == purpose && self.patch_digest.is_none() && self.input_digest == self.subject_digest)
            && is_purpose(&self.purpose)
            && is_id(&self.actor)
            && is_id(&self.task_id)
            && self.issue > 0
            && crate::shapes::is_count(self.issue)
            && is_repo(&self.repo)
            && is_revision(&self.revision)
            && is_digest(&self.input_digest)
            && self.patch_digest.as_deref().is_none_or(is_digest)
            && is_digest(&self.subject_digest)
            && (1..=32).contains(&self.authors.len())
            && self.authors.iter().all(|a| is_id(a))
    }
    fn field(&self, name: &str) -> Value {
        match name {
            "operation" => json!(self.operation),
            "audience" => json!(self.audience),
            "purpose" => json!(self.purpose),
            "actor" => json!(self.actor),
            "task_id" => json!(self.task_id),
            "repo" => json!(self.repo),
            "revision" => json!(self.revision),
            "input_digest" => json!(self.input_digest),
            _ => json!(self.patch_digest),
        }
    }
    /// The form that [`Request::from_value`] reads.
    pub fn to_value(&self) -> Value {
        let mut v = json!({ "issue": self.issue, "subject": { "kind": self.subject_kind, "digest": self.subject_digest }, "authors": self.authors });
        for (k, _) in BOUND {
            v[k] = self.field(k);
        }
        v
    }
    /// Names the effect and not the approval: two approvals for one effect share it. The subject is left out, because it
    /// can hold details of the approval. `input_digest` therefore has to cover everything that makes an effect.
    #[allow(clippy::expect_used)] // Text and null always have a digest.
    pub fn operation_key(&self) -> String {
        let mut v = json!({ "schema": "dsi.operation-key.v1" });
        for k in ["operation", "audience", "task_id", "repo", "revision", "input_digest", "patch_digest"] {
            v[k] = self.field(k);
        }
        digest(&v).expect("only text")
    }
}

/// What the approver signs for this request. `decision` is the shared
/// `dsi.decision.v1` without subject and policy digest.
pub fn statement_for(r: &Request, issuer: &str, issues: &[i64], trust: &Trust, authority_epoch: i64, decision: &Value) -> Value {
    let mut d = decision.clone();
    d["subject"] = json!({ "kind": r.subject_kind, "digest": r.subject_digest });
    d["policy_digest"] = json!(trust.digest);
    let mut v = json!({ "schema": "dsi.authorization.v1", "issuer": issuer, "issues": issues, "trust_epoch": trust.epoch, "authority_epoch": authority_epoch, "decision": d });
    if scoped_purpose(&r.operation).is_some() {
        v["authors"] = json!(r.authors);
    }
    for (k, _) in BOUND {
        v[k] = r.field(k);
    }
    v
}

fn well_formed(s: &Value) -> bool {
    let mut keys = vec!["schema", "issuer", "issues", "trust_epoch", "authority_epoch", "decision"];
    keys.extend(BOUND.map(|b| b.0));
    if s["operation"].as_str().and_then(scoped_purpose).is_some() {
        keys.push("authors");
    }
    has_exact_keys(s, &keys)
        && s["schema"] == "dsi.authorization.v1"
        && as_count(&s["trust_epoch"]).is_some()
        && as_count(&s["authority_epoch"]).is_some()
        && s["issues"].as_array().is_some_and(|l| (1..=64).contains(&l.len()) && l.iter().all(|n| as_count(n).is_some_and(|n| n > 0)))
        && valid("decision", &s["decision"])
}

/// An envelope that authorizes exactly this request now.
#[derive(Clone, Debug)]
pub struct Accepted {
    /// The signed statement.
    pub statement: Value,
    /// The key that signed it.
    pub keyid: String,
    /// How strong the identity of the reviewer is.
    pub assurance: &'static str,
}
impl Accepted {
    /// The shared `dsi.decision.v1` inside the statement.
    pub fn decision(&self) -> &Value {
        &self.statement["decision"]
    }
    /// The identifier that can be used once.
    pub fn decision_id(&self) -> &str {
        self.decision()["id"].as_str().unwrap_or_default()
    }
    /// The registered name of the one who decided.
    pub fn reviewer(&self) -> &str {
        self.decision()["decided_by"]["id"].as_str().unwrap_or_default()
    }
    /// The end of the decision in milliseconds since 1970.
    pub fn expires_at(&self) -> i64 {
        self.decision()["expires_at"].as_str().and_then(utc_millis).unwrap_or(0)
    }
}

/// Why an envelope does not count: a denial, or the durable revocations could not be read.
#[derive(Debug)]
pub enum Reject<E> {
    /// A rule refused it.
    Code(&'static str),
    /// The state of the authority could not be read. It is a refusal too.
    Unreadable(E),
}
impl<E> From<E> for Reject<E> {
    fn from(e: E) -> Self {
        Reject::Unreadable(e)
    }
}

/// What the check needs to know besides the envelope and the request.
pub struct Context<'a, E> {
    /// The trust policy in force.
    pub trust: &'a Trust,
    /// The epoch of the authority.
    pub authority_epoch: i64,
    /// Milliseconds since 1970.
    pub now: i64,
    /// Reads the durable revocations by kind and ID.
    pub revoked: &'a dyn Fn(&str, &str) -> Result<bool, E>,
}

/// Checks a signed decision against the request that the service built itself.
pub fn check_decision<E>(envelope: &Value, request: &Request, c: &Context<'_, E>) -> Result<Accepted, Reject<E>> {
    let no = |code| Err(Reject::Code(code));
    let Some(rule): Option<&Rule> = rule(&request.operation).filter(|_| request.is_valid()) else {
        return no("request_malformed");
    };
    if envelope.is_null() {
        return no("decision_required");
    }
    let Some(keyid) = keyid_of(AUTHORIZATION, envelope) else {
        return no("envelope_malformed");
    };
    let Some(key) = c.trust.key_of(keyid) else { return no("issuer_unknown") };
    if !key.active || (c.revoked)("signing-key", keyid)? || (c.revoked)("actor", &key.issuer)? {
        return no("key_withdrawn");
    }
    if c.now < key.from || c.now >= key.to {
        return no("key_outside_window");
    }
    let Some(s) = open(AUTHORIZATION, envelope, &key.key) else {
        return no("signature_invalid");
    };
    if !well_formed(&s) {
        return no("statement_malformed");
    }
    let d = &s["decision"];
    let issuer = match c.trust.issuer(&key.issuer) {
        Some(i) if s["issuer"] == key.issuer.as_str() && i.audiences.contains(&request.audience) => i,
        _ => return no("issuer_not_allowed"),
    };
    let Some(limits) = c.trust.limit(&request.operation) else {
        return no("operation_not_enabled");
    };
    if as_count(&s["trust_epoch"]) != Some(c.trust.epoch) || d["policy_digest"] != c.trust.digest.as_str() {
        return no("trust_policy_changed");
    }
    if as_count(&s["authority_epoch"]) != Some(c.authority_epoch) {
        return no("authority_epoch_changed");
    }
    for (k, code) in BOUND {
        if s[k] != request.field(k) {
            return no(code);
        }
    }
    if !limits.purposes.contains(&request.purpose) {
        return no("wrong_purpose");
    }
    if !s["issues"].as_array().is_some_and(|l| l.iter().any(|n| as_count(n) == Some(request.issue))) {
        return no("issue_out_of_scope");
    }
    if d["subject"]["kind"] != request.subject_kind.as_str() || d["subject"]["digest"] != request.subject_digest.as_str() {
        return no("subject_changed");
    }
    if d["kind"] != rule.kind {
        return no("wrong_decision_kind");
    }
    if !d["outcome"].as_str().is_some_and(|o| rule.outcomes.contains(&o)) {
        return no("not_allowed");
    }

    let by = &d["decided_by"];
    let (id, role) = (by["id"].as_str().unwrap_or_default(), by["role"].as_str().unwrap_or_default());
    let who = match c.trust.principal(id) {
        Some(w) if by["kind"] == w.kind.name() && w.roles.iter().any(|r| r == role) && issuer.principals.iter().any(|p| p == id) => w,
        _ => return no("reviewer_unknown"),
    };
    let any_revoked = |id: &str| -> Result<bool, E> {
        for name in c.trust.aliases_of(id) {
            if (c.revoked)("actor", &name)? {
                return Ok(true);
            }
        }
        Ok(false)
    };
    if !who.active || any_revoked(id)? {
        return no("reviewer_withdrawn");
    }
    if !limits.reviewer_roles.iter().any(|r| r == role) || (rule.person && who.kind != Kind::Human) {
        return no("reviewer_not_allowed");
    }
    // An unregistered author could be the reviewer under another name.
    // The host may add authors found in the duties ledger. It cannot remove a name covered by the signature.
    if scoped_purpose(&request.operation).is_some()
        && !strings(&s["authors"]).is_some_and(|authors| !authors.is_empty() && authors.iter().all(|author| request.authors.iter().any(|a| a == author)))
    {
        return no("author_unknown");
    }
    let others = || request.authors.iter().chain([&request.actor]);
    if others().any(|x| c.trust.identity_of(x).is_none()) {
        return no("author_unknown");
    }
    if !c.trust.principal(&request.actor).is_some_and(|a| a.active) || any_revoked(&request.actor)? {
        return no("actor_withdrawn");
    }
    if others().any(|x| c.trust.identity_of(x) == Some(who.identity.as_str())) {
        return no("reviewer_is_author");
    }

    let (Some(from), Some(to)) = (d["decided_at"].as_str().and_then(utc_millis), d["expires_at"].as_str().and_then(utc_millis)) else {
        return no("statement_malformed");
    };
    if to <= from || to - from > limits.max_age_ms {
        return no("decision_lifetime");
    }
    if c.now < from {
        return no("decision_not_yet_valid");
    }
    if c.now >= to {
        return no("decision_expired");
    }
    if (c.revoked)("approval", d["id"].as_str().unwrap_or_default())? {
        return no("decision_revoked");
    }
    let (keyid, assurance) = (keyid.to_owned(), assurance(who.kind));
    Ok(Accepted { statement: s, keyid, assurance })
}
