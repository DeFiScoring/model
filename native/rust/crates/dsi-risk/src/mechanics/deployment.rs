//! Which calculation applies to one contract at one block. It reads a dossier
//! view of #19 and never guesses: no claim, a disputed claim or a mere
//! hypothesis gives a refusal.
use crate::{Error, Result};
use dsi_replay::canonical::compare;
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
    synthetic: Value,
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
    weakest_class: String,
    effective: Effective,
}
#[derive(Clone, Debug, Default, Deserialize)]
struct Object {
    entity: Option<String>,
    value: Option<Value>,
}
#[derive(Clone, Debug, Deserialize)]
struct Effective {
    from_block: i64,
    to_block: Option<i64>,
}

/// Blocks for which an answer holds.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Valid {
    /// The first block.
    pub from_block: i64,
    /// The end, or `None` when no end is known.
    pub to_block: Option<i64>,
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
    Ok(Identity { protocol_id, network, market, contract: contract.into(), block, known_at, synthetic, claim_ids, found })
}

type Refusal = (String, Vec<String>);
fn search(v: &View, contract: &str, calculations: &BTreeMap<String, String>) -> std::result::Result<(Found, Vec<String>), Refusal> {
    let no = |reason: &str| (reason.to_string(), vec![]);
    let entity = v.entities.iter().find(|e| e.id == contract).ok_or_else(|| no("contract_unknown"))?;
    if entity.network != v.network {
        return Err(no("other_network"));
    }
    let pick = |subject: &str, predicate: &str| {
        let all: Vec<&Claim> = v.claims.iter().filter(|c| c.subject == subject && c.predicate == predicate).collect();
        let ids: Vec<String> = all.iter().map(|c| c.id.clone()).collect();
        let first = *all.first().ok_or_else(|| (format!("{predicate}_unknown"), vec![]))?;
        if all.iter().any(|c| c.disputed) {
            return Err((format!("{predicate}_disputed"), ids));
        }
        if !all.iter().all(|c| SOLID.contains(&c.weakest_class.as_str())) {
            return Err((format!("{predicate}_not_observed"), ids));
        }
        Ok((first, ids))
    };
    let (implemented, ids) = pick(contract, "implemented_by")?;
    let implementation = implemented.object.entity.clone().ok_or_else(|| ("implemented_by_malformed".to_string(), ids.clone()))?;
    let (released, release_ids) = pick(&implementation, "release")?;
    let release = released.object.value.as_ref().and_then(Value::as_str).ok_or_else(|| ("release_malformed".to_string(), release_ids.clone()))?;
    let Some(calculation) = calculations.get(&format!("{}@{release}", v.protocol_id)) else { return Err(("no_calculation_for_release".into(), release_ids)) };
    let (a, b) = (&implemented.effective, &released.effective);
    let valid = Valid { from_block: a.from_block.max(b.from_block), to_block: a.to_block.into_iter().chain(b.to_block).min() };
    let found = Found::Identified {
        calculation: calculation.clone(),
        implementation,
        release: release.into(),
        address: Box::new(entity.address.clone()),
        valid,
        scheduled: Box::new(v.scheduled.clone()),
        code_hash: "not_recorded",
    };
    Ok((found, [ids, release_ids].concat()))
}
