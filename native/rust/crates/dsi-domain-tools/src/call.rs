//! What a caller says, and the checks that need no engine: which chain, how old, how final, and whether it contradicts itself.
use crate::calculate::Build;
use crate::catalog::{Method, Rule, Scope};
use dsi_chain::profiles::network;
use dsi_replay::canonical::{canonical, digest};
use dsi_replay::evidence::instant;
use dsi_replay::{Error, Result};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;
use std::collections::HashMap;

/// Name of the message.
pub const SCHEMA: &str = "dsi.domain-call/1";
/// A request that explicitly pins its units, build and deployment context.
pub const BOUND_SCHEMA: &str = "dsi.domain-call/2";
/// Most evidence of one call.
pub const MAX_EVIDENCE: usize = 256;

/// `null` is allowed, and leaving the field out is not.
fn stated<'de, D: Deserializer<'de>, T: Deserialize<'de>>(d: D) -> std::result::Result<Option<T>, D::Error> {
    Option::deserialize(d)
}

fn optional_deployment_id<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<Option<String>, D::Error> {
    String::deserialize(d).map(Some)
}

/// Whether somebody saw it, or it is a what-if.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Basis {
    /// Seen at a source.
    Observed,
    /// Chosen by the caller. The result is a scenario.
    Assumed,
}
/// How sure the block of an observation is. The caller states it, and `chain.finality` can work it out.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Finality {
    /// Irreversible under the rule of the network.
    Final,
    /// It can still be replaced.
    NotFinal,
    /// Nobody checked.
    Unknown,
}
/// A block.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Block {
    /// Height or slot.
    pub position: i64,
    /// Its hash.
    pub hash: String,
}

/// A caller-supplied deployment identity anchored to one of the input observations.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Deployment {
    /// Stable deployment identifier in the source register.
    pub id: String,
    /// Network of the deployment.
    pub chain_id: String,
    /// Position and hash of the observation about this deployment.
    pub block: Block,
    /// Content digest of the observation about this deployment.
    pub evidence_digest: String,
}

/// The expectations fixed by a version 2 caller before calculation.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    /// Exact method units from the catalogue.
    pub units: String,
    /// Expected build and binary digest.
    pub engine: Build,
    /// A specific deployment, or explicitly none for an aggregate or hypothetical calculation.
    #[serde(deserialize_with = "stated")]
    pub deployment: Option<Deployment>,
}
/// One thing that the input was taken from. Only its digest is here, never a link or its text.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Evidence {
    /// Its name in this call.
    pub id: String,
    /// Digest of its content.
    pub digest: String,
    /// Observed or assumed.
    pub basis: Basis,
    /// The chain that it is about.
    #[serde(deserialize_with = "stated")]
    pub chain_id: Option<String>,
    /// The block that it is about.
    #[serde(deserialize_with = "stated")]
    pub block: Option<Block>,
    /// State of that block. Needed when there is a block.
    #[serde(deserialize_with = "stated")]
    pub finality: Option<Finality>,
    /// The time that it describes.
    pub observed_at: String,
    /// When it became known.
    pub known_at: String,
    /// Deployment named by the admitted observation, on version 2 only.
    #[serde(default, skip_serializing_if = "Option::is_none", deserialize_with = "optional_deployment_id")]
    pub deployment_id: Option<String>,
}
/// One request for a calculation.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Call {
    /// [`SCHEMA`] or [`BOUND_SCHEMA`].
    pub schema: String,
    /// A name of the catalog.
    pub method: String,
    /// The version that the caller expects.
    pub method_version: String,
    /// The moment that the question is about. Nothing learned later may be used.
    pub as_of: String,
    /// The chain, for a method that is about one.
    #[serde(deserialize_with = "stated")]
    pub chain_id: Option<String>,
    /// The commit of the sources that the caller works with.
    pub revision: String,
    /// The unit of account of every value without a unit of its own, such as `USD`.
    #[serde(deserialize_with = "stated")]
    pub numeraire: Option<String>,
    /// How old an observation may be.
    pub max_age_seconds: u32,
    /// What the input was taken from.
    pub evidence: Vec<Evidence>,
    /// Digest of `input`.
    pub input_digest: String,
    /// The fields of the method.
    pub input: Value,
    /// Present only on the version 2 wire.
    pub binding: Option<Binding>,
}

