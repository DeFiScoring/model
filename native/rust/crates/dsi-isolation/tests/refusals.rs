//! What is refused before anything runs. These tests need neither root nor a VM.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::{Repo, disposable, setup, temporary};
use dsi_isolation::host::Facts;
use dsi_isolation::image::{PROBE, programs_with};
use dsi_isolation::limits::Limits;
use dsi_isolation::revision::{check, source};
use dsi_isolation::runner::{Disposable, Runner, host_refusals};
use dsi_isolation::tree::{ChangeLimits, Entry, Files, harvest, read_revision, tree_digest};
use serde_json::json;
use std::os::unix::fs::{PermissionsExt, symlink};

fn good() -> Facts {
    Facts { platform: "linux".into(), arch: "x86_64".into(), kernel: "k".into(), boot_id: Some("b".into()), uid: 0, cgroup: Some(2), vm: true, swap: false }
}

#[test]
fn an_unsafe_host_is_refused_and_never_relaxed() {
    assert!(host_refusals(&good(), &disposable()).is_empty());
    let dir = temporary();
    let state = dir.path().join("state");
    let g = good;
    let cases = [
        (Facts { platform: "macos".into(), ..g() }, "not_linux"),
        (Facts { arch: "aarch64".into(), ..g() }, "arch_unsupported"),
        (Facts { uid: 1000, ..g() }, "not_root"),
        (Facts { cgroup: None, ..g() }, "cgroup_unavailable"),
        (Facts { vm: false, ..g() }, "not_a_virtual_machine"),
        (Facts { cgroup: Some(1), swap: true, ..g() }, "swap_uncontrolled"),
    ];
    for (facts, code) in cases {
        assert_eq!(host_refusals(&facts, &disposable()), [code]);
        let e = Runner::prepare(dsi_isolation::runner::Setup { facts, ..setup(&state) }).err().unwrap();
        assert_eq!((e.code.as_str(), e.detail.as_str()), ("host_refused", code));
    }
    for (by, yes) in [("", true), ("x", false), ("a name\n", true)] {
        let d = Disposable { attested_by: by.into(), vm_is_disposable: yes };
        assert_eq!(host_refusals(&good(), &d), ["vm_disposability_unattested"], "{by:?}");
    }
    assert!(!state.exists(), "a refusal leaves nothing behind");
}

#[test]
fn limits_outside_their_range_are_refused() {
    let bad = [
        json!({ "memory_bytes": 1 }),
        json!({ "processes": 1e6 }),
        json!({ "cpu_ms": -1 }),
        json!({ "tmp_bytes": 65536.5 }),
        json!({ "wall_ms": "100" }),
        json!({ "cpu_millicores": null }),
    ];
    for b in bad {
        assert_eq!(Limits::from_value(&b).unwrap_err().code, "limit_out_of_range", "{b}");
    }
    assert_eq!(Limits::from_value(&json!({ "network": true })).unwrap_err().code, "limit_unknown");
    assert_eq!(Limits::from_value(&json!({ "processes": 20 })).unwrap(), Limits { processes: 20, ..Limits::default() });
    assert_eq!(Limits { wall_ms: i64::MAX, ..Limits::default() }.checked().unwrap_err().detail, "wall_ms");
}

#[test]
fn a_hostile_repository_runs_nothing_while_it_is_read() {
    let r = Repo::new(&[
        &[("a.txt", Some("original")), (".gitattributes", Some("a.txt filter=x export-subst\n")), (".env", Some("SYNTHETIC=1"))],
        &[("a.txt", Some("replacement"))],
    ]);
    let flag = r.path().join("ran");
    let touch = format!("touch {}", flag.display());
    for k in ["filter.x.smudge", "core.fsmonitor", "core.sshCommand"] {
        r.git(&["config", k, &touch]);
    }
    r.git(&["replace", &r.shas[0], &r.shas[1]]);
    let rev = read_revision(&r.path(), &r.shas[0]).unwrap();
    assert_eq!(rev.files["a.txt"].content, b"original", "replacement objects are ignored");
    assert_eq!(rev.masked, [".env"]);
    assert!(!flag.exists() && !rev.files.contains_key(".env"));
    for sha in ["main", "HEAD", &r.shas[0][..12], "", "-h"] {
        assert_eq!(read_revision(&r.path(), sha).unwrap_err().code, "revision_not_pinned", "{sha}");
    }
    let tree = r.git(&["rev-parse", "HEAD^{tree}"]);
    assert_eq!(read_revision(&r.path(), &tree).unwrap_err().code, "revision_not_commit");
    assert_eq!(read_revision(&r.path(), &"0".repeat(40)).unwrap_err().code, "git_read_failed");
    symlink("/etc/passwd", r.path().join("link")).unwrap();
    r.git(&["add", "link"]);
    r.git(&["commit", "-qm", "link"]);
    assert_eq!(read_revision(&r.path(), &r.git(&["rev-parse", "HEAD"])).unwrap_err().code, "tree_entry_unsupported");
}

