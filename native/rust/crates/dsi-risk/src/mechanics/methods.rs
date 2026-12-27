//! What each calculation rests on. A caller must show this with a number: the
//! unit, the direction of rounding, the assumptions and the exact source.
//!
//! Rules were read from the source and written again from their arithmetic. No
//! contract code is copied. A deployed contract can run other code:
//! [`super::deployment`] finds the release that a contract ran at a block.
use crate::{Error, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Where a rule was read.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(untagged, deny_unknown_fields)]
pub enum Source {
    /// A published package.
    Package {
        /// Address of the registry.
        registry: String,
        /// Its name.
        name: String,
        /// Its version.
        version: String,
        /// Digest of the package.
        tarball_sha256: String,
        /// Day on which it was read.
        read_on: String,
    },
    /// A file at a commit.
    File {
        /// Address of the repository.
        repository: String,
        /// The commit.
        commit: String,
        /// The file.
        path: String,
        /// Digest of the file, where it was recorded.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        sha256: Option<String>,
        /// Day on which it was read.
        read_on: String,
    },
    /// A definition of this repository.
    Own {
        /// Where it is defined.
        definition: String,
    },
}
/// One calculation.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Method {
    /// The module here.
    pub module: String,
    /// Units of inputs and results.
    pub units: String,
    /// Direction of rounding.
    pub rounding: String,
    /// What it rests on.
    pub assumptions: Vec<String>,
    /// The release that it follows.
    pub version: String,
    /// Where the rule was read.
    pub source: Vec<Source>,
}
/// All calculations, and the variants that have none.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Catalog {
    /// Always `dsi-mechanics-methods/1`.
    pub schema: String,
    /// By name.
    pub methods: BTreeMap<String, Method>,
    /// Why a variant has no calculation. A caller must refuse it and must not take the nearest one.
    pub unsupported: BTreeMap<String, String>,
}
/// Reads the catalog.
///
/// # Errors
/// When the built-in file is broken.
pub fn catalog() -> Result<Catalog> {
    let c: Catalog = serde_json::from_str(include_str!("../../data/mechanics.v1.json")).map_err(|_| Error::drift("catalog_malformed"))?;
    if c.schema == "dsi-mechanics-methods/1" { Ok(c) } else { Err(Error::drift("catalog_schema")) }
}
/// One method.
///
/// # Errors
/// `unsupported_variant` for a variant that is known to have none, and `unknown_method` for any other name.
pub fn method(id: &str) -> Result<Method> {
    let mut c = catalog()?;
    let code = if c.unsupported.contains_key(id) { "unsupported_variant" } else { "unknown_method" };
    c.methods.remove(id).ok_or_else(|| Error::refused(code).with(id))
}
