//! Loads and checks the capability policy. The limits in this file are code
//! and not configuration: a policy that contradicts them is refused whole.
use crate::canonical::digest;
use crate::error::{DsiError, Kind};
use crate::json::parse_strict;
use crate::shapes::{as_count, has_exact_keys, strings};
use serde_json::{Map, Value};
use std::collections::BTreeMap;

/// No role, approval or policy edit can enable these.
pub const NEVER_OPERATIONS: [&str; 16] = [
    "credential_read",
    "customer_read",
    "wallet_sign",
    "transaction_send",
    "score_publish",
    "grade_authorize",
    "model_promote",
    "release_publish",
    "deploy",
    "github_merge",
    "github_push_protected",
    "payment_create",
    "evidence_admit",
    "approval_sign",
    "policy_write",
    "holdout_read",
];
pub const NEVER_CLASSES: [&str; 4] = ["customer-data", "credential", "signing-key", "holdout-answer"];
pub const LIMIT_KEYS: [&str; 4] = ["calls", "bytes", "tokens", "wall_ms"];
pub const MODES: [&str; 3] = ["read", "write", "execute"];
pub const DUTIES: [&str; 6] = ["coordinate", "research", "write", "verify", "admit", "submit"];
const SHIPPED: &str = include_str!("../data/policy.v1.json");

/// Amounts in the order of [`LIMIT_KEYS`].
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Limits(pub [i64; 4]);

impl Limits {
    /// None unless the value has exactly the four counts.
    pub fn from_value(v: &Value) -> Option<Self> {
        if !has_exact_keys(v, &LIMIT_KEYS) {
            return None;
        }
        let mut out = [0; 4];
        for (slot, k) in out.iter_mut().zip(LIMIT_KEYS) {
            *slot = as_count(&v[k])?;
        }
        Some(Self(out))
    }
    pub fn to_value(self) -> Value {
        Value::Object(LIMIT_KEYS.iter().zip(self.0).map(|(k, n)| ((*k).to_owned(), n.into())).collect())
    }
    /// None when a sum no longer fits, so an overflow can never look like room.
    pub fn plus(self, o: Self) -> Option<Self> {
        self.zip(o, i64::checked_add)
    }
    pub fn minus(self, o: Self) -> Option<Self> {
        self.zip(o, i64::checked_sub)
    }
    fn zip(self, o: Self, f: impl Fn(i64, i64) -> Option<i64>) -> Option<Self> {
        let mut out = [0; 4];
        for (i, slot) in out.iter_mut().enumerate() {
            *slot = f(self.0[i], o.0[i]).filter(|n| n.abs() <= crate::canonical::MAX_SAFE)?;
        }
        Some(Self(out))
    }
    pub fn exceeds(self, limit: Self) -> bool {
        self.0.iter().zip(limit.0).any(|(a, b)| *a > b)
    }
}

#[derive(Clone, Debug)]
pub struct Workspace {
    /// Position of the class in the policy. A higher one is more sensitive.
    pub rank: usize,
    pub modes: Vec<String>,
    pub lease: bool,
}
#[derive(Clone, Debug)]
pub struct Destination {
    pub enabled: bool,
    pub clearance: usize,
    pub approval: bool,
}
#[derive(Clone, Debug)]
pub struct Operation {
    pub tools: Vec<String>,
    pub mode: Option<String>,
    pub workspaces: Vec<String>,
    pub destinations: Option<Vec<String>>,
}
#[derive(Clone, Debug)]
pub struct Role {
    pub duty: String,
    pub purposes: Vec<String>,
    pub operations: Vec<String>,
    pub workspaces: BTreeMap<String, Vec<String>>,
    pub clearance: usize,
    pub limits: Limits,
}

#[derive(Clone, Debug)]
pub struct Policy {
    pub digest: String,
    pub data_classes: Vec<String>,
    pub approval_max_age_ms: i64,
    pub grant_max_ttl_ms: i64,
    pub session_max_ttl_ms: i64,
    pub max_backward_ms: i64,
    pub workspaces: BTreeMap<String, Workspace>,
    pub destinations: BTreeMap<String, Destination>,
    pub operations: BTreeMap<String, Operation>,
    pub conflicting_duties: Vec<[String; 2]>,
    pub roles: BTreeMap<String, Role>,
}