#[test]
fn unsafe_output_is_refused() {
    let base: Files = [("a.txt".to_owned(), Entry::new(b"a".to_vec(), false)), ("gone.txt".to_owned(), Entry::new(b"x".to_vec(), false))].into();
    type Make = fn(&std::path::Path);
    let cases: [(&str, Make); 8] = [
        ("output_symlink", |d| symlink("/etc/passwd", d.join("l")).unwrap()),
        ("output_special_file", |d| std::fs::hard_link(d.join("a.txt"), d.join("h")).unwrap()),
        ("output_special_file", |d| {
            std::fs::write(d.join("s"), "x").unwrap();
            std::fs::set_permissions(d.join("s"), std::fs::Permissions::from_mode(0o4755)).unwrap();
        }),
        ("output_binary", |d| std::fs::write(d.join("b"), [0, 255]).unwrap()),
        ("output_binary", |d| std::fs::write(d.join("b"), "a\0b").unwrap()),
        ("output_too_large", |d| (0..60).for_each(|i| std::fs::write(d.join(format!("f{i}")), "x").unwrap())),
        ("output_too_large", |d| std::fs::write(d.join("big"), "x".repeat(600_000)).unwrap()),
        ("output_path_refused", |d| {
            std::fs::create_dir(d.join(".git")).unwrap();
            std::fs::write(d.join(".git/config"), "x").unwrap();
        }),
    ];
    for (code, make) in cases {
        let d = temporary();
        std::fs::write(d.path().join("a.txt"), "a").unwrap();
        make(d.path());
        assert_eq!(harvest(d.path(), &base, &[], ChangeLimits::default()).unwrap_err().code, code);
    }
    let d = temporary();
    std::fs::write(d.path().join("a.txt"), "a").unwrap();
    std::fs::write(d.path().join("n"), "new").unwrap();
    std::fs::set_permissions(d.path().join("n"), std::fs::Permissions::from_mode(0o755)).unwrap();
    let got: Vec<_> = harvest(d.path(), &base, &[], ChangeLimits::default()).unwrap().iter().map(dsi_isolation::tree::Change::to_value).collect();
    assert_eq!(got, [json!({ "path": "gone.txt", "mode": null, "content": null }), json!({ "path": "n", "mode": "100755", "content": "new" })]);
    assert_eq!(harvest(d.path(), &base, &["n", "gone.txt"], ChangeLimits::default()).unwrap(), []);
}

#[test]
fn the_digest_of_a_tree_covers_path_mode_and_content() {
    let one = |p: &str, c: &str, x: bool| tree_digest(&[(p.to_owned(), Entry::new(c.as_bytes().to_vec(), x))].into()).unwrap();
    // Made with treeDigest() of src/isolation/worktree.mjs at the reference revision.
    assert_eq!(one("a.txt", "a", false), "d5116d0232234793035a9582b9dfeda63500fcb96c5d8ed7f55aa9cfbd9c276a");
    let all = [one("a.txt", "a", false), one("b.txt", "a", false), one("a.txt", "b", false), one("a.txt", "a", true)];
    assert_eq!(std::collections::BTreeSet::from(all).len(), 4);
}

