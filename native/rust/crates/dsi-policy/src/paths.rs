//! Workspace-relative path rules in two layers.
//!
//! [`check_relative_path`] looks at the text and is used before any file is
//! touched. [`resolve_inside`] walks the real tree and refuses every link on the
//! way. A path that passes the first can still be redirected by a link that is
//! made later, so the code that opens the file has to use the second.
use dsi_contracts::error::{DsiError, Kind, fail};
use std::fs;
use std::io::ErrorKind;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

const DENIED_SEGMENTS: [&str; 16] = [
    ".git",
    ".ssh",
    ".aws",
    ".gnupg",
    ".docker",
    ".kube",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".dev.vars",
    ".git-credentials",
    ".wrangler",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    ".password-store",
];
const DENIED_ENDINGS: [&str; 5] = [".pem", ".p12", ".pfx", ".keystore", ".jks"];

/// Credential and authority files that no role may name, at any depth.
fn is_denied(segment: &str) -> bool {
    let l = segment.to_ascii_lowercase();
    DENIED_SEGMENTS.contains(&l.as_str()) || l == ".env" || l.starts_with(".env.") || DENIED_ENDINGS.iter().any(|e| l.ends_with(e))
}

/// None when acceptable, otherwise a denial code.
pub fn check_relative_path(p: &str) -> Option<&'static str> {
    // Printable ASCII only: no NUL, control, direction, homoglyph or normalisation
    // tricks. "%" is excluded so that no later decoder makes a parent reference.
    if p.is_empty()
        || p.len() > 512
        || !p.bytes().all(|b| (0x20..=0x7e).contains(&b))
        || p.contains(['\\', '%', ':', '*', '?', '"', '<', '>', '|'])
        || p.starts_with(' ')
        || p.ends_with(' ')
    {
        return Some("path_invalid");
    }
    if p.starts_with(['/', '~']) || p.split('/').any(|s| s == "..") {
        return Some("path_escape");
    }
    if p.split('/').any(|s| s.is_empty() || s.ends_with(['.', ' '])) {
        return Some("path_invalid");
    }
    p.split('/').any(is_denied).then_some("path_credential")
}

/// Absolute path of `rel` under `root`. Refuses links, hard links, special
/// files and anything but a folder on the way.
pub fn resolve_inside(root: &Path, rel: &str, must_exist: bool) -> Result<PathBuf, DsiError> {
    if let Some(code) = check_relative_path(rel) {
        return fail(Kind::Refused, code);
    }
    let mut at = fs::canonicalize(root).map_err(|_| DsiError::new(Kind::Refused, "path_unreadable"))?;
    let last = rel.split('/').count() - 1;
    for (i, part) in rel.split('/').enumerate() {
        at.push(part);
        let st = match fs::symlink_metadata(&at) {
            Ok(st) => st,
            Err(e) if e.kind() == ErrorKind::NotFound && !must_exist => continue,
            Err(e) if e.kind() == ErrorKind::NotFound => return fail(Kind::Refused, "path_missing"),
            Err(_) => return fail(Kind::Refused, "path_unreadable"),
        };
        let kind = st.file_type();
        if kind.is_symlink() {
            return fail(Kind::Refused, "path_symlink");
        }
        if i < last && !kind.is_dir() {
            return fail(Kind::Refused, "path_invalid");
        }
        if !kind.is_dir() && !kind.is_file() {
            return fail(Kind::Refused, "path_special_file");
        }
        if kind.is_file() && st.nlink() > 1 {
            return fail(Kind::Refused, "path_hardlink");
        }
    }
    Ok(at)
}
