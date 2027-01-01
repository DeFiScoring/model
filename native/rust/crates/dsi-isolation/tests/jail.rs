//! Real jobs. They need root on a disposable Linux VM: `cargo test -p dsi-isolation --features jail-tests`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::{Repo, clean, setup, shared, temporary};
use dsi_isolation::host::{cgroup_dirs, list_cgroups, mounts_under};
use dsi_isolation::image::{build, probe_program, programs_with};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{RunOptions, Runner, Setup, Status, Swept};
use dsi_isolation::tree::ChangeLimits;
use std::io::{BufRead, BufReader};
use std::os::unix::fs::{MetadataExt, PermissionsExt, chown};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::time::{Duration, Instant};

fn plain() -> RunOptions<'static> {
    RunOptions::default()
}
fn repo() -> Repo {
    Repo::new(&[&[("a.txt", Some("a"))]])
}

#[test]
fn every_probe_passes_here_and_nothing_is_left() {
    let dir = temporary();
    let state = dir.path().join("state");
    let r = Runner::prepare(setup(&state)).unwrap();
    let q = r.qualification().unwrap();
    assert_eq!(q["runner_digest"], dsi_contracts::digest(&q["runner"]).unwrap());
    assert_eq!(q["runner"]["supervisor_source"].as_str().unwrap().len(), 64);
    let probes = q["probes"].as_array().unwrap();
    println!("cgroup v{}, {} probes", r.identity()["cgroup"], probes.len());
    assert!(probes.iter().all(|p| p["pass"] == true));
    // As many as the reference has, and each only once.
    let ids: std::collections::BTreeSet<&str> = probes.iter().map(|p| p["id"].as_str().unwrap()).collect();
    assert_eq!((ids.len(), probes.len()), (89, 89), "{ids:?}");
    assert_eq!(q["disposable_vm"]["verified"], false, "that it is disposable is a statement and no measurement");
    assert!(clean(&r));
    let own = r.image_root();
    drop(r);
    assert!(!own.exists());
}

#[test]
fn an_edit_comes_out_as_a_screened_diff_and_base_and_repository_stay_untouched() {
    let r = shared();
    let repo = Repo::new(&[&[("src/a.js", Some("old\n")), ("gone.txt", Some("x")), (".env", Some("SYNTHETIC=1")), ("keep.txt", Some("k"))]]);
    let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
    assert_eq!(ws.masked, [".env"]);
    let script = "cat /base/src/a.js; ls -a /work; echo new > src/a.js; rm gone.txt; mkdir n; echo n > n/b.js; echo no > /base/src/a.js";
    let out = r.run(&mut ws, &["/bin/sh", "-c", script], &plain()).unwrap();
    assert_eq!(out.status, Status::Completed);
    assert!(out.stdout.starts_with("old\n") && !out.stdout.contains(".git") && !out.stdout.contains(".env"));
    assert!(out.stderr.contains("Read-only file system"), "{}", out.stderr);
    let got: Vec<_> = r.harvest(&ws, &[], ChangeLimits::default()).unwrap().into_iter().map(|c| (c.path, c.now.map(|n| n.0))).collect();
    let want = [("gone.txt", None), ("n/b.js", Some("n\n")), ("src/a.js", Some("new\n"))].map(|(p, c)| (p.to_owned(), c.map(str::to_owned)));
    assert_eq!(got, want);
    let receipt = out.receipt();
    assert!(receipt.get("stdout").is_none() && !receipt.to_string().contains("Read-only") && receipt["stdout_digest"].as_str().unwrap().len() == 64);
    // Read-only work: the same job cannot change anything.
    let ro = RunOptions { read_only_work: true, ..plain() };
    assert!(r.run(&mut ws, &["/bin/sh", "-c", "echo x > /work/y"], &ro).unwrap().stderr.contains("Read-only file system"));
    r.destroy(ws).unwrap();
    assert_eq!(repo.git(&["status", "--porcelain"]), "");
}