/// Evidence about another commit, a changed checkout or an older program would be about code that never ran.
#[test]
fn evidence_names_only_the_commit_that_this_program_was_built_from() {
    let own: Vec<_> = source().collect();
    // Nothing of this crate is left out.
    let mut there = vec!["native/rust/Cargo.lock".to_owned(), "native/rust/Cargo.toml".into(), "native/rust/crates/dsi-isolation/Cargo.toml".into()];
    for folder in ["data", "native", "src", "src/bin"] {
        for f in std::fs::read_dir(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(folder)).unwrap().map(|f| f.unwrap()) {
            if f.path().is_file() {
                there.push(format!("native/rust/crates/dsi-isolation/{folder}/{}", f.file_name().into_string().unwrap()));
            }
        }
    }
    let mut named: Vec<_> = own.iter().map(|x| x.0.clone()).collect();
    named.sort();
    there.sort();
    assert_eq!(named, there);

    let same: Vec<_> = own.iter().map(|(p, text)| (p.as_str(), Some(*text))).collect();
    let repo = Repo::new(&[&same, &[("native/rust/crates/dsi-isolation/src/runner.rs", Some("// other"))], &same, &[("native/rust/Cargo.lock", None)]]);
    let ask = |sha: &str| check(&repo.path(), sha).map_err(|e| (e.code, e.kind.exit()));
    let go = |i: usize| repo.git(&["checkout", "-q", &repo.shas[i]]);
    let refused = |code: &str, exit: u8| Err((code.to_owned(), exit));
    go(0);
    assert_eq!(ask(&repo.shas[0]), Ok(()));
    assert_eq!(ask(&repo.shas[2]), refused("revision_is_not_the_checkout", 4), "the same content, but another commit");
    for sha in ["HEAD", "main", &repo.shas[0][..12], ""] {
        assert_eq!(ask(sha), refused("revision_not_pinned", 3));
    }
    std::fs::write(repo.path().join("new"), "").unwrap();
    assert_eq!(ask(&repo.shas[0]), refused("revision_is_not_the_checkout", 4));
    std::fs::remove_file(repo.path().join("new")).unwrap();
    for i in [1, 3] {
        go(i);
        assert_eq!(ask(&repo.shas[i]), refused("program_is_not_the_revision", 4));
    }
    assert_eq!(check(temporary().path(), &repo.shas[0]).unwrap_err().code, "revision_not_checkable");
    // The command checks it before it prepares anything.
    let (state, at) = (temporary(), repo.path());
    let dir = state.path().join("runner");
    let argv = ["probe", "--runner", dir.to_str().unwrap(), "--disposable-vm", "x", "--revision", &repo.shas[3], "--checkout", at.to_str().unwrap()];
    assert_eq!(dsi_isolation::command::run(&argv.map(str::to_owned)).unwrap_err().code, "program_is_not_the_revision");
    assert!(!dir.exists());
    assert_eq!(dsi_isolation::command::run(&argv[..7].iter().map(|x| (*x).to_owned()).collect::<Vec<_>>()).unwrap_err().code, "command_usage");
}

#[test]
fn an_operator_adds_programs_but_replaces_none_and_takes_none_that_others_can_change() {
    let ask = |a: &[&str]| programs_with(a).map_err(|e| (e.code, e.kind.exit()));
    let refused = |code: &str, exit: u8| Err((code.to_owned(), exit));
    let plain = ask(&[]).unwrap();
    let more = ask(&["/usr/bin/sort", "/usr/bin/other-name=/usr/bin/sort"]).unwrap();
    assert_eq!((more.len(), &more["/usr/bin/sort"]), (plain.len() + 2, &more["/usr/bin/other-name"]));
    assert!(plain.iter().all(|(to, from)| more[to] == *from));
    let probe = format!("{PROBE}=/usr/bin/sort");
    for bad in [
        &["/bin/sh=/usr/bin/sort"][..],
        &["/usr/bin/cat=/usr/bin/sort"],
        &[&probe],
        &["/usr/bin/sort", "/usr/bin/sort"],
        &["/lib64/ld-linux-x86-64.so.2=/usr/bin/sort"],
        &["/work/sort=/usr/bin/sort"],
        &["/usr/bin/../../work/sort=/usr/bin/sort"],
        &["/usr/bin/..=/usr/bin/sort"],
        &["/usr/bin/=/usr/bin/sort"],
        &["/usr/bin/a b=/usr/bin/sort"],
        &["/usr/bin/x=sort"],
        &["sort"],
        &[""],
    ] {
        assert_eq!(ask(bad), refused("image_program_invalid", 2), "{bad:?}");
    }
    assert_eq!(ask(&["/usr/bin/x=/usr/bin/there-is-none"]).unwrap_err().0, "image_program_missing");
    let dir = temporary();
    let own = dir.path().join("own");
    std::fs::copy("/usr/bin/sort", &own).unwrap();
    std::fs::set_permissions(&own, std::fs::Permissions::from_mode(0o777)).unwrap();
    let link = dir.path().join("link");
    symlink(&own, &link).unwrap();
    for p in [&own, &link, &std::path::PathBuf::from("/usr/bin")] {
        assert_eq!(ask(&[&format!("/usr/bin/x={}", p.display())]).unwrap_err().0, "image_program_unsafe", "{p:?}");
    }
}

