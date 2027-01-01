//! Which calculation applies to one contract at one block. It reads a dossier
//! view of #19 and never guesses: no claim, a disputed claim or a mere
//! hypothesis gives a refusal.
use crate::{Error, Result};
use dsi_replay::canonical::{compare, whole};
use dsi_replay::evidence::instant;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;

const SCHEMA: &str = "dsi.dossier-view.v1";
const SOLID: [&str; 2] = ["observation", "deterministic_calculation"];

/// The part of a dossier view that is read here. The view belongs to #19, so other fields pass.
#[derive(Clone, Debug, Deserialize)]
struct View {
    schema: String,
    protocol_id: String,
    network: String,
    market: Value,
    block: Value,
    known_at: Value,
    synthetic: bool,
    entities: Vec<Entity>,
    claims: Vec<Claim>,
    scheduled: Value,
}
#[derive(Clone, Debug, Deserialize)]
struct Entity {
    id: String,
    network: String,
    #[serde(default)]
    address: Value,
}
#[derive(Clone, Debug, Deserialize)]
struct Claim {
    id: String,
    subject: String,
    predicate: String,
    object: Object,
    #[serde(default)]
    disputed: bool,
    #[serde(default)]
    withdraws: bool,
    weakest_class: String,
    effective: Valid,
    known_at: Option<String>,
    review_expires_at: Option<String>,
}
#[derive(Clone, Debug, Default, Deserialize)]
struct Object {
    entity: Option<String>,
    value: Option<Value>,
}
impl Claim {
    fn within_view(&self, block: i64, cutoff: Option<i64>, synthetic: bool) -> bool {
        let time_ok = |field: Option<&str>, accepts: fn(i64, i64) -> bool| match field {
            None => synthetic,
            Some(time) => instant(time).ok().zip(cutoff).is_some_and(|(date, cutoff)| accepts(date, cutoff)),
        };
        !self.withdraws
            && self.effective.from_block >= 0
            && self.effective.from_block <= block
            && self.effective.to_block.is_none_or(|end| block < end)
            && time_ok(self.known_at.as_deref(), |date, cutoff| date <= cutoff)
            && time_ok(self.review_expires_at.as_deref(), |date, cutoff| date > cutoff)
    }
}

/// Blocks for which an answer holds.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Valid {
    /// The first block.
    pub from_block: i64,
    /// The first excluded block, or `None` when no end is known.
    pub to_block: Option<i64>,
}
impl Valid {
    fn intersect(self, other: Self) -> Self {
        Self { from_block: self.from_block.max(other.from_block), to_block: self.to_block.into_iter().chain(other.to_block).min() }
    }
}
/// What was found.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum Found {
    /// One calculation applies.
    Identified {
        /// Its name.
        calculation: String,
        /// The implementation behind the contract.
        implementation: String,
        /// Its release.
        release: String,
        /// The address of the contract as the dossier gives it: a value with its source, a synthetic name, or why it is unknown.
        address: Box<Value>,
        /// The later start and the earlier end of both claims.
        valid: Valid,
        /// Announced changes. They are listed and not applied.
        scheduled: Box<Value>,
        /// Always `not_recorded`: a dossier has no field for the hash of the code.
        code_hash: &'static str,
    },
    /// Nothing is said.
    Refused {
        /// Why.
        reason: String,
    },
}
/// The answer, with the question that it belongs to.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Identity {
    /// The protocol.
    pub protocol_id: String,
    /// The network.
    pub network: String,
    /// The market.
    pub market: Value,
    /// The contract that was asked for.
    pub contract: String,
    /// The block of the view.
    pub block: Value,
    /// What the view knew.
    pub known_at: Value,
    /// Whether the dossier was invented.
    pub synthetic: Value,
    /// The claims that decided, sorted.
    pub claim_ids: Vec<String>,
    /// The answer.
    #[serde(flatten)]
    pub found: Found,
}

