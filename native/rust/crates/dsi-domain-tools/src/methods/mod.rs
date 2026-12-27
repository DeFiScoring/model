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
pub struct Context {
    /// The moment of the question, as it was written.
    pub as_of: String,
    /// The same in milliseconds.
    pub now: i64,
    /// The chain, when the method is about one.
    pub chain_id: Option<String>,
}
impl Context {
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
fn whole(x: &impl Serialize) -> Result<Outcome> {
    json(x).map(Outcome::Calculated)
}
/// The answer of an engine that can say `abstained` itself.
fn unless_abstained(v: Value, reason: &'static str) -> Outcome {
    if v["state"] == "abstained" { Outcome::Abstained(reason) } else { Outcome::Calculated(v) }
}
