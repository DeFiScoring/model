//! Typed failures. Each kind has one exit code, from `contracts/exit-codes.v1.json`.
use std::fmt;

/// The class of a failure. It selects the exit code.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Kind {
    /// A check ran and its result is negative.
    Failed,
    /// The command line or an input file is malformed.
    Usage,
    /// Policy, scope or a missing approval refused the operation.
    Refused,
    /// A pinned revision, digest or lease no longer matches.
    Drift,
    /// Evidence is insufficient. No answer was produced.
    Abstained,
    /// A required local dependency or isolation feature is absent.
    Unavailable,
    /// Unexpected. Treat it as a bug and never as a pass.
    Internal,
}

/// The exit code of a command that did what was asked.
pub const EXIT_OK: u8 = 0;

impl Kind {
    /// Every kind, in the order of the exit codes.
    pub const ALL: [Self; 7] = [Self::Failed, Self::Usage, Self::Refused, Self::Drift, Self::Abstained, Self::Unavailable, Self::Internal];

    /// The exit code of this kind.
    #[must_use]
    pub const fn exit(self) -> u8 {
        match self {
            Self::Failed => 1,
            Self::Usage => 2,
            Self::Refused => 3,
            Self::Drift => 4,
            Self::Abstained => 5,
            Self::Unavailable => 6,
            Self::Internal => 70,
        }
    }

    /// The name in the contract.
    #[must_use]
    pub const fn name(self) -> &'static str {
        match self {
            Self::Failed => "failed",
            Self::Usage => "usage",
            Self::Refused => "refused",
            Self::Drift => "drift",
            Self::Abstained => "abstained",
            Self::Unavailable => "unavailable",
            Self::Internal => "internal",
        }
    }

    /// The kind with this name. An unknown name is no kind.
    #[must_use]
    pub fn from_name(name: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|k| k.name() == name)
    }
}

/// A failure that a person or another process can act on.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DsiError {
    /// The class, which selects the exit code.
    pub kind: Kind,
    /// A stable `snake_case` reason. It is safe to log.
    pub code: String,
    /// Text for a person. It must not hold a secret or raw input.
    pub detail: String,
}

/// The result of an operation that can fail with a typed error.
pub type Result<T> = std::result::Result<T, DsiError>;

impl DsiError {
    /// An error without a detail.
    pub fn new(kind: Kind, code: impl Into<String>) -> Self {
        Self { kind, code: code.into(), detail: String::new() }
    }

    /// An error with a detail for a person.
    pub fn with(kind: Kind, code: impl Into<String>, detail: impl Into<String>) -> Self {
        Self { kind, code: code.into(), detail: detail.into() }
    }
}

impl fmt::Display for DsiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.detail.is_empty() { f.write_str(&self.code) } else { write!(f, "{}: {}", self.code, self.detail) }
    }
}

impl std::error::Error for DsiError {}

/// Shorthand for an error result without a detail.
///
/// # Errors
/// Always.
pub fn fail<T>(kind: Kind, code: &str) -> Result<T> {
    Err(DsiError::new(kind, code))
}
