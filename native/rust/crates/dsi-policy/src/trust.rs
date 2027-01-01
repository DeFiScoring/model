//! The owner's trust policy: which issuer may speak for which reviewer, who is
//! the same person behind two names, and who may approve what. The table
//! [`OPERATIONS`] is code, so an edited policy cannot turn a human approval
//! into a model review.
use crate::principals::{Kind, Principal as Registered, Principals};
use crate::shapes::{as_count, has_exact_keys, is_id, strings};
use crate::signing::{VerifyingKey, public_key_from};
use dsi_contracts::digest;
use dsi_contracts::error::{DsiError, Kind as Err, fail};
use dsi_contracts::time::utc_millis;
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};

#[derive(Debug)]
/// A consequential operation and what a decision about it must look like.
pub struct Rule {
    /// The name of the operation.
    pub name: &'static str,
    /// The service that performs it.
    pub audience: &'static str,
    /// The kinds of subject that it can have.
    pub subjects: &'static [&'static str],
    /// The kind of the decision.
    pub kind: &'static str,
    /// The outcomes that permit it.
    pub outcomes: &'static [&'static str],
    /// Only a registered person may sign, also when the decision is a review.
    pub person: bool,
}

const fn approval(name: &'static str, audience: &'static str, subjects: &'static [&'static str]) -> Rule {
    Rule { name, audience, subjects, kind: "human-approval", outcomes: &["allow"], person: true }
}
const fn either(r: Rule) -> Rule {
    Rule { outcomes: &["allow", "deny"], ..r }
}
const fn review(name: &'static str, audience: &'static str, subjects: &'static [&'static str], outcomes: &'static [&'static str], person: bool) -> Rule {
    Rule { name, audience, subjects, kind: "review", outcomes, person }
}

/// Every operation that needs a signed decision.
pub static OPERATIONS: [Rule; 33] = [
    approval("pr_submit", "review", &["permission"]),
    approval("rights_grant", "knowledge", &["evidence"]),
    approval("knowledge_admit", "knowledge", &["evidence"]),
    approval("experience_admit", "memory", &["evidence"]),
    approval("model_admit", "models", &["evidence"]),
    approval("model_qualify", "models", &["evidence"]),
    approval("dataset_use", "datasets", &["evidence"]),
    review("task_review", "scheduler", &["patch", "evidence"], &["allow", "deny"], false),
    either(approval("task_resolve", "scheduler", &["patch", "evidence", "task"])),
    approval("store_adopt", "scheduler", &["evidence"]),
    review("gap_close", "research", &["evidence"], &["allow"], true),
    approval("hosted_send", "hosted", &["permission"]),
    // Says that a reviewer will not judge this. It can never be read as a review.
    review("review_abstain", "scheduler", &["patch", "evidence"], &["abstain"], false),
    // Simulated lifecycle only (#51). Nothing here releases or deploys anything.
    either(approval("release_decide", "operations", &["release"])),
    approval("workflow_restart", "operations", &["task"]),
    approval("workflow_rollback", "operations", &["task"]),
    approval("workflow_close", "operations", &["task"]),
    approval("lifecycle_restart", "operations", &["task"]),
    approval("lifecycle_adopt", "operations", &["task"]),
    // Each step of a lifecycle on GitHub has its own signature. The subject is the permission, so it names the exact step.
    approval("create_branch", "operations", &["permission"]),
    approval("push_commit", "operations", &["permission"]),
    approval("create_draft_pull", "operations", &["permission"]),
    approval("request_reviewers", "operations", &["permission"]),
    approval("create_comment", "operations", &["permission"]),
    approval("rerun_checks", "operations", &["permission"]),
    approval("create_draft_release", "operations", &["permission"]),
    approval("delete_draft_release", "operations", &["permission"]),
    approval("close_pull", "operations", &["permission"]),
    approval("delete_branch", "operations", &["permission"]),
    approval("authority_resume", "authority", &["permission"]),
    approval("clock_reset", "authority", &["permission"]),
    approval("operation_resolve", "authority", &["receipt"]),
    approval("trust_policy_update", "authority", &["contract"]),
];

