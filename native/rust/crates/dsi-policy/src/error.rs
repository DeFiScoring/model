//! Typed failures that map to the shared exit codes in `contracts/exit-codes.v1.json`.
use std::fmt;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Failed,
    Usage,
    Refused,
    Drift,
    Abstained,
    Unavailable,
    Internal,
}

impl Kind {
    pub const fn exit(self) -> u8 {
        match self {
            Kind::Failed => 1,
            Kind::Usage => 2,
            Kind::Refused => 3,
            Kind::Drift => 4,
            Kind::Abstained => 5,
            Kind::Unavailable => 6,
            Kind::Internal => 70,
        }
    }
    pub const fn name(self) -> &'static str {
        match self {
            Kind::Failed => "failed",
            Kind::Usage => "usage",
            Kind::Refused => "refused",
            Kind::Drift => "drift",
            Kind::Abstained => "abstained",
            Kind::Unavailable => "unavailable",
            Kind::Internal => "internal",
        }
    }
}

/// `code` is a fixed reason that is safe to log. `detail` holds places, never values.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DsiError {
    pub kind: Kind,
    pub code: &'static str,
    pub detail: String,
}

impl DsiError {
    pub fn new(kind: Kind, code: &'static str) -> Self {
        Self {
            kind,
            code,
            detail: String::new(),
        }
    }
    pub fn with(kind: Kind, code: &'static str, detail: String) -> Self {
        Self { kind, code, detail }
    }
}

pub fn fail<T>(kind: Kind, code: &'static str) -> Result<T, DsiError> {
    Err(DsiError::new(kind, code))
}

impl fmt::Display for DsiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.detail.is_empty() {
            f.write_str(self.code)
        } else {
            write!(f, "{}: {}", self.code, self.detail)
        }
    }
}
impl std::error::Error for DsiError {}