fn need(ok: bool, code: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(Error::usage(code)) }
}
fn hex(s: &str, len: usize) -> bool {
    s.len() == len && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}
fn name(s: &str) -> bool {
    (1..=128).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"._:-/".contains(&b))
}
/// A number with a part after the point, or one that a reader in another language would round.
fn inexact(v: &Value) -> bool {
    match v {
        Value::Number(n) => dsi_replay::canonical::whole(v).is_none() || n.is_f64(),
        Value::Array(l) => l.iter().any(inexact),
        Value::Object(o) => o.values().any(inexact),
        _ => false,
    }
}
/// True when every number in it is a whole one that all readers keep. Money and fractions are texts.
#[must_use]
pub fn is_exact(v: &Value) -> bool {
    !inexact(v)
}

/// A call that passed, and why it can still have no answer.
#[derive(Debug)]
pub struct Checked {
    /// The call.
    pub call: Call,
    /// Its method.
    pub method: &'static Method,
    /// `as_of` in milliseconds.
    pub now: i64,
    /// Why no number may be given from this evidence, first reason first.
    pub abstain: Option<&'static str>,
}

impl Call {
    /// Reads a call.
    ///
    /// # Errors
    /// `call_malformed` when a field is missing, unknown or of another type.
    pub fn read(v: &Value) -> Result<Self> {
        let call = Self::deserialize(v).map_err(|_| Error::usage("call_malformed"))?;
        match call.schema.as_str() {
            SCHEMA => need(v.get("binding").is_none() && call.evidence.iter().all(|e| e.deployment_id.is_none()), "call_malformed")?,
            BOUND_SCHEMA if v.get("binding").is_some() => need(call.binding.is_some(), "call_malformed")?,
            _ => return Err(Error::usage("call_schema_unknown")),
        }
        Ok(call)
    }

    /// Checks everything that does not need an engine.
    ///
    /// # Errors
    /// For a call that is wrong in itself. Evidence that is only not good enough gives [`Checked::abstain`].
    pub fn check(self) -> Result<Checked> {
        let method = crate::catalog::find(&self.method)?;
        if self.method_version != method.version {
            return Err(Error::drift("method_version_unknown"));
        }
        need(hex(&self.revision, 40), "revision_malformed")?;
        need(is_exact(&self.input), "number_not_exact")?;
        if digest(&self.input)? != self.input_digest {
            return Err(Error::drift("input_digest_mismatch"));
        }
        need(canonical(&self.input)?.len() <= method.max_input_bytes, "input_too_large")?;
        need(self.numeraire.is_some() == method.numeraire, if method.numeraire { "numeraire_required" } else { "numeraire_not_used" })?;
        need(self.numeraire.as_deref().is_none_or(name), "numeraire_malformed")?;
        let now = instant(&self.as_of).map_err(|_| Error::usage("as_of_malformed"))?;
        self.right_chain(method)?;
        let abstain = self.evidence_problem(method, now)?;
        if let Some(binding) = &self.binding {
            self.check_binding(binding, method)?;
        }
        Ok(Checked { call: self, method, now, abstain })
    }

    fn check_binding(&self, binding: &Binding, method: &Method) -> Result<()> {
        if binding.units != method.units {
            return Err(Error::drift("tool_units_changed"));
        }
        need(name(&binding.engine.version) && hex(&binding.engine.digest, 64), "binding_malformed")?;
        let Some(deployment) = &binding.deployment else { return Ok(()) };
        need(name(&deployment.id) && hex(&deployment.evidence_digest, 64), "deployment_malformed")?;
        let block_matches = self.input.get("block").is_none_or(|block| {
            if block.is_object() {
                block["position"].as_i64() == Some(deployment.block.position) && block["hash"].as_str() == Some(&deployment.block.hash)
            } else {
                block.as_i64() == Some(deployment.block.position)
            }
        });
        if self.chain_id.as_ref().is_some_and(|chain| chain != &deployment.chain_id)
            || self.input.get("deployment_id").is_some_and(|id| id.as_str() != Some(&deployment.id))
            || !block_matches
        {
            return Err(Error::refused("deployment_scope_mismatch"));
        }
        if !self.evidence.iter().any(|e| {
            e.basis == Basis::Observed
                && e.chain_id.as_ref() == Some(&deployment.chain_id)
                && e.block.as_ref() == Some(&deployment.block)
                && e.digest == deployment.evidence_digest
                && e.deployment_id.as_ref() == Some(&deployment.id)
        }) {
            return Err(Error::refused("deployment_evidence_mismatch"));
        }
        if self.chain_id.is_none() && self.evidence.iter().any(|e| e.chain_id.as_ref().is_some_and(|chain| chain != &deployment.chain_id)) {
            return Err(Error::refused("deployment_scope_mismatch"));
        }
        Ok(())
    }

