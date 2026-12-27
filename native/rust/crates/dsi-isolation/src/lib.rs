//! Runs untrusted commands on a copy of one pinned commit in a disposable Linux jail and gives back a screened text diff.
//!
//! It refuses instead of relaxing. A missing feature, a failed probe, a changed image or a host that nobody attested as
//! disposable means that nothing runs. A result from here is never an approval.
//!
//! `unsafe` is forbidden in this workspace, and a jail needs `fork` and raw system calls. `native/jail.c` keeps that part
//! small and in one place. It is compiled on the host, and its digest is part of what the probes qualify.
pub mod command;
pub mod host;
pub mod image;
pub mod leased;
pub mod limits;
pub mod options;
pub mod probes;
pub mod revision;
pub mod runner;
pub mod seccomp;
pub mod service;
pub mod tree;
#[cfg(all(test, feature = "jail-tests"))]
mod weakened;

use dsi_contracts::error::{DsiError, Kind};

/// The typed error of a refusal here. `detail` is a short list of codes or a path, never the content of a file.
pub fn refusal(code: &str, detail: impl Into<String>) -> DsiError {
    const DRIFT: [&str; 4] = ["not_qualified", "changed", "mismatch", "digest"];
    const REFUSED: [&str; 17] = [
        "refused",
        "denied",
        "invalid",
        "unknown",
        "out_of_range",
        "unsafe",
        "unsupported",
        "not_pinned",
        "not_commit",
        "too_large",
        "binary",
        "symlink",
        "special",
        "busy",
        "closed",
        "halted",
        "withdrawn",
    ];
    let has = |l: &[&str]| l.iter().any(|x| code.contains(x));
    let kind = if has(&DRIFT) {
        Kind::Drift
    } else if has(&REFUSED) {
        Kind::Refused
    } else {
        Kind::Unavailable
    };
    DsiError::with(kind, code, detail)
}
pub(crate) fn no<T>(code: &str) -> dsi_contracts::error::Result<T> {
    Err(refusal(code, ""))
}
