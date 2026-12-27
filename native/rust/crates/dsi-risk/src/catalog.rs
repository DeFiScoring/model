//! Method catalog. Every category has at least one method, and every method
//! states what it measures, on what, and when it must not answer.
//! `implemented_by` is `None` where there is no calculator, with the reason in
//! `gap`. There is no aggregate across methods.
use crate::{Error, Result};
use serde::{Deserialize, Serialize};

/// Kinds of risk.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
#[allow(missing_docs)] // the names say it
pub enum Category {
    Market,
    Liquidity,
    Collateral,
    Counterparty,
    SmartContract,
    Oracle,
    Governance,
    Bridge,
    Concentration,
    Leverage,
    Operational,
    Systemic,
}
/// All of them.
pub const CATEGORIES: [Category; 12] = [
    Category::Market,
    Category::Liquidity,
    Category::Collateral,
    Category::Counterparty,
    Category::SmartContract,
    Category::Oracle,
    Category::Governance,
    Category::Bridge,
    Category::Concentration,
    Category::Leverage,
    Category::Operational,
    Category::Systemic,
];
/// One method.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Method {
    /// Its name.
    pub id: String,
    /// The kind of risk.
    pub category: Category,
    /// What it measures.
    pub measures: String,
    /// In which unit.
    pub unit: String,
    /// Over which time.
    pub horizon: String,
    /// On what.
    pub population: String,
    /// What happens with missing data.
    pub missingness: String,
    /// What is said about uncertainty.
    pub uncertainty: String,
    /// What it rests on.
    pub assumptions: Vec<String>,
    /// Class of the result.
    pub evidence_class: String,
    /// When it must not answer.
    pub failure_conditions: Vec<String>,
    /// The naive answer to compare with.
    pub baseline: String,
    /// Path of the function.
    pub implemented_by: Option<String>,
    /// What is missing.
    pub gap: Option<String>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Catalog {
    schema: String,
    methods: Vec<Method>,
}
/// Reads the catalog.
///
/// # Errors
/// When the built-in file is broken.
pub fn methods() -> Result<Vec<Method>> {
    let c: Catalog = serde_json::from_str(include_str!("../data/methods.v1.json")).map_err(|_| Error::drift("catalog_malformed"))?;
    if c.schema == "dsi-risk-methods/1" { Ok(c.methods) } else { Err(Error::drift("catalog_schema")) }
}