/// Finds the calculation for `contract`. `calculations` maps `protocol_id@release` to a name.
///
/// # Errors
/// When this is not a dossier view.
pub fn identify(view: &Value, contract: &str, calculations: &BTreeMap<String, String>) -> Result<Identity> {
    let required = Error::usage("dossier_view_required");
    let v = View::deserialize(view).ok().filter(|v| v.schema == SCHEMA).ok_or(required)?;
    let (found, mut claim_ids) = search(&v, contract, calculations).unwrap_or_else(|(reason, ids)| (Found::Refused { reason }, ids));
    claim_ids.sort_by(|a, b| compare(a, b));
    let View { protocol_id, network, market, block, known_at, synthetic, .. } = v;
    Ok(Identity { protocol_id, network, market, contract: contract.into(), block, known_at, synthetic: synthetic.into(), claim_ids, found })
}

type Refusal = (String, Vec<String>);
fn search(v: &View, contract: &str, calculations: &BTreeMap<String, String>) -> std::result::Result<(Found, Vec<String>), Refusal> {
    let no = |reason: &str| (reason.to_string(), vec![]);
    let entity = v.entities.iter().find(|e| e.id == contract).ok_or_else(|| no("contract_unknown"))?;
    if entity.network != v.network {
        return Err(no("other_network"));
    }
    if v.entities.iter().filter(|e| e.id == contract).count() != 1 {
        return Err(no("contract_ambiguous"));
    }
    let block = whole(&v.block).filter(|b| *b >= 0).ok_or_else(|| no("dossier_block_invalid"))?;
    let cutoff = v.known_at.as_str().and_then(|s| instant(s).ok());
    let pick = |subject: &str, predicate: &str, value: fn(&Object) -> Option<&str>| {
        let all: Vec<&Claim> = v.claims.iter().filter(|c| c.subject == subject && c.predicate == predicate).collect();
        let ids = || all.iter().map(|c| c.id.clone()).collect();
        let first = *all.first().ok_or_else(|| (format!("{predicate}_unknown"), vec![]))?;
        if all.iter().any(|c| c.disputed) {
            return Err((format!("{predicate}_disputed"), ids()));
        }
        if !all.iter().all(|c| SOLID.contains(&c.weakest_class.as_str())) {
            return Err((format!("{predicate}_not_observed"), ids()));
        }
        let mut valid = first.effective;
        let subject_value = value(&first.object).filter(|s| !s.is_empty()).ok_or_else(|| (format!("{predicate}_malformed"), ids()))?;
        for claim in &all {
            if !claim.within_view(block, cutoff, v.synthetic) {
                return Err((format!("{predicate}_outside_view"), ids()));
            }
            let claim_value = value(&claim.object).filter(|s| !s.is_empty()).ok_or_else(|| (format!("{predicate}_malformed"), ids()))?;
            if claim_value != subject_value {
                return Err((format!("{predicate}_disputed"), ids()));
            }
            valid = valid.intersect(claim.effective);
        }
        Ok((subject_value, valid, ids()))
    };
    let (implementation, contract_valid, ids) = pick(contract, "implemented_by", |o| o.entity.as_deref().filter(|_| o.value.is_none()))?;
    let mut implementations = v.entities.iter().filter(|e| e.id == implementation);
    match (implementations.next(), implementations.next()) {
        (_, Some(_)) => return Err(("implementation_ambiguous".into(), ids)),
        (Some(e), _) if e.network != v.network => return Err(("implementation_other_network".into(), ids)),
        (None, _) if !v.synthetic => return Err(("implementation_unknown".into(), ids)),
        _ => {}
    }
    let (release, release_valid, release_ids) = pick(implementation, "release", |o| o.value.as_ref().and_then(Value::as_str).filter(|_| o.entity.is_none()))?;
    let Some(calculation) = calculations.get(&format!("{}@{release}", v.protocol_id)) else { return Err(("no_calculation_for_release".into(), release_ids)) };
    let found = Found::Identified {
        calculation: calculation.clone(),
        implementation: implementation.into(),
        release: release.into(),
        address: Box::new(entity.address.clone()),
        valid: contract_valid.intersect(release_valid),
        scheduled: Box::new(v.scheduled.clone()),
        code_hash: "not_recorded",
    };
    Ok((found, [ids, release_ids].concat()))
}