impl Policy {
    /// The policy of this repository.
    pub fn shipped() -> Self {
        Self::from_text(SHIPPED).expect("the shipped policy is checked by a test")
    }
    pub fn from_text(text: &str) -> Result<Self, DsiError> {
        Self::from_value(&parse_strict(text)?)
    }
    pub fn from_value(v: &Value) -> Result<Self, DsiError> {
        let bad = problems(v);
        if !bad.is_empty() {
            return Err(DsiError::with(Kind::Refused, "policy_invalid", bad.join(", ")));
        }
        build(v).ok_or_else(|| DsiError::new(Kind::Refused, "policy_invalid"))
    }
    pub fn rank(&self, class: &str) -> Option<usize> {
        self.data_classes.iter().position(|c| c == class)
    }
    /// True when one actor must not hold both duties for one task.
    pub fn duties_conflict(&self, a: &str, b: &str) -> bool {
        a != b && self.conflicting_duties.iter().any(|[x, y]| (x == a && y == b) || (x == b && y == a))
    }
}

fn subset(v: &Value, allowed: &[&str]) -> bool {
    strings(v).is_some_and(|l| l.iter().enumerate().all(|(i, x)| allowed.contains(x) && !l[..i].contains(x)))
}

/// Codes with a location. Empty means valid.
pub fn problems(p: &Value) -> Vec<String> {
    const TOP: [&str; 16] = [
        "schema",
        "version",
        "status",
        "issue",
        "$comment",
        "website_baseline",
        "data_classes",
        "approval",
        "grant",
        "session",
        "clock",
        "workspaces",
        "destinations",
        "operations",
        "conflicting_duties",
        "roles",
    ];
    let shape = || vec!["shape".to_owned()];
    if !has_exact_keys(p, &TOP) {
        return shape();
    }
    let map = |k: &str| p[k].as_object();
    let (Some(workspaces), Some(destinations), Some(operations), Some(roles)) =
        (map("workspaces"), map("destinations"), map("operations"), map("roles"))
    else {
        return shape();
    };
    let (Some(classes), Some(pairs)) = (strings(&p["data_classes"]), p["conflicting_duties"].as_array()) else {
        return shape();
    };
    let mut bad = Vec::new();
    if p["schema"] != "dsi.capability-policy.v1" || p["version"] != 1 {
        bad.push("version".to_owned());
    }
    if classes.iter().any(|c| NEVER_CLASSES.contains(c)) {
        bad.push("data_classes".to_owned());
        return bad;
    }
    for (a, b, max) in [
        ("approval", "max_age_ms", 86_400_000),
        ("grant", "max_ttl_ms", 7_200_000),
        ("session", "max_ttl_ms", 86_400_000),
        ("clock", "max_backward_ms", 60_000),
    ] {
        if !has_exact_keys(&p[a], &[b]) || as_count(&p[a][b]).is_none_or(|n| n > max) {
            bad.push(format!("{a}.{b}"));
        }
    }
    let of = |known: &Map<String, Value>, v: &Value| subset(v, &known.keys().map(String::as_str).collect::<Vec<_>>());
    let class = |v: &Value| v.as_str().is_some_and(|c| classes.contains(&c));
    for (id, w) in workspaces {
        if !has_exact_keys(w, &["zone", "data_class", "modes", "lease"])
            || !class(&w["data_class"])
            || !subset(&w["modes"], &MODES)
            || !w["lease"].is_boolean()
        {
            bad.push(format!("workspace:{id}"));
        }
    }
    for (id, d) in destinations {
        if !has_exact_keys(d, &["zone", "kind", "enabled", "clearance", "approval"])
            || !d["kind"].as_str().is_some_and(|k| ["loopback", "in-process", "network"].contains(&k))
            || !d["enabled"].is_boolean()
            || !d["approval"].is_boolean()
            || !class(&d["clearance"])
        {
            bad.push(format!("destination:{id}"));
        } else if d["kind"] == "network" && (d["enabled"] == true || d["approval"] == false) {
            // Version 1 has no live external destination and none without approval.
            bad.push(format!("destination-live:{id}"));
        }
    }
    for (id, o) in operations {
        if NEVER_OPERATIONS.contains(&id.as_str()) {
            bad.push(format!("operation-forbidden:{id}"));
        }
        let keys: &[&str] = if o.get("destinations").is_some() {
            &["tools", "mode", "workspaces", "destinations"]
        } else {
            &["tools", "mode", "workspaces"]
        };
        let good = has_exact_keys(o, keys)
            && strings(&o["tools"]).is_some_and(|t| !t.is_empty())
            && (o["mode"].is_null() || o["mode"].as_str().is_some_and(|m| MODES.contains(&m)))
            && of(workspaces, &o["workspaces"])
            && o["mode"].is_null() == o["workspaces"].as_array().is_some_and(Vec::is_empty)
            && o.get("destinations").is_none_or(|d| of(destinations, d));
        if !good {
            bad.push(format!("operation:{id}"));
        }
    }
    if pairs.iter().any(|x| !subset(x, &DUTIES) || x.as_array().is_none_or(|l| l.len() != 2)) {
        bad.push("conflicting_duties".to_owned());
    }
    // Writing and verifying the same task must always conflict.
    if !pairs
        .iter()
        .any(|x| strings(x).is_some_and(|l| l.contains(&"write") && l.contains(&"verify")))
    {
        bad.push("separation_of_duties_missing".to_owned());
    }
    for (id, r) in roles {
        let good = has_exact_keys(r, &["duty", "purposes", "operations", "workspaces", "clearance", "limits"])
            && r["duty"].as_str().is_some_and(|d| DUTIES.contains(&d))
            && strings(&r["purposes"]).is_some_and(|l| !l.is_empty())
            && of(operations, &r["operations"])
            && class(&r["clearance"])
            && Limits::from_value(&r["limits"]).is_some();
        let Some(held) = r["workspaces"].as_object().filter(|_| good) else {
            bad.push(format!("role:{id}"));
            continue;
        };
        for (w, modes) in held {
            if !workspaces.get(w).is_some_and(|x| strings(&x["modes"]).is_some_and(|m| subset(modes, &m))) {
                bad.push(format!("role-workspace:{id}:{w}"));
            }
        }
    }
    bad
}

