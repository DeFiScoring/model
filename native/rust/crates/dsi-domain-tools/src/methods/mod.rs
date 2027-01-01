//! Reads the input of each method and calls the engine that already exists. No rule of a protocol is in here.
pub(crate) mod chain;
pub(crate) mod exposure;
pub(crate) mod governance;
pub(crate) mod lending;
pub(crate) mod liquidity;
pub(crate) mod observed;
pub(crate) mod oracle;
pub(crate) mod shares;
pub(crate) mod stress;

use dsi_replay::{Error, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// What a method knows beside its input. An input never repeats the time or the chain.
#[derive(Clone, Debug)]
pub struct Context<'a> {
    /// The moment of the question, as it was written.
    pub as_of: String,
    /// The same in milliseconds.
    pub now: i64,
    /// The chain, when the method is about one.
    pub chain_id: Option<String>,
    /// Maximum age of cited evidence in seconds.
    pub max_age_seconds: u32,
    /// Evidence already checked for standing and finality by the call.
    pub evidence: &'a [crate::call::Evidence],
}
impl Context<'_> {
    fn chain(&self) -> Result<&str> {
        self.chain_id.as_deref().ok_or(Error::usage("chain_required"))
    }
    /// Whole seconds, as contracts count them.
    const fn seconds(&self) -> i64 {
        self.now.div_euclid(1000)
    }
}
/// What an engine said.
#[derive(Clone, Debug, PartialEq)]
pub enum Outcome {
    /// The whole answer.
    Calculated(Value),
    /// A part of it, and why the rest is missing.
    Partial(Value, &'static str),
    /// No answer, and why.
    Abstained(&'static str),
}

fn input<T: for<'de> Deserialize<'de>>(v: &Value) -> Result<T> {
    T::deserialize(v).map_err(|_| Error::usage("input_malformed"))
}
fn json(x: &impl Serialize) -> Result<Value> {
    serde_json::to_value(x).map_err(|_| Error::usage("result_not_json"))
}
/// Refuses an object without these fields. The engines fill them in, and here a caller has to state them, if only as `null`.
fn stated(v: &Value, fields: &[&str]) -> Result<()> {
    if fields.iter().all(|k| v.get(k).is_some()) { Ok(()) } else { Err(Error::usage("input_malformed")) }
}
/// A part when something was not known or stays without an answer, and else the whole.
fn part_if(missing: bool, why: &'static str, x: &impl Serialize) -> Result<Outcome> {
    let out = json(x)?;
    Ok(if missing { Outcome::Partial(out, why) } else { Outcome::Calculated(out) })
}
fn whole(x: &impl Serialize) -> Result<Outcome> {
    json(x).map(Outcome::Calculated)
}
/// The answer of an engine that can say `abstained` itself.
fn unless_abstained(v: Value, reason: &'static str) -> Outcome {
    if v["state"] == "abstained" { Outcome::Abstained(reason) } else { Outcome::Calculated(v) }
}