    fn right_chain(&self, method: &Method) -> Result<()> {
        match (method.scope, self.chain_id.as_deref()) {
            (Scope::AnyChain, None) => Ok(()),
            (Scope::AnyChain, Some(_)) => Err(Error::usage("chain_not_used")),
            (_, None) => Err(Error::usage("chain_required")),
            (scope, Some(id)) => {
                let profile = network(id).map_err(|_| Error::refused("chain_unsupported"))?;
                if scope == Scope::Evm && !id.starts_with("eip155:") { Err(Error::refused("wrong_chain_for_method").with(profile.id)) } else { Ok(()) }
            }
        }
    }

    fn evidence_problem(&self, method: &Method, now: i64) -> Result<Option<&'static str>> {
        need(!self.evidence.is_empty(), "evidence_required")?;
        need(self.evidence.len() <= MAX_EVIDENCE, "too_much_evidence")?;
        let mut stale = None;
        let mut names: HashMap<&str, &str> = HashMap::new();
        let mut blocks: HashMap<(&str, i64), &str> = HashMap::new();
        let mut conflict = None;
        for e in &self.evidence {
            need(name(&e.id) && hex(&e.digest, 64) && e.deployment_id.as_deref().is_none_or(name), "evidence_malformed")?;
            let time = |t: &str| instant(t).map_err(|_| Error::usage("evidence_malformed"));
            let (observed, known) = (time(&e.observed_at)?, time(&e.known_at)?);
            if observed > now || known > now {
                return Err(Error::refused("evidence_after_as_of"));
            }
            need(e.basis == Basis::Assumed || observed <= known, "evidence_observed_after_known")?;
            match names.insert(&e.id, &e.digest) {
                None => {}
                Some(d) if d == e.digest => return Err(Error::usage("evidence_listed_twice")),
                Some(_) => conflict = Some("evidence_conflict"),
            }
            match e.basis {
                Basis::Assumed => {
                    if !method.assumptions_allowed {
                        return Err(Error::refused("observation_required"));
                    }
                    need(e.block.is_none() && e.finality.is_none(), "assumption_has_no_block")?;
                }
                Basis::Observed if now - observed > i64::from(self.max_age_seconds) * 1000 => stale = stale.or(Some("evidence_stale")),
                Basis::Observed => {}
            }
            if let Some(id) = &e.chain_id {
                network(id).map_err(|_| Error::refused("chain_unsupported"))?;
            }
            // What a layer 2 calls final is decided on its parent chain, so only the methods about chains take evidence of both.
            let parent = || method.rule == Rule::Networks && self.chain_id.as_deref().and_then(|c| network(c).ok()?.anchor) == e.chain_id.as_deref();
            if self.chain_id.is_some() && e.chain_id != self.chain_id && (e.chain_id.is_none() || !parent()) {
                return Err(Error::refused("evidence_of_another_chain"));
            }
            need(e.block.is_some() == e.finality.is_some(), "finality_required")?;
            let Some(b) = &e.block else { continue };
            let chain = e.chain_id.as_deref().ok_or(Error::usage("block_without_chain"))?;
            need(b.position >= 0 && name(&b.hash), "evidence_malformed")?;
            if blocks.insert((chain, b.position), &b.hash).is_some_and(|h| h != b.hash) {
                conflict = Some("evidence_conflict");
            }
            // A method that judges the chain itself is there for blocks that are not final.
            if method.needs_final && e.finality != Some(Finality::Final) {
                stale = stale.or(Some("evidence_not_final"));
            }
        }
        Ok(conflict.or(stale))
    }

    /// Whether any of it is assumed.
    #[must_use]
    pub fn is_scenario(&self) -> bool {
        self.evidence.iter().any(|e| e.basis == Basis::Assumed)
    }
}