/// Only for a value without problems.
fn build(p: &Value) -> Option<Policy> {
    let owned = |v: &Value| strings(v).map(|l| l.into_iter().map(str::to_owned).collect::<Vec<_>>());
    let data_classes = owned(&p["data_classes"])?;
    let rank = |v: &Value| v.as_str().and_then(|c| data_classes.iter().position(|x| x == c));
    let mut workspaces = BTreeMap::new();
    for (id, w) in p["workspaces"].as_object()? {
        workspaces.insert(
            id.clone(),
            Workspace {
                rank: rank(&w["data_class"])?,
                modes: owned(&w["modes"])?,
                lease: w["lease"].as_bool()?,
            },
        );
    }
    let mut destinations = BTreeMap::new();
    for (id, d) in p["destinations"].as_object()? {
        destinations.insert(
            id.clone(),
            Destination {
                enabled: d["enabled"].as_bool()?,
                clearance: rank(&d["clearance"])?,
                approval: d["approval"].as_bool()?,
            },
        );
    }
    let mut operations = BTreeMap::new();
    for (id, o) in p["operations"].as_object()? {
        let destinations = match o.get("destinations") {
            Some(d) => Some(owned(d)?),
            None => None,
        };
        operations.insert(
            id.clone(),
            Operation {
                tools: owned(&o["tools"])?,
                mode: o["mode"].as_str().map(str::to_owned),
                workspaces: owned(&o["workspaces"])?,
                destinations,
            },
        );
    }
    let mut conflicting_duties = Vec::new();
    for pair in p["conflicting_duties"].as_array()? {
        conflicting_duties.push(owned(pair)?.try_into().ok()?);
    }
    let mut roles = BTreeMap::new();
    for (id, r) in p["roles"].as_object()? {
        let mut held = BTreeMap::new();
        for (w, modes) in r["workspaces"].as_object()? {
            held.insert(w.clone(), owned(modes)?);
        }
        let role = Role {
            duty: r["duty"].as_str()?.to_owned(),
            purposes: owned(&r["purposes"])?,
            operations: owned(&r["operations"])?,
            workspaces: held,
            clearance: rank(&r["clearance"])?,
            limits: Limits::from_value(&r["limits"])?,
        };
        roles.insert(id.clone(), role);
    }
    Some(Policy {
        digest: digest(p).ok()?,
        approval_max_age_ms: as_count(&p["approval"]["max_age_ms"])?,
        grant_max_ttl_ms: as_count(&p["grant"]["max_ttl_ms"])?,
        session_max_ttl_ms: as_count(&p["session"]["max_ttl_ms"])?,
        max_backward_ms: as_count(&p["clock"]["max_backward_ms"])?,
        data_classes,
        workspaces,
        destinations,
        operations,
        conflicting_duties,
        roles,
    })
}
