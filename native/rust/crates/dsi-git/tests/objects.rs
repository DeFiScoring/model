//! Reads synthetic repositories.
#![allow(clippy::unwrap_used, clippy::panic)]
use std::path::Path;

use dsi_contracts::Kind;
use dsi_git::{Change as Changed, Git};
use dsi_testkit::Change::{Delete, Link, Put};
use dsi_testkit::Repo;

#[test]
fn reads_trees_and_blobs_of_a_pinned_commit_whatever_the_work_tree_holds() {
    let r = Repo::new();
    let a = r.change(&[("z.txt", Put(b"one\n")), ("dir/\u{e9} file.txt", Put(b"two")), ("empty", Put(b"")), ("link", Link("/etc/passwd"))]);
    let b = r.change(&[("z.txt", Put(b"changed\n")), ("empty", Delete)]);
    r.put("z.txt", b"uncommitted");
    let g = Git::new(r.path());
    let tree = g.list_tree(&a).unwrap();
    let seen: Vec<_> = tree.iter().map(|e| (e.path.as_str(), e.mode.as_str(), e.bytes, e.is_file(), e.valid_path)).collect();
    assert_eq!(
        seen,
        [
            ("dir/\u{e9} file.txt", "100644", Some(3), true, true),
            ("empty", "100644", Some(0), true, true),
            ("link", "120000", Some(11), false, true),
            ("z.txt", "100644", Some(4), true, true)
        ]
    );
    let blobs = g.read_blobs(tree.iter().map(|e| e.oid.as_str())).unwrap();
    assert_eq!(tree.iter().map(|e| blobs[&e.oid].as_slice()).collect::<Vec<_>>(), [b"two".as_slice(), b"", b"/etc/passwd", b"one\n"]);
    let changed = |status, path: &str| Changed { status, path: path.into() };
    assert_eq!(g.changed_paths(&a, &b).unwrap(), [changed('D', "empty"), changed('M', "z.txt")]);
    assert!(g.is_ancestor(&a, &b).unwrap() && !g.is_ancestor(&b, &a).unwrap());
    assert_eq!(g.merge_base(&a, &b).unwrap(), Some(a));
    r.git(&["checkout", "-q", "--orphan", "alone"]);
    let c = r.commit(&[("c", "c")]);
    assert_eq!(g.merge_base(&b, &c).unwrap(), None);
    assert_eq!(g.staged().unwrap().iter().filter(|f| f.path == "c" && f.mode == "100644").count(), 1);
}

#[test]
fn a_path_that_is_not_utf8_is_reported() {
    use std::os::unix::ffi::OsStrExt as _;
    let r = Repo::new();
    std::fs::write(r.path().join(std::ffi::OsStr::from_bytes(b"bad\xff")), "x").unwrap();
    let a = r.commit(&[]);
    let b = r.change(&[("ok", Put(b""))]);
    let g = Git::new(r.path());
    let tree = g.list_tree(&a).unwrap();
    assert_eq!((tree[0].path.as_str(), tree[0].valid_path), ("bad\u{ff}", false));
    assert_eq!(g.changed_paths(&a, &b).unwrap().len(), 1);
    assert_eq!(g.staged().unwrap_err().code, "path_not_utf8");
}

#[test]
fn many_large_blobs_do_not_block() {
    let r = Repo::new();
    let big = "x".repeat(200_000);
    let names: Vec<_> = (0..200).map(|i| (format!("f{i}"), format!("{i}{big}"))).collect();
    let a = r.commit(&names.iter().map(|(n, c)| (n.as_str(), c.as_str())).collect::<Vec<_>>());
    let g = Git::new(r.path());
    let tree = g.list_tree(&a).unwrap();
    assert_eq!(g.read_blobs(tree.iter().map(|e| e.oid.as_str())).unwrap().len(), 200);
}

#[test]
fn refuses_option_like_unknown_and_missing_objects() {
    let r = Repo::new();
    let a = r.commit(&[("a", "1")]);
    let g = Git::new(r.path());
    let zero = "0".repeat(40);
    let of = |e: dsi_contracts::DsiError| (e.kind, e.code);
    for bad in ["--all", "", "a\0b"] {
        assert_eq!(of(g.resolve_commit(bad).unwrap_err()), (Kind::Usage, "bad_revision".into()));
    }
    assert_eq!(of(g.resolve_commit(&zero).unwrap_err()), (Kind::Drift, "unknown_revision".into()));
    assert_eq!(of(g.read_blobs([zero.as_str()]).unwrap_err()), (Kind::Drift, "object_missing".into()));
    let tree = r.git(&["rev-parse", "HEAD^{tree}"]);
    assert_eq!(of(g.read_blobs([tree.as_str()]).unwrap_err()), (Kind::Drift, "object_missing".into()));
    assert_eq!(of(g.read_blobs(["x\n"]).unwrap_err()), (Kind::Usage, "bad_object_id".into()));
    assert_eq!(of(g.is_ancestor("--help", &a).unwrap_err()), (Kind::Usage, "bad_object_id".into()));
    assert_eq!(of(g.list_tree("HEAD").unwrap_err()), (Kind::Usage, "bad_object_id".into()));
    assert_eq!(g.list_tree(&zero).unwrap_err().to_string(), "git_failed: ls-tree exited 128");
    assert_eq!(Git::new(Path::new("/not/there")).resolve_commit("HEAD").unwrap_err().code, "unknown_revision");
    assert!(g.read_blobs([]).unwrap().is_empty());
}

#[test]
fn never_runs_a_program_of_the_repository() {
    let r = Repo::new();
    let a = r.commit(&[(".gitattributes", "* diff=evil filter=evil\n"), ("a.txt", "1")]);
    let b = r.commit(&[("a.txt", "2")]);
    let canary = r.path().join("canary");
    let command = format!("touch {}; true", canary.display());
    for k in ["diff.evil.textconv", "diff.evil.command", "diff.external", "filter.evil.smudge", "core.fsmonitor", "core.pager"] {
        r.git(&["config", k, &command]);
    }
    let g = Git::new(r.path());
    g.changed_paths(&a, &b).unwrap();
    let tree = g.list_tree(&b).unwrap();
    g.read_blobs(tree.iter().map(|e| e.oid.as_str())).unwrap();
    g.staged().unwrap();
    assert!(!canary.exists());
}

#[test]
fn a_replaced_object_is_not_followed() {
    let r = Repo::new();
    let a = r.commit(&[("a", "one")]);
    let b = r.commit(&[("a", "two")]);
    r.git(&["replace", &a, &b]);
    let g = Git::new(r.path());
    let tree = g.list_tree(&a).unwrap();
    assert_eq!(g.read_blobs([tree[0].oid.as_str()]).unwrap()[&tree[0].oid], b"one");
}