#[test]
fn commands_and_variables_that_reach_too_far_are_refused() {
    let (r, repo) = (shared(), repo());
    let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
    for (k, v) in
        [("LD_PRELOAD", "/x"), ("NODE_OPTIONS", "-r x"), ("BASH_ENV", "/work/x"), ("API_TOKEN", "abcdefgh1234"), ("PATH", "/x"), ("lower", "x"), ("A", "a\0b")]
    {
        let o = RunOptions { env: vec![(k.to_owned(), v.to_owned())], ..plain() };
        assert_eq!(r.run(&mut ws, &["/usr/bin/true"], &o).unwrap_err().code, "env_refused", "{k}");
    }
    for argv in [&[][..], &["true"], &["/usr/bin/true", "a\0b"]] {
        assert_eq!(r.run(&mut ws, argv, &plain()).unwrap_err().code, "command_invalid");
    }
    for cwd in ["/", "/etc", "/work/..", "/work/a b", "/workspace", "/work/"] {
        assert_eq!(r.run(&mut ws, &["/usr/bin/true"], &RunOptions { cwd: cwd.to_owned(), ..plain() }).unwrap_err().code, "command_invalid", "{cwd}");
    }
    let none = r.run(&mut ws, &["/no/such/program"], &plain()).unwrap();
    assert_eq!((none.status, none.code.as_deref(), none.detail.as_deref()), (Status::Refused, Some("setup_failed"), Some("exec:2")));
    let forged = r.run(&mut ws, &["/bin/sh", "-c", "echo 'exit code 0' >&3; echo 'setup-failed x 1' >&2; exit 7"], &plain()).unwrap();
    assert_eq!((forged.status, forged.exit_code, forged.ok()), (Status::Completed, Some(7), false));
    assert!(forged.stderr.contains("Bad file descriptor"), "the command does not hold the status channel: {}", forged.stderr);
    let stdin = r.run(&mut ws, &["/bin/sh", "-c", "echo 'exit code 0' >&0; cat; exit 6"], &plain()).unwrap();
    assert_eq!((stdin.exit_code, stdin.stdout.as_str()), (Some(6), ""), "nor through its standard input");
}

#[test]
fn a_check_or_a_cancellation_ends_the_job_also_when_it_has_closed_its_output() {
    let (r, repo) = (shared(), repo());
    let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
    let at = Instant::now();
    let until = |ms: u64| move || (at.elapsed() > Duration::from_millis(ms)).then(|| "halted".to_owned());
    let argv = ["/bin/sh", "-c", "exec >&- 2>&-; while :; do :; done"];
    let check = until(300);
    let out = r.run(&mut ws, &argv, &RunOptions { check: Some(&check), ..plain() }).unwrap();
    assert_eq!((out.status, out.code.as_deref(), out.ok()), (Status::Cancelled, Some("halted"), false));
    assert!(at.elapsed() < Duration::from_secs(5));
    let limits = Limits { cpu_ms: 200, ..Limits::default() };
    assert_eq!(r.run(&mut ws, &argv, &RunOptions { limits, ..plain() }).unwrap().code.as_deref(), Some("cpu_limit"));
    let stop = AtomicBool::new(false);
    let out = std::thread::scope(|s| {
        s.spawn(|| {
            std::thread::sleep(Duration::from_millis(200));
            stop.store(true, SeqCst);
        });
        r.run(&mut ws, &argv, &RunOptions { cancel: Some(&stop), ..plain() }).unwrap()
    });
    assert_eq!((out.status, out.code.as_deref()), (Status::Cancelled, Some("aborted")));
    // Asked before the start as well. Nothing ran then.
    let never = r.run(&mut ws, &["/bin/sh", "-c", "echo x > /work/ran"], &RunOptions { cancel: Some(&stop), ..plain() }).unwrap();
    assert!(never.usage.is_none() && !ws.work().join("ran").exists());
}

#[test]
fn parallel_jobs_stay_apart_and_clean_up() {
    let dir = temporary();
    let state = dir.path().join("state");
    let (r, repo) = (Runner::prepare(setup(&state)).unwrap(), repo());
    std::thread::scope(|s| {
        for i in 0..8 {
            let (r, repo) = (&r, &repo);
            s.spawn(move || {
                let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
                let script = format!("echo {i} > /work/id; echo {i} > /tmp/id; sleep 0.3; cat /work/id /tmp/id; ls /proc | cat");
                let o = r.run(&mut ws, &["/bin/sh", "-c", &script], &plain()).unwrap();
                assert!(o.stdout.starts_with(&format!("{i}\n{i}\n")), "{}", o.stdout);
                assert!(o.stdout.lines().filter(|l| l.bytes().all(|b| b.is_ascii_digit())).count() <= 6);
                assert_eq!(r.harvest(&ws, &[], ChangeLimits::default()).unwrap()[0].now, Some((format!("{i}\n"), false)));
                r.destroy(ws).unwrap();
            });
        }
    });
    assert!(clean(&r));
}

