//! Scenario records. A record holds everything that is needed to run a
//! scenario again and to get the same digest.
use crate::contagion::{Limits, Network, clear};
use crate::hypotheses::{Hypothesis, Path, simulated_breach};
use crate::{Error, Result, cascade::cascade, comparison::compare_stresses, laboratory::assess_stress, need, read, write};
use dsi_replay::canonical::{digest, is_safe};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;

/// What a scenario can run.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[allow(missing_docs)] // named after the functions
pub enum Method {
    #[serde(rename = "cascade/1")]
    Cascade,
    #[serde(rename = "stress/1")]
    Stress,
    #[serde(rename = "stress-comparison/1")]
    StressComparison,
    #[serde(rename = "clearing/1")]
    Clearing,
    #[serde(rename = "clearing-bounds/1")]
    ClearingBounds,
    #[serde(rename = "simulated-breach/1")]
    SimulatedBreach,
}
/// A piece of evidence at one revision.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Evidence {
    /// Digest of its content.
    pub digest: String,
    /// Its revision.
    pub revision: u32,
}
/// What to run.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Spec {
    /// Its name.
    pub id: String,
    /// How.
    pub method: Method,
    /// On what evidence. At least one.
    pub evidence: Vec<Evidence>,
    /// Start of the generator, for a method that uses one.
    #[serde(default)]
    pub seed: Option<i64>,
    /// At least one.
    pub assumptions: Vec<String>,
    /// Input of the method.
    pub input: Value,
}
/// A scenario that was run.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    /// Always `dsi-scenario-record/1`.
    pub schema: String,
    /// What was run.
    pub spec: Spec,
    /// Its digest.
    pub spec_digest: String,
    /// What came out.
    pub result: Value,
    /// Its digest.
    pub result_digest: String,
}
const SCHEMA: &str = "dsi-scenario-record/1";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StressInput {
    stress: String,
    #[serde(default = "five")]
    points: i64,
}
const fn five() -> i64 {
    5
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LevelInput {
    level: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BoundsInput {
    network: Network,
    limits: Limits,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct GateInput {
    hypothesis: Hypothesis,
    #[serde(rename = "dataFrom")]
    data_from: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BreachInput {
    parameters: Path,
    gate: GateInput,
}

fn sha256(x: &str) -> bool {
    x.len() == 64 && x.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}
/// Runs a scenario.
///
/// # Errors
/// Without versioned evidence or assumptions, with a seed that the method does not use, and when the method refuses its input.
pub fn run_scenario(spec: Spec) -> Result<Record> {
    let named = !spec.id.is_empty() && !spec.evidence.is_empty() && spec.evidence.iter().all(|e| sha256(&e.digest));
    need(named, "versioned_evidence_required")?;
    need(spec.evidence.iter().map(|e| &e.digest).collect::<HashSet<_>>().len() == spec.evidence.len(), "evidence_listed_twice")?;
    need(!spec.assumptions.is_empty() && !spec.assumptions.iter().any(String::is_empty), "assumptions_required")?;
    let input = &spec.input;
    let result = match (spec.method, spec.seed) {
        (Method::SimulatedBreach, Some(seed)) if is_safe(seed) => {
            let i: BreachInput = read(input)?;
            write(&simulated_breach(&i.parameters, seed, &i.gate.hypothesis, &i.gate.data_from)?)?
        }
        (Method::SimulatedBreach, _) => return Err(Error::usage("seed_required")),
        (_, Some(_)) => return Err(Error::usage("method_uses_no_seed")),
        (Method::Cascade, None) => cascade(input)?,
        (Method::Stress, None) => {
            let i: StressInput = read(input)?;
            assess_stress(&i.stress, i.points)?
        }
        (Method::StressComparison, None) => compare_stresses(&read::<LevelInput>(input)?.level)?,
        (Method::Clearing, None) => clear(input)?,
        (Method::ClearingBounds, None) => {
            let i: BoundsInput = read(input)?;
            write(&i.network.bounds(&i.limits)?)?
        }
    };
    Ok(Record { schema: SCHEMA.into(), spec_digest: digest(&write(&spec)?)?, spec, result_digest: digest(&result)?, result })
}
/// Whether a stored record gives the same digests again.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Reproduction {
    /// Whether both digests match, and the stored result has the stored digest.
    pub reproduced: bool,
    /// The digest of what was run.
    pub spec_digest: String,
    /// The digest of what came out now.
    pub result_digest: String,
}
/// Runs a stored record again.
///
/// # Errors
/// As [`run_scenario`].
pub fn reproduce(record: &Record) -> Result<Reproduction> {
    let r = run_scenario(record.spec.clone())?;
    let same = r.spec_digest == record.spec_digest
        && r.result_digest == record.result_digest
        && digest(&record.result)? == record.result_digest
        && record.schema == SCHEMA;
    Ok(Reproduction { reproduced: same, spec_digest: r.spec_digest, result_digest: r.result_digest })
}
