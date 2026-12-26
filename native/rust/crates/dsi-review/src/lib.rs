//! Independent verification of candidate patches.
//!
//! The verifier trusts nothing that the writer says. It reads the base from Git objects, applies static checks, runs its
//! own cases on the base and on the candidate in fresh workspaces, and signs a receipt. A receipt, a review and an approval
//! are different things, and nothing here turns one into another. Nothing here reaches a real service either.
use dsi_contracts::error::{DsiError, Kind};
use serde_json::{Value, json};
use std::borrow::Cow;

pub mod bundle;
pub mod candidate;
pub mod checks;
pub mod command;
pub mod evidence;
pub mod office;
mod pattern;
pub mod receipt;
pub mod service;
pub mod submit;
pub mod verify;

/// Why a check does not pass. It never holds content of a file.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Finding {
    /// The reason.
    pub code: Cow<'static, str>,
    /// The file, if there is one.
    pub path: Option<String>,
}
impl Finding {
    pub(crate) fn new(code: &'static str, path: Option<&str>) -> Self {
        Self { code: Cow::Borrowed(code), path: path.map(str::to_owned) }
    }
    /// `{ code, path }`.
    #[must_use]
    pub fn to_value(&self) -> Value {
        json!({ "code": self.code, "path": self.path })
    }
}
/// The findings as the list that a receipt names by digest.
#[must_use]
pub fn list(findings: &[Finding]) -> Value {
    Value::Array(findings.iter().map(Finding::to_value).collect())
}

fn no<T>(code: &str) -> Result<T, DsiError> {
    Err(DsiError::new(Kind::Refused, code))
}