#[test]
fn the_service_starts_only_with_every_name_from_the_host() {
    use std::os::fd::AsFd;
    let dir = temporary();
    let ask = |argv: &[&str]| {
        let argv: Vec<String> = argv.iter().map(|x| (*x).to_owned()).collect();
        let to = std::fs::File::open("/dev/null").unwrap();
        dsi_isolation::command::serve(&argv, dir.path(), &mut &b""[..], &mut vec![], to.as_fd()).unwrap_err().code
    };
    let all = ["serve", "--state", "s", "--anchor", "a", "--policy", "p", "--tools", "t", "--repo", "r", "--runner", "n", "--disposable-vm", "x"];
    assert_eq!(ask(&all), "file_unreadable");
    let more = |x: &[&'static str]| [&all[..], x].concat();
    for bad in [
        all[..13].to_vec(),
        more(&["--state", "t"]),
        more(&["--plan", "x"]),
        more(&["--leave-out", "../x"]),
        more(&["--leave-out", ""]),
        more(&["--leave-out"]),
    ] {
        assert_eq!(ask(&bad), "command_usage", "{bad:?}");
    }
    assert!(!dir.path().join("n").exists());
}

#[test]
fn a_job_sees_no_evaluation_path_that_go_and_python_leave_out() {
    let own = include_str!("data/evaluation-paths.v1.json");
    let v: serde_json::Value = serde_json::from_str(own).unwrap();
    for (list, held) in [("held", true), ("open", false), ("assistant", false)] {
        let paths = v[list].as_array().unwrap();
        assert!(paths.len() > 8);
        for p in paths {
            assert_eq!(dsi_isolation::service::is_evaluation(p.as_str().unwrap()), held, "{p}");
        }
    }
    // One list and one set of rules for three languages, wherever the others are in the checkout.
    let native = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let rules = include_str!("../data/evaluation-rules.v1.json");
    for theirs in ["python/dsi_intelligence/core/evaluation-rules.v1.json", "go/internal/evalpath/rules.v1.json"] {
        if let Ok(theirs) = std::fs::read_to_string(native.join(theirs)) {
            assert_eq!(theirs, rules);
        }
    }
    for theirs in ["python/tests/fixtures", "go/internal/index/testdata"] {
        if let Ok(theirs) = std::fs::read_to_string(native.join(theirs).join("evaluation-paths.v1.json")) {
            assert_eq!(theirs, own);
        }
    }
}

#[test]
fn a_copy_of_evaluation_content_is_left_out_under_every_name() {
    use dsi_isolation::tree::{Entry, Files};
    let files: Files = [("a", "a"), ("eval/x", "canary"), ("docs/copy", "canary"), ("eval/none", ""), ("none", ""), ("own/y", "host"), ("y", "host")]
        .into_iter()
        .map(|(p, text)| (p.to_owned(), Entry::new(text.as_bytes().to_vec(), false)))
        .collect();
    let left_out = dsi_isolation::service::left_out(&files, &|p| dsi_isolation::service::is_evaluation(p) || p.starts_with("own/"));
    // The Go tree leaves out the same ones: `TestACopyOfAHiddenFileReachesNobody`.
    assert_eq!(left_out.into_iter().collect::<Vec<_>>(), ["docs/copy", "eval/none", "eval/x", "own/y"]);
}

#[test]
fn a_commit_shows_the_open_paths_of_the_shared_list() {
    let v: serde_json::Value = serde_json::from_str(include_str!("data/evaluation-paths.v1.json")).unwrap();
    let list = |k: &str| v[k].as_array().unwrap().iter().map(|p| p.as_str().unwrap().to_owned()).collect::<Vec<_>>();
    let mut held = list("held");
    held.retain(|p| !p.contains('\\'));
    held.extend(["src/evaluation/x.mjs", "Docs/evaluation/x.md", "answer-keyx.md", "y/BLIND/x"].map(String::from));
    let mut open = [list("open"), list("assistant"), vec!["y/blind".into()]].concat();
    let files: Vec<_> = held.iter().map(|p| (p.as_str(), Some("canary"))).chain(open.iter().map(|p| (p.as_str(), Some("fine")))).collect();
    let r = Repo::new(&[&files]);
    let mut rev = read_revision(&r.path(), &r.shas[0]).unwrap();
    let hidden = dsi_isolation::service::left_out(&rev.files, &dsi_isolation::service::is_evaluation);
    rev.files.retain(|p, _| !hidden.contains(p));
    open.sort();
    assert_eq!(rev.files.keys().cloned().collect::<Vec<_>>(), open);
    // Go has the same digest: `TestACommitShowsTheOpenPathsOfTheSharedList`. With another one the runner refuses every job.
    assert_eq!(tree_digest(&rev.files).unwrap(), "b39b5ef5b5b7c1ddd4de97b3239b3cd247a33b71156d65f50a93b8519d6a89d9");
    // A path that the runner cannot use refuses the whole commit, whether it would be left out or not.
    for p in ["eval\\a.md", "x\\a.md", "eval/\u{fc}.md"] {
        let r = Repo::new(&[&[(p, Some("canary"))]]);
        assert_eq!(read_revision(&r.path(), &r.shas[0]).unwrap_err().code, "tree_path_unsupported", "{p}");
    }
}