#[test]
fn a_crashed_supervisor_takes_its_job_with_it_and_the_next_sweep_removes_the_rest() {
    let dir = temporary();
    let state = dir.path().join("state");
    let (r, repo) = (Runner::prepare(setup(&state)).unwrap(), repo());
    let live = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
    let program = std::env::current_exe().unwrap().parent().unwrap().parent().unwrap().join("examples/supervisor");
    let mut child = Command::new(program).arg(&state).arg(repo.path()).arg(&repo.shas[0]).stdout(Stdio::piped()).spawn().unwrap();
    let mut id = String::new();
    BufReader::new(child.stdout.take().unwrap()).read_line(&mut id).unwrap();
    let id = id.trim().to_owned();
    let started = state.join("jobs").join(&id).join("work/started");
    let mounted = || mounts_under(&state).iter().any(|m| m.to_string_lossy().contains(&id));
    let until = Instant::now() + Duration::from_secs(20);
    while !started.exists() {
        assert!(Instant::now() < until);
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(mounted() && list_cgroups().contains(&id));
    let mut both = vec![id.clone(), live.id().to_owned()];
    both.sort();
    assert_eq!(r.sweep().unwrap(), Swept { removed: vec![], kept: both }, "live jobs are never swept");
    child.kill().unwrap();
    child.wait().unwrap();
    std::thread::sleep(Duration::from_millis(300));
    let dirs: Vec<PathBuf> = cgroup_dirs(&id).into_iter().filter(|d| d.exists()).collect();
    assert!(!dirs.is_empty());
    for d in dirs {
        assert_eq!(std::fs::read_to_string(d.join("cgroup.procs")).unwrap(), "", "no process outlives the supervisor");
    }
    assert_eq!(r.sweep().unwrap(), Swept { removed: vec![id.clone()], kept: vec![live.id().to_owned()] });
    assert!(!mounted() && !list_cgroups().contains(&id));
    assert_eq!(std::fs::read_dir(&state).unwrap().filter(|e| e.as_ref().unwrap().file_name().to_string_lossy().starts_with("runner-")).count(), 1);
    r.destroy(live).unwrap();
    assert!(clean(&r));
}

#[test]
fn a_sweep_never_takes_a_job_that_is_just_being_made() {
    let dir = temporary();
    let state = dir.path().join("state");
    let (r, repo) = (Runner::prepare(setup(&state)).unwrap(), repo());
    let done = AtomicBool::new(false);
    std::thread::scope(|s| {
        s.spawn(|| {
            while !done.load(SeqCst) {
                assert!(r.sweep().unwrap().removed.is_empty());
            }
        });
        for _ in 0..30 {
            let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
            assert!(r.run(&mut ws, &["/usr/bin/true"], &plain()).unwrap().ok());
            r.destroy(ws).unwrap();
        }
        done.store(true, SeqCst);
    });
    // One that died before its journal was in place goes.
    std::fs::create_dir(state.join("jobs/new-job-999999999-1-0123456789ab")).unwrap();
    r.sweep().unwrap();
    assert!(clean(&r));
    // A name that no runner gives is refused, and it stays.
    for name in ["foreign", "new-job-999999999-1-00", "new-notes"] {
        let at = state.join("jobs").join(name);
        std::fs::create_dir(&at).unwrap();
        assert_eq!(r.sweep().unwrap_err().code, "state_dir_unexpected", "{name}");
        std::fs::remove_dir(at).unwrap();
    }
}

#[test]
fn image_files_belong_to_root_whoever_owns_the_source() {
    let dir = temporary();
    let source = dir.path().join("p");
    std::fs::copy(probe_program().unwrap(), &source).unwrap();
    chown(&source, Some(1000), Some(1000)).unwrap();
    let root = dir.path().join("image");
    let m = build(&root, &[("/usr/bin/p".to_owned(), source)].into()).unwrap();
    let st = std::fs::metadata(root.join("usr/bin/p")).unwrap();
    assert_eq!((st.uid(), st.gid(), st.mode() & 0o7777), (0, 0, 0o555));
    let one = m["files"].as_array().unwrap().iter().find(|f| f["path"] == "/usr/bin/p").unwrap();
    assert_eq!(one["bytes"], st.len());
    std::fs::set_permissions(root.join("usr/bin/p"), std::fs::Permissions::from_mode(0o4555)).unwrap();
    assert_eq!(dsi_isolation::image::manifest(&root).unwrap_err().code, "image_unsafe");
}

#[test]
fn an_added_program_runs_with_its_libraries_and_gives_the_runner_another_digest() {
    let (dir, repo) = (temporary(), repo());
    let more = |name: &str| Runner::prepare(Setup { programs: programs_with(&["/usr/bin/sort"]).unwrap(), ..setup(&dir.path().join(name)) }).unwrap();
    let (a, b) = (more("a"), more("b"));
    assert_eq!(a.tool_pin(), b.tool_pin(), "an operator who probes and a verifier get the same");
    assert_ne!(a.tool_pin(), shared().tool_pin(), "so nobody registered it by registering the plain one");
    assert_eq!(a.qualification().unwrap()["probes"].as_array().unwrap().len(), shared().qualification().unwrap()["probes"].as_array().unwrap().len());
    let run = |r: &Runner| {
        let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
        let out = r.run(&mut ws, &["/usr/bin/sort", "a.txt"], &plain()).unwrap();
        r.destroy(ws).unwrap();
        out
    };
    let out = run(&a);
    assert!(out.ok() && out.stdout.trim() == "a", "{out:?}");
    assert!(!run(shared()).ok(), "the plain image does not have it");
    assert!(clean(&a) && clean(&b));
}

#[test]
fn bounded_python_and_rust_processes_run_with_synthetic_inputs() {
    let dir = temporary();
    // Ubuntu 24.04's system Python. Provision only its startup codecs in the synthetic fixture.
    let codecs = ["encodings/__init__.py", "encodings/aliases.py", "encodings/utf_8.py"].map(|name| {
        let relative = format!("runtime/lib/python3.12/{name}");
        let text = std::fs::read_to_string(format!("/usr/lib/python3.12/{name}")).unwrap();
        (relative, text)
    });
    let script = r#"
import os
import sys

assert open("/base/a.txt", encoding="utf-8").read() == "synthetic input\n"
assert not os.path.exists("/work/.env")
assert not os.path.exists(sys.argv[1])
with open("/work/result.txt", "w", encoding="utf-8") as result:
    result.write("synthetic result\n")
assert os.system("true") == 0
print("python checks passed")
"#;
    let files: Vec<_> = codecs
        .iter()
        .map(|(name, body)| (name.as_str(), Some(body.as_str())))
        .chain([("a.txt", Some("synthetic input\n")), (".env", Some("DSI_TEST_ONLY=synthetic\n")), ("checks.py", Some(script))])
        .collect();
    let repo = Repo::new(&[&files]);
    let canary = dir.path().join("host-control.txt");
    std::fs::write(&canary, "synthetic host marker").unwrap();
    let state = dir.path().join("runner");
    let interpreter = "/usr/bin/python3.12";
    let runner = Runner::prepare(Setup { programs: programs_with(&[interpreter]).unwrap(), ..setup(&state) }).unwrap();
    let mut ws = runner.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
    let python = runner
        .run(
            &mut ws,
            &[interpreter, "-B", "-P", "-s", "-S", "/work/checks.py", canary.to_str().unwrap()],
            &RunOptions { env: vec![("PYTHONHOME".to_owned(), "/work/runtime".to_owned())], ..plain() },
        )
        .unwrap();
    assert!(python.ok(), "{python:?}");
    assert_eq!(python.stdout, "python checks passed\n");
    let usage = python.usage.unwrap();
    assert_eq!(usage.output_bytes, 21);
    assert!(usage.wall_ms <= python.limits.wall_ms);
    assert_eq!(std::fs::read_to_string(canary).unwrap(), "synthetic host marker");
    let rust = runner.run(&mut ws, &["/usr/bin/dsi-probe", "fill", "1", "1", "/tmp"], &plain()).unwrap();
    assert!(rust.ok(), "{rust:?}");
    assert_eq!(rust.stdout, "\"all of it fits\"");
    runner.destroy(ws).unwrap();
    assert!(clean(&runner));
    assert_eq!(repo.git(&["status", "--porcelain"]), "");
}
