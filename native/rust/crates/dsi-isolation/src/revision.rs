//! Evidence names the commit whose code ran. So the checkout has to be exactly that commit, and this program has to be
//! built from it: a program can be older than the folder that it lies in.
use crate::refusal;
use crate::tree::git;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::{digest, sha256};
use dsi_policy::shapes::is_revision;
use serde_json::Value;
use std::path::Path;

macro_rules! built_from {
    ($($path:literal),* $(,)?) => { [$(($path, include_str!(concat!("../", $path)))),*] };
}
/// What this program was built from: this crate, and the exact versions of everything that it uses.
const SOURCE: [(&str, &str); 22] = built_from![
    "Cargo.toml",
    "data/evaluation-rules.v1.json",
    "native/jail.c",
    "native/probe.c",
    "src/bin/dsi-probe.rs",
    "src/command.rs",
    "src/host.rs",
    "src/image.rs",
    "src/leased.rs",
    "src/lib.rs",
    "src/limits.rs",
    "src/main.rs",
    "src/options.rs",
    "src/probes.rs",
    "src/revision.rs",
    "src/runner.rs",
    "src/seccomp.rs",
    "src/service.rs",
    "src/tree.rs",
    "src/weakened.rs",
    "../../Cargo.toml",
    "../../Cargo.lock",
];
const HERE: &str = "native/rust/crates/dsi-isolation/";

/// The files with their path in the repository.
pub fn source() -> impl Iterator<Item = (String, &'static str)> {
    SOURCE.into_iter().map(|(p, text)| (p.strip_prefix("../../").map_or_else(|| format!("{HERE}{p}"), |up| format!("native/rust/{up}")), text))
}

/// Binds the Rust supervisor and service to the same source inventory used by the revision check.
pub(crate) fn source_digest() -> Result<String> {
    digest(&Value::Object(source().map(|(path, text)| (path, sha256(text.as_bytes()).into())).collect()))
}

/// Refuses unless `checkout` is exactly `revision`, without any change, and this program was built from it.
pub fn check(checkout: &Path, revision: &str) -> Result<()> {
    if !is_revision(revision) {
        return Err(refusal("revision_not_pinned", ""));
    }
    let unreadable = |_| DsiError::new(Kind::Unavailable, "revision_not_checkable");
    let drift = |code: &str| Err(DsiError::new(Kind::Drift, code));
    let head = git(checkout, &["rev-parse", "HEAD"], vec![]).map_err(unreadable)?;
    let changes = git(checkout, &["status", "--porcelain"], vec![]).map_err(unreadable)?;
    if head.trim_ascii() != revision.as_bytes() || !changes.is_empty() {
        return drift("revision_is_not_the_checkout");
    }
    for (path, text) in source() {
        // From the commit, because an index can hide a changed file. A file that is not in it counts as different.
        if git(checkout, &["cat-file", "blob", &format!("{revision}:{path}")], vec![]).ok().as_deref() != Some(text.as_bytes()) {
            return drift("program_is_not_the_revision");
        }
    }
    Ok(())
}
