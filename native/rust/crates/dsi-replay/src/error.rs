use dsi_contracts::DsiError;
pub use dsi_contracts::Kind;
use std::fmt;

/// A refusal of a domain calculation. It becomes a [`DsiError`] at the boundary
/// of a process. Here the code is static text, so nothing that somebody sent can
/// get into it, and a caller can match on it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Error {
    /// Class of the failure.
    pub kind: Kind,
    /// Stable reason in snake case, safe to log.
    pub code: &'static str,
    /// Part of the input. Never log it.
    pub detail: Option<String>,
}

/// Result with a DSI refusal.
pub type Result<T> = std::result::Result<T, Error>;

impl Error {
    /// Malformed input.
    #[must_use]
    pub const fn usage(code: &'static str) -> Self {
        Self { kind: Kind::Usage, code, detail: None }
    }
    /// Refused by a rule.
    #[must_use]
    pub const fn refused(code: &'static str) -> Self {
        Self { kind: Kind::Refused, code, detail: None }
    }
    /// A digest or revision does not match.
    #[must_use]
    pub const fn drift(code: &'static str) -> Self {
        Self { kind: Kind::Drift, code, detail: None }
    }
    /// Adds the refused input for the caller.
    #[must_use]
    pub fn with(mut self, detail: impl Into<String>) -> Self {
        self.detail = Some(detail.into());
        self
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.code)
    }
}
impl std::error::Error for Error {}

/// The detail stays behind, because the detail of a [`DsiError`] may be shown.
impl From<Error> for DsiError {
    fn from(e: Error) -> Self {
        Self::new(e.kind, e.code)
    }
}