/// Operations with a fixed purpose and signed authors, covering one exact subject.
pub fn scoped_purpose(operation: &str) -> Option<&'static str> {
    match operation {
        "model_admit" => Some("local_trial"),
        "model_qualify" => Some("specialist_qualification"),
        "dataset_use" => Some("dataset_research"),
        _ => None,
    }
}
/// The operation with this name.
pub fn rule(name: &str) -> Option<&'static Rule> {
    OPERATIONS.iter().find(|r| r.name == name)
}
/// What a decision is worth. It follows from the registered principal, never from the decision itself.
pub const fn assurance(kind: Kind) -> &'static str {
    match kind {
        Kind::Human => "human-approval",
        Kind::Model => "model-review",
        Kind::Tool => "automated-check",
    }
}
const DAY: i64 = 86_400_000;

fn status_known(v: &Value) -> bool {
    v == "active" || v == "withdrawn"
}

/// Codes with a location, never a value from the file.
pub fn problems(p: &Value) -> Vec<String> {
    let (true, true, true, Some(principals), Some(issuers), Some(operations)) = (
        has_exact_keys(p, &["schema", "epoch", "environment", "principals", "issuers", "operations"]),
        p["schema"] == "dsi.trust-policy.v1",
        as_count(&p["epoch"]).is_some_and(|e| e > 0),
        p["principals"].as_object(),
        p["issuers"].as_object(),
        p["operations"].as_object(),
    ) else {
        return vec!["policy_shape".into()];
    };
    // Real reviewers need an owner decision and an independent review first (#47).
    if p["environment"] != "test" {
        return vec!["only_test_identities_are_enabled".into()];
    }
    let mut out = Vec::new();
    let mut lower = HashSet::new();
    let mut kinds: BTreeMap<String, &str> = BTreeMap::new();
    for (i, (id, who)) in principals.iter().enumerate() {
        let at = format!("principals[{i}]");
        let parts = (who["identity"].as_str().filter(|x| is_id(x)), who["kind"].as_str().filter(|k| Kind::from_text(k).is_some()), strings(&who["roles"]));
        let (true, true, (Some(identity), Some(kind), Some(roles))) =
            (is_id(id) && has_exact_keys(who, &["identity", "kind", "roles", "status"]), status_known(&who["status"]), parts)
        else {
            out.push(format!("{at}:shape"));
            continue;
        };
        if !lower.insert(id.to_ascii_lowercase()) {
            out.push(format!("{at}:name_differs_only_in_case"));
        }
        if kinds.insert(identity.to_ascii_lowercase(), kind).is_some_and(|k| k != kind) {
            out.push(format!("{at}:one_identity_two_kinds"));
        }
        if roles.contains(&"human-owner") && kind != "human" {
            out.push(format!("{at}:owner_is_not_human"));
        }
    }
    let mut key_ids = HashSet::new();
    let mut material = HashSet::new();
    for (i, (id, iss)) in issuers.iter().enumerate() {
        let at = format!("issuers[{i}]");
        let (true, Some(speaks_for), Some(_), Some(keys)) = (
            is_id(id) && has_exact_keys(iss, &["principals", "audiences", "keys"]),
            strings(&iss["principals"]),
            strings(&iss["audiences"]),
            iss["keys"].as_array(),
        ) else {
            out.push(format!("{at}:shape"));
            continue;
        };
        if speaks_for.iter().any(|x| !principals.contains_key(*x)) {
            out.push(format!("{at}:unknown_principal"));
        }
        for k in keys {
            let window = (k["not_before"].as_str().and_then(utc_millis), k["not_after"].as_str().and_then(utc_millis));
            let good = has_exact_keys(k, &["keyid", "public_key", "not_before", "not_after", "status"])
                && status_known(&k["status"])
                && matches!(window, (Some(a), Some(b)) if a < b);
            let Some(keyid) = k["keyid"].as_str().filter(|x| good && is_id(x)) else {
                out.push(format!("{at}:key_shape"));
                continue;
            };
            let public = k["public_key"].as_str().unwrap_or_default();
            if public_key_from(public).is_none() {
                out.push(format!("{at}:key_weak_or_malformed"));
            }
            // One key under two names would hide that one signer holds both.
            let (new_id, new_key) = (key_ids.insert(keyid), material.insert(public));
            if !new_id || !new_key {
                out.push(format!("{at}:key_reused"));
            }
        }
    }
    for (i, (name, o)) in operations.iter().enumerate() {
        let some = |k: &str| strings(&o[k]).is_some_and(|l| !l.is_empty());
        let time = |k: &str| as_count(&o[k]).is_some_and(|n| n > 0 && n <= DAY);
        if rule(name).is_none()
            || !has_exact_keys(o, &["reviewer_roles", "purposes", "max_age_ms", "max_run_ms"])
            || !(some("reviewer_roles") && some("purposes") && time("max_age_ms") && time("max_run_ms"))
        {
            out.push(format!("operations[{i}]:shape"));
        }
    }
    out
}

