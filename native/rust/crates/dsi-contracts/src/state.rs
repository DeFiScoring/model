//! Private data lives outside every Git work tree. This is the only place that decides where.
use std::ffi::OsString;
use std::fs::{DirBuilder, canonicalize};
use std::os::unix::fs::DirBuilderExt as _;
use std::path::{Component, Path, PathBuf};

use crate::error::{DsiError, Kind, Result, fail};

/// The stores that code may open. The blind evaluation store is not one of them.
pub const STORES: [&str; 10] = ["research", "code-index", "attempts", "verified", "financial", "receipts", "tasks", "github", "authority", "runner"];

/// The variables that select the root, read once at the edge of a program.
#[derive(Clone, Debug, Default)]
pub struct Environment {
    /// `DSI_HOME`
    pub dsi_home: Option<OsString>,
    /// `XDG_STATE_HOME`
    pub xdg_state_home: Option<OsString>,
    /// `HOME`
    pub home: Option<OsString>,
}

impl Environment {
    /// The variables of this process.
    #[must_use]
    pub fn current() -> Self {
        let get = |k| std::env::var_os(k).filter(|v| !v.is_empty());
        Self { dsi_home: get("DSI_HOME"), xdg_state_home: get("XDG_STATE_HOME"), home: get("HOME") }
    }
}

fn unreadable(_: std::io::Error) -> DsiError {
    DsiError::new(Kind::Unavailable, "state_dir_unreadable")
}

/// Resolves links in the part that exists, so a link cannot hide a checkout. A `..` below that part is refused.
fn real(dir: &Path) -> Result<PathBuf> {
    let mut head = std::path::absolute(dir).map_err(unreadable)?;
    let mut tail = Vec::new();
    while !head.try_exists().map_err(unreadable)? {
        if head.is_symlink() || !matches!(head.components().next_back(), Some(Component::Normal(_))) {
            return fail(Kind::Refused, "state_dir_not_plain");
        }
        tail.push(head.file_name().map(OsString::from).unwrap_or_default());
        head.pop();
    }
    let mut out = canonicalize(head).map_err(unreadable)?;
    out.extend(tail.into_iter().rev());
    Ok(out)
}

/// The directory of all private data.
///
/// # Errors
/// `refused` when it is inside a checkout.
pub fn state_root(env: &Environment) -> Result<PathBuf> {
    let base = match (&env.dsi_home, &env.xdg_state_home, &env.home) {
        (Some(d), _, _) => PathBuf::from(d),
        (None, Some(d), _) => Path::new(d).join("dsi"),
        (None, None, Some(d)) => Path::new(d).join(".local/state/dsi"),
        _ => return fail(Kind::Unavailable, "state_dir_unknown"),
    };
    let root = real(&base)?;
    if root.ancestors().any(|d| d.join(".git").symlink_metadata().is_ok()) {
        return fail(Kind::Refused, "state_dir_inside_checkout");
    }
    Ok(root)
}

/// The directory of one store. It is created for its owner only.
///
/// # Errors
/// `refused` for an unknown store.
pub fn store_dir(name: &str, env: &Environment) -> Result<PathBuf> {
    if !STORES.contains(&name) {
        let why = if name == "blind" { "the blind store is under separate custody" } else { "" };
        return Err(DsiError::with(Kind::Refused, "unknown_store", why));
    }
    let dir = state_root(env)?.join(name);
    DirBuilder::new().recursive(true).mode(0o700).create(&dir).map_err(unreadable)?;
    Ok(dir)
}
