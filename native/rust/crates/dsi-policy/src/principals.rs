//! Who is registered with the broker. A person approves and never also runs as
//! an agent; an agent never approves.
use crate::shapes::{is_id, strings};
use crate::signing::{VerifyingKey, public_key_from_any};
use dsi_contracts::error::{DsiError, Kind as Err, fail};
use serde_json::Value;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
/// What an actor is.
pub enum Kind {
    /// A person.
    Human,
    /// A language model.
    Model,
    /// A program.
    Tool,
}
impl Kind {
    /// The kind with this name.
    pub fn from_text(s: &str) -> Option<Self> {
        match s {
            "human" => Some(Kind::Human),
            "model" => Some(Kind::Model),
            "tool" => Some(Kind::Tool),
            _ => None,
        }
    }
    /// The name in the contracts.
    pub const fn name(self) -> &'static str {
        match self {
            Kind::Human => "human",
            Kind::Model => "model",
            Kind::Tool => "tool",
        }
    }
}

#[derive(Clone, Debug)]
/// One registered actor.
pub struct Principal {
    /// What the actor is.
    pub kind: Kind,
    /// The roles that it may take.
    pub roles: Vec<String>,
    /// The operations that this person may approve.
    pub approves: Vec<String>,
    /// The key of an approver.
    pub public_key: Option<VerifyingKey>,
    /// Every registered name of the same person or model. A withdrawal and a duty cover all of them.
    pub names: Vec<String>,
}
impl Principal {
    /// An actor of this kind without roles, approvals or a key.
    pub fn new(kind: Kind) -> Self {
        Self { kind, roles: vec![], approves: vec![], public_key: None, names: vec![] }
    }
}

#[derive(Clone, Debug, Default)]
/// All registered actors. Nobody else can ask for anything.
pub struct Principals(BTreeMap<String, Principal>);

impl Principals {
    /// Checks the registrations. One problem refuses them all.
    pub fn new(map: BTreeMap<String, Principal>) -> Result<Self, DsiError> {
        for (id, p) in &map {
            if !is_id(id) {
                return fail(Err::Refused, "principal_malformed");
            }
            if if p.kind == Kind::Human { !p.roles.is_empty() } else { !p.approves.is_empty() } {
                return fail(Err::Refused, "principal_mixes_approval_and_roles");
            }
        }
        Ok(Self(map))
    }
    /// `{ id: { kind, roles?, approves?, public_key?, names? } }`. Any other field is refused.
    pub fn from_value(v: &Value) -> Result<Self, DsiError> {
        let bad = || DsiError::new(Err::Refused, "principal_malformed");
        let mut map = BTreeMap::new();
        for (id, p) in v.as_object().ok_or_else(bad)? {
            let o = p.as_object().ok_or_else(bad)?;
            if o.keys().any(|k| !["kind", "roles", "approves", "public_key", "names"].contains(&k.as_str())) {
                return Err(bad());
            }
            let list = |k: &str| match o.get(k) {
                None => Ok(vec![]),
                Some(x) => strings(x).map(|l| l.into_iter().map(str::to_owned).collect()).ok_or_else(bad),
            };
            let public_key = match o.get("public_key") {
                None => None,
                Some(x) => Some(x.as_str().and_then(public_key_from_any).ok_or_else(bad)?),
            };
            let kind = o.get("kind").and_then(Value::as_str).and_then(Kind::from_text).ok_or_else(bad)?;
            map.insert(id.clone(), Principal { kind, roles: list("roles")?, approves: list("approves")?, public_key, names: list("names")? });
        }
        Self::new(map)
    }
    /// The actor with this name.
    pub fn get(&self, id: &str) -> Option<&Principal> {
        self.0.get(id)
    }
    /// Every name of whoever is called `id`, that name first.
    pub fn names(&self, id: &str) -> Vec<String> {
        let mut out = vec![id.to_owned()];
        for n in self.0.get(id).map(|p| p.names.as_slice()).unwrap_or_default() {
            if !out.contains(n) {
                out.push(n.clone());
            }
        }
        out
    }
}