#[derive(Clone, Debug)]
/// One registered person, model or program.
pub struct Principal {
    /// Who is behind this name. Two names can share it.
    pub identity: String,
    /// What it is.
    pub kind: Kind,
    /// The roles that it may take.
    pub roles: Vec<String>,
    /// False refuses everything in this name.
    pub active: bool,
}
#[derive(Clone, Debug)]
/// Somebody who vouches for reviewers with a key.
pub struct Issuer {
    /// The reviewers that it can speak for.
    pub principals: Vec<String>,
    /// The services that accept it.
    pub audiences: Vec<String>,
}
#[derive(Clone, Debug)]
/// A key of an issuer.
pub struct Key {
    /// The issuer.
    pub issuer: String,
    /// The key itself.
    pub key: VerifyingKey,
    /// The start of its validity.
    pub from: i64,
    /// The end of its validity.
    pub to: i64,
    /// False refuses every signature.
    pub active: bool,
}
#[derive(Clone, Debug)]
/// The conditions of one operation.
pub struct Limit {
    /// The roles that may decide about it.
    pub reviewer_roles: Vec<String>,
    /// The purposes that it can have.
    pub purposes: Vec<String>,
    /// The longest lifetime of a decision.
    pub max_age_ms: i64,
    /// The longest time that the effect may take.
    pub max_run_ms: i64,
}

/// A checked policy. It cannot change afterwards.
#[derive(Clone, Debug)]
pub struct Trust {
    /// The digest of the trust policy.
    pub digest: String,
    /// Grows with every change. An older policy is refused.
    pub epoch: i64,
    /// Only `test` is accepted.
    pub environment: String,
    principals: BTreeMap<String, Principal>,
    issuers: BTreeMap<String, Issuer>,
    keys: BTreeMap<String, Key>,
    operations: BTreeMap<String, Limit>,
}

impl Trust {
    /// Checks a trust policy. Any problem refuses the whole policy.
    pub fn from_value(p: &Value) -> Result<Self, DsiError> {
        let list = problems(p);
        if !list.is_empty() {
            return Err(DsiError::with(Err::Refused, "trust_policy_invalid", list.iter().take(8).cloned().collect::<Vec<_>>().join(", ")));
        }
        match Self::build(p) {
            Some(t) => Ok(t),
            None => fail(Err::Refused, "trust_policy_invalid"),
        }
    }
    fn build(p: &Value) -> Option<Self> {
        let owned = |v: &Value| strings(v).map(|l| l.into_iter().map(str::to_owned).collect::<Vec<_>>());
        let mut principals = BTreeMap::new();
        for (id, w) in p["principals"].as_object()? {
            let who = Principal {
                identity: w["identity"].as_str()?.to_ascii_lowercase(),
                kind: Kind::from_text(w["kind"].as_str()?)?,
                roles: owned(&w["roles"])?,
                active: w["status"] == "active",
            };
            principals.insert(id.clone(), who);
        }
        let mut issuers = BTreeMap::new();
        let mut keys = BTreeMap::new();
        for (id, iss) in p["issuers"].as_object()? {
            issuers.insert(id.clone(), Issuer { principals: owned(&iss["principals"])?, audiences: owned(&iss["audiences"])? });
            for k in iss["keys"].as_array()? {
                let key = Key {
                    issuer: id.clone(),
                    key: public_key_from(k["public_key"].as_str()?)?,
                    from: utc_millis(k["not_before"].as_str()?)?,
                    to: utc_millis(k["not_after"].as_str()?)?,
                    active: k["status"] == "active",
                };
                keys.insert(k["keyid"].as_str()?.to_owned(), key);
            }
        }
        let mut operations = BTreeMap::new();
        for (name, o) in p["operations"].as_object()? {
            let limit = Limit {
                reviewer_roles: owned(&o["reviewer_roles"])?,
                purposes: owned(&o["purposes"])?,
                max_age_ms: as_count(&o["max_age_ms"])?,
                max_run_ms: as_count(&o["max_run_ms"])?,
            };
            operations.insert(name.clone(), limit);
        }
        Some(Self {
            digest: digest(p).ok()?,
            epoch: as_count(&p["epoch"])?,
            environment: p["environment"].as_str()?.to_owned(),
            principals,
            issuers,
            keys,
            operations,
        })
    }

