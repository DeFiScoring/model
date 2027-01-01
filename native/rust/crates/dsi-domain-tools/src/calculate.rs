//! Runs one method and writes down what the result rests on.
use crate::call::{Call, Checked};
use crate::catalog::{Method, NO_ASSURANCE_WITHDRAWALS, Rule};
use crate::methods::{Context, Outcome};
use dsi_replay::canonical::digest;
use dsi_replay::{Error, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

/// Name of the receipt.
pub const RECEIPT: &str = "dsi.domain-receipt/1";
/// A receipt carrying explicit version 2 request bindings.
pub const BOUND_RECEIPT: &str = "dsi.domain-receipt/2";
/// Reasons of the engines that mean: the input is right, and there is still no number for it.
const NO_NUMBER: [&str; 9] = [
    "u64_overflow",
    "u256_overflow",
    "u256_underflow",
    "missing_price",
    "price_required",
    "quote_is_zero",
    "scale_below_one",
    "liabilities_required",
    "nothing_held",
];

/// Which program calculated. Both are the same for the same binary.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Build {
    /// Version of this crate.
    pub version: String,
    /// SHA-256 of the program file.
    pub digest: String,
}
/// An answer with its receipt.
#[derive(Clone, Debug, PartialEq)]
pub struct Calculated {
    /// `calculated`, `partial` or `abstained`.
    pub state: &'static str,
    /// Why it is not the whole answer.
    pub reason: Option<&'static str>,
    /// The result of the engine, or null.
    pub result: Value,
    /// What it rests on. Equal calls to equal programs give equal receipts.
    pub receipt: Value,
}
impl Calculated {
    /// The answer for a reader in another language.
    ///
    /// # Errors
    /// Never for a value that this crate made.
    pub fn to_value(&self) -> Result<Value> {
        Ok(json!({ "state": self.state, "reason": self.reason, "result": self.result, "receipt": self.receipt, "receipt_digest": digest(&self.receipt)? }))
    }
}

/// The recorded sources. For a chain only those of that chain.
fn sources(m: &Method, chain: Option<&str>) -> Result<Vec<Value>> {
    let mut all = m.sources()?;
    if m.rule == Rule::Networks {
        all.retain(|s| s["network"].as_str() == chain);
    }
    Ok(all)
}

/// Calculates a checked call. Nothing outside the arguments has an influence.
///
/// # Errors
/// When an engine refuses the input. Evidence that is too weak, or a missing number, is an abstention and no error.
pub fn calculate(raw: &Value, x: &Checked, build: &Build) -> Result<Calculated> {
    if x.call.binding.as_ref().is_some_and(|binding| &binding.engine != build) {
        return Err(Error::refused("tool_mismatch"));
    }
    let Checked { call, method, now, abstain } = x;
    let c = Context { as_of: call.as_of.clone(), now: *now, chain_id: call.chain_id.clone() };
    let outcome = match abstain {
        Some(why) => Outcome::Abstained(why),
        None => match (method.run)(&c, &call.input) {
            Err(e) if NO_NUMBER.contains(&e.code) => Outcome::Abstained(e.code),
            other => other?,
        },
    };
    let (state, reason, result) = match outcome {
        Outcome::Calculated(v) => ("calculated", None, v),
        Outcome::Partial(v, why) => ("partial", Some(why), v),
        Outcome::Abstained(why) => ("abstained", Some(why), Value::Null),
    };
    // A binary fraction would carry a rounding that nobody stated.
    if !crate::call::is_exact(&result) {
        return Err(Error::drift("result_not_exact"));
    }
    let evidence = serde_json::to_value(&call.evidence).map_err(|_| Error::usage("evidence_malformed"))?;
    let supplied_withdrawals = method.id == "assurance.claim" && result["completeness"].get("withdrawn_evidence").is_some();
    let assumptions: Vec<_> = method
        .assumptions
        .iter()
        .map(|&note| if supplied_withdrawals && note == NO_ASSURANCE_WITHDRAWALS { "only withdrawals supplied with the request are considered" } else { note })
        .collect();
    let receipt = json!({
        "schema": RECEIPT, "tool": { "name": crate::service::TOOL, "version": build.version, "digest": build.digest },
        "method": {
            "id": method.id, "version": method.version, "units": method.units, "rounding": method.rounding, "assumptions": assumptions,
            "sources": sources(method, call.chain_id.as_deref())?, "independent_reference": method.independent_reference,
        },
        "as_of": call.as_of, "chain_id": call.chain_id, "revision": call.revision, "numeraire": call.numeraire, "max_age_seconds": call.max_age_seconds,
        "basis": if call.is_scenario() { "scenario" } else { "observed" }, "evidence": evidence, "evidence_class": "deterministic_calculation",
        "call_digest": digest(raw)?, "input_digest": call.input_digest, "state": state, "reason": reason, "result_digest": digest(&result)?,
        "limitation": "A calculation from the given evidence. It is no score, grade, probability, approval or advice.",
    });
    let receipt = if let Some(binding) = &call.binding {
        let mut bound = receipt;
        bound["schema"] = json!(BOUND_RECEIPT);
        bound["binding"] = json!(binding);
        bound
    } else {
        receipt
    };
    Ok(Calculated { state, reason, result, receipt })
}

/// Reads, checks and calculates.
///
/// # Errors
/// As [`Call::read`], [`Call::check`] and [`calculate`].
pub fn answer(raw: &Value, build: &Build) -> Result<Calculated> {
    calculate(raw, &Call::read(raw)?.check()?, build)
}
