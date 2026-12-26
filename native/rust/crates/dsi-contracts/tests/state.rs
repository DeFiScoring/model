//! Where private data may live.
#![allow(clippy::unwrap_used, clippy::panic)]
use std::fs::{create_dir, metadata};
use std::os::unix::fs::{PermissionsExt as _, symlink};

use dsi_contracts::Kind;
use dsi_contracts::state::{Environment, STORES, state_root, store_dir};

fn home(path: &std::path::Path) -> Environment {
    Environment { dsi_home: Some(path.into()), ..Environment::default() }
}

#[test]
fn a_store_is_private_and_outside_every_checkout() {
    let dir = tempfile::tempdir().unwrap();
    let base = dir.path().canonicalize().unwrap();
    let env = home(&base.join("new/deep"));
    let made = store_dir("research", &env).unwrap();
    assert_eq!(made, base.join("new/deep/research"));
    assert_eq!(metadata(&made).unwrap().permissions().mode() & 0o777, 0o700);
    assert_eq!(STORES.iter().filter(|s| store_dir(s, &env).is_ok()).count(), STORES.len());
    for name in ["blind", "../x", ""] {
        let e = store_dir(name, &env).unwrap_err();
        assert_eq!((e.kind, e.code.as_str()), (Kind::Refused, "unknown_store"));
    }
}

#[test]
fn a_checkout_is_refused_also_through_a_link() {
    let dir = tempfile::tempdir().unwrap();
    let base = dir.path().canonicalize().unwrap();
    create_dir(base.join("repo")).unwrap();
    // A worktree has a file here, not a directory.
    std::fs::write(base.join("repo/.git"), "gitdir: x").unwrap();
    symlink(base.join("repo"), base.join("link")).unwrap();
    for p in ["repo", "repo/a/b", "link/a", "link"] {
        assert_eq!(state_root(&home(&base.join(p))).unwrap_err().code, "state_dir_inside_checkout", "{p}");
    }
    symlink(base.join("repo/not-there"), base.join("dangling")).unwrap();
    for p in ["dangling", "dangling/a", "missing/../repo"] {
        assert_eq!(state_root(&home(&base.join(p))).unwrap_err().code, "state_dir_not_plain", "{p}");
    }
}

#[test]
fn the_default_places() {
    let dir = tempfile::tempdir().unwrap();
    let base = dir.path().canonicalize().unwrap();
    let mut env = Environment { home: Some(base.clone().into()), ..Environment::default() };
    assert_eq!(state_root(&env).unwrap(), base.join(".local/state/dsi"));
    env.xdg_state_home = Some(base.join("xdg").into());
    assert_eq!(state_root(&env).unwrap(), base.join("xdg/dsi"));
    assert_eq!(state_root(&Environment::default()).unwrap_err().code, "state_dir_unknown");
}