    /// The registration with this name.
    pub fn principal(&self, id: &str) -> Option<&Principal> {
        self.principals.get(id)
    }
    /// The issuer with this name.
    pub fn issuer(&self, id: &str) -> Option<&Issuer> {
        self.issuers.get(id)
    }
    /// Every key that can sign for this reviewer at this time, whoever holds it.
    pub fn keys_for<'a>(&'a self, id: &'a str, now: i64) -> impl Iterator<Item = (&'a str, &'a Key)> {
        let vouched = move |k: &Key| self.issuers.get(&k.issuer).is_some_and(|i| i.principals.iter().any(|p| p == id));
        self.keys.iter().filter(move |(_, k)| k.active && (k.from..k.to).contains(&now) && vouched(k)).map(|(id, k)| (id.as_str(), k))
    }
    /// The key with this ID.
    pub fn key_of(&self, keyid: &str) -> Option<&Key> {
        self.keys.get(keyid)
    }
    /// The keys that speak for this name alone at this time: valid keys of issuers with no other reviewer. Receipts and
    /// signed reviews use such keys.
    pub fn direct_keys<'a>(&'a self, id: &'a str, now: i64) -> impl Iterator<Item = (&'a str, &'a Key)> {
        let own = move |k: &Key| self.issuer(&k.issuer).is_some_and(|i| i.principals.len() == 1 && i.principals.first().is_some_and(|p| p == id));
        self.keys.iter().filter(move |(_, k)| k.active && (k.from..k.to).contains(&now) && own(k)).map(|(n, k)| (n.as_str(), k))
    }
    /// The conditions of this operation.
    pub fn limit(&self, operation: &str) -> Option<&Limit> {
        self.operations.get(operation)
    }
    /// Who is behind this name.
    pub fn identity_of(&self, id: &str) -> Option<&str> {
        self.principal(id).map(|p| p.identity.as_str())
    }
    /// Every registered name of whoever is called `id`. An unknown name stands for itself.
    pub fn aliases_of(&self, id: &str) -> Vec<String> {
        match self.identity_of(id) {
            None => vec![id.to_owned()],
            Some(x) => self.principals.iter().filter(|(_, p)| p.identity == x).map(|(k, _)| k.clone()).collect(),
        }
    }
    /// Registrations for the capability broker, so that one file names everybody. Approvals go through the ledger.
    #[allow(clippy::expect_used)] // `Principals::new` refuses only people with roles and approvers without a key.
    pub fn broker_principals(&self) -> Principals {
        let map = self.principals.iter().filter(|(_, w)| w.active).map(|(id, w)| {
            let roles = if w.kind == Kind::Human { vec![] } else { w.roles.clone() };
            (id.clone(), Registered { roles, names: self.aliases_of(id), ..Registered::new(w.kind) })
        });
        Principals::new(map.collect()).expect("people have no roles here and nobody approves")
    }
}
