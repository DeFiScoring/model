//! Drills with real jobs and small disks. They need root on a disposable VM.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
#[path = "../../dsi-review/tests/common/mod.rs"]
mod review;
use dsi_authority::store::{Authority, Dirs, NORMAL, system_clock as authority_clock};
use dsi_isolation::host::{list_cgroups, mount_tmpfs, unmount_under};
use dsi_isolation::leased::Desk;
use dsi_isolation::runner::{Leftovers, RunOptions, Runner, Status, leftovers, sweep, system_clock};
use dsi_recovery::backup::{Backup, Kind, Restore, Store, create, restore};
use dsi_recovery::emergency::{Stop, Stopped, stop};
use dsi_recovery::evidence::{put, read};
use dsi_recovery::first_run::{compare, first_run, record};
use dsi_recovery::undisturbed;
use review::jail::{clean, setup, temporary};
use review::people::sha;
use review::{World, code};
use serde_json::json;
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering::SeqCst};
use std::time::{Duration, Instant};

const WAIT: Duration = Duration::from_secs(20);
fn until(what: &str, f: impl Fn() -> bool) {
    let begin = Instant::now();
    while !f() {
        assert!(begin.elapsed() < WAIT, "{what}");
        std::thread::sleep(Duration::from_millis(5));
    }
}
fn halt(dirs: &Dirs, runner: &Path) -> Stopped {
    stop(Stop { dirs, clock: authority_clock(), by: "owner-1", reason: "drill", switches: &[], runner: Some(runner) })
}
fn processes(runner: &Path) -> usize {
    leftovers(runner).unwrap().cgroups.iter().map(|id| dsi_isolation::host::members(id).map_or(0, |m| m.len())).sum()
}

#[test]
fn the_first_run_gives_the_published_patch_receipt() {
    let dir = temporary();
    let r = first_run(dir.path(), Some("synthetic-test-operator")).unwrap();
    assert_eq!(compare(&r).unwrap(), json!({ "answer": true, "denial": true, "patch": true }), "{r}");
}

/// Three jobs with five processes each run while other threads write without a pause. Then everything is stopped.
#[test]
fn a_stop_under_load_ends_every_job_and_nothing_is_handed_over() {
    let dir = temporary();
    let state = dir.path().join("runner");
    let (r, w) = (Runner::prepare(setup(&state)).unwrap(), World::at(system_clock()()));
    let dirs = w.w.dirs.clone();
    let (over, refused) = (AtomicBool::new(false), AtomicUsize::new(0));
    std::thread::scope(|s| {
        for _ in 0..3 {
            s.spawn(|| {
                let a = Authority::open(&dirs, authority_clock()).unwrap();
                while !over.load(SeqCst) {
                    let wrote = a.tx(NORMAL, |_, _| a.audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" })));
                    if wrote.is_err_and(|e| e.code() == "halted") {
                        refused.fetch_add(1, SeqCst);
                    }
                }
            });
        }
        let jobs: Vec<_> = (0..3)
            .map(|i| {
                let (dirs, r, repo, base) = (&dirs, &r, w.repo.path(), &w.repo.shas[0]);
                // Everybody opens the authority on their own, as separate services do.
                let (who, pin) = (w.who("agent-a"), r.tool_pin());
                let known = json!({ "agent-a": { "kind": "model", "roles": ["python-ml-engineer"] } });
                s.spawn(move || {
                    let a = Authority::open(dirs, authority_clock()).unwrap();
                    let tools = BTreeMap::from([("sandbox-runner".to_owned(), dsi_authority::broker::Pin { version: pin.0, digest: pin.1 })]);
                    let principals = dsi_policy::principals::Principals::from_value(&known).unwrap();
                    let b = dsi_authority::broker::Broker::new(
                        &a,
                        principals,
                        tools,
                        dsi_policy::policy::Policy::shipped(),
                        dsi_authority::broker::Approvals::SignedDecision,
                    );
                    let clock = system_clock();
                    let desk = Desk { broker: &b, runner: r, now: &clock };
                    let mut t = desk.open(who, &repo, base, &format!("wt-{i}"), 60_000).unwrap();
                    let ran = t.execute(&["/bin/sh", "-c", "for i in 1 2 3 4; do sleep 60 & done; wait"], RunOptions::default());
                    (ran.map(|o| o.status), t.finish().map(|_| ()))
                })
            })
            .collect();
        // A shell in the jail counts, and so may a first process of the jail.
        until("all jobs run", || processes(&state) >= 15);
        let stopped = halt(&dirs, &state);
        assert!(stopped.ok() && stopped.jobs_killed == 3, "{stopped:?}");
        for j in jobs {
            let (ran, finished) = j.join().unwrap();
            assert_ne!(ran.unwrap(), Status::Completed);
            assert_eq!(code(finished), "broker_denied: halted");
        }
        println!("stop under load: {} ms, first jobs dead after {} ms", stopped.ms, stopped.first_kill_ms);
        until("the writers are refused", || refused.load(SeqCst) > 3);
        over.store(true, SeqCst);
    });
    assert!(clean(&r));
    let o = w.w.a().overview().unwrap();
    assert_eq!(
        (&o["halted"], &o["stopping"], &o["sessions"], &o["leases"], &o["unsettled"]["grants"]),
        (&json!(true), &json!(false), &json!(0), &json!(0), &json!(0))
    );
    assert_eq!(o["audit"]["ok"], true);
    assert_eq!(w.try_open("agent-a").unwrap_err(), "halted");
}

/// The stop ends running jobs also when the authority cannot record it.
#[test]
fn a_stop_without_an_authority_still_ends_the_jobs_of_this_runner_only() {
    let dir = temporary();
    let (one, two) = (dir.path().join("one"), dir.path().join("two"));
    let w = World::at(system_clock()());
    let [r1, r2] = [&one, &two].map(|d| Runner::prepare(setup(d)).unwrap());
    std::thread::scope(|s| {
        let (repo, base) = (w.repo.path(), w.repo.shas[0].clone());
        let [a, b] = [&r1, &r2].map(|r| {
            let (repo, base) = (repo.clone(), base.clone());
            s.spawn(move || {
                let mut ws = r.create_workspace(&repo, &base, &[]).unwrap();
                r.run(&mut ws, &["/bin/sh", "-c", "sleep 60"], &RunOptions::default()).unwrap().status
            })
        });
        until("both run", || processes(&one) > 0 && processes(&two) > 0);
        let nowhere = Dirs::new(dir.path().join("no-state"), dir.path().join("no-anchor"));
        let x = halt(&nowhere, &one);
        assert_eq!((x.halted, x.announced, x.ok(), x.jobs_killed, x.authority.as_deref()), (false, false, false, 1, Some("authority_missing")));
        assert_ne!(a.join().unwrap(), Status::Completed);
        assert!(!b.is_finished() && processes(&two) > 0, "the other runner goes on");
        assert_eq!(halt(&nowhere, &two).jobs_killed, 1);
        b.join().unwrap();
    });
    assert!(clean(&r1) && clean(&r2));
}

/// Time passes when the drill says so, however busy the host is.
#[test]
fn a_job_ends_with_the_lease_of_its_writer_and_its_output_is_refused() {
    let dir = temporary();
    let state = dir.path().join("runner");
    let r = Runner::prepare(setup(&state)).unwrap();
    let w = World::new();
    let b = w.broker(r.tool_pin());
    let now = || w.now();
    let desk = Desk { broker: &b, runner: &r, now: &now };
    let mut t = desk.open(w.who("agent-a"), &w.repo.path(), &w.repo.shas[0], "wt-1", 20_000).unwrap();
    let hands = w.w.clock.clone();
    let turn = std::thread::spawn({
        let state = state.clone();
        move || {
            until("the job runs", || processes(&state) > 0);
            hands.add(20_001);
        }
    });
    let begin = Instant::now();
    assert_eq!(t.execute(&["/bin/sh", "-c", "sleep 25"], RunOptions::default()).unwrap().status, Status::Cancelled);
    assert!(begin.elapsed() < Duration::from_secs(10));
    turn.join().unwrap();
    assert_eq!(code(t.finish()), "broker_denied: lease_not_current");
    assert!(clean(&r));
}

/// Everything is stopped while a verifier runs a patch. That never looks like a pass.
#[test]
fn a_stop_during_a_verification_leaves_no_receipt() {
    let dir = temporary();
    let state = dir.path().join("runner");
    let r = Runner::prepare(setup(&state)).unwrap();
    let w = World::at(system_clock()());
    // The patch waits, so the stop comes in the middle of its run.
    let c = w.candidate(vec![review::file("src/clamp.sh", &format!("sleep 5\n{}", review::FIX))]);
    let dirs = w.w.dirs.clone();
    let stopper = std::thread::spawn({
        let state = state.clone();
        move || {
            until("the patch runs", || processes(&state) > 0);
            halt(&dirs, &state)
        }
    });
    assert_eq!(code(w.job(&c).run(&r)), "broker_denied: halted");
    let s = stopper.join().unwrap();
    assert!(s.ok(), "{s:?}");
    assert!(clean(&r));
}

/// The supervisor is killed. The next sweep removes its job.
#[test]
fn a_job_of_a_killed_supervisor_is_swept_and_nothing_else() {
    let dir = temporary();
    let state = dir.path().join("runner");
    let w = World::at(system_clock()());
    let program = std::env::current_exe().unwrap().parent().unwrap().parent().unwrap().join("examples/abandoned");
    let mut child = std::process::Command::new(program).args([&state, &w.repo.path()]).arg(&w.repo.shas[0]).spawn().unwrap();
    until("the job runs", || leftovers(&state).is_ok_and(|l| !l.cgroups.is_empty()) && processes(&state) > 0);
    child.kill().unwrap();
    child.wait().unwrap();
    fs::create_dir(state.join("new-notes")).unwrap();
    assert_eq!(leftovers(&state).unwrap().jobs.len(), 1);
    assert_eq!(sweep(&state).unwrap().removed.len(), 1);
    assert_eq!(leftovers(&state).unwrap(), Leftovers::default());
    assert!(state.join("new-notes").exists(), "a name that no runner gives stays");
    assert!(list_cgroups().is_empty() || leftovers(&state).unwrap().cgroups.is_empty());
}

struct Small(std::path::PathBuf);
impl Small {
    fn new(at: std::path::PathBuf, bytes: u64) -> Self {
        fs::create_dir(&at).unwrap();
        mount_tmpfs(&at, bytes, 200, 0).unwrap();
        Self(at)
    }
    fn fill(&self) {
        let _ = fs::write(self.0.join("fill"), vec![0; 8_388_608]);
    }
    fn free(&self) {
        let _ = fs::remove_file(self.0.join("fill"));
    }
    fn names(&self) -> usize {
        fs::read_dir(&self.0).unwrap().count()
    }
}
impl Drop for Small {
    fn drop(&mut self) {
        let _ = unmount_under(&self.0);
    }
}

#[test]
fn a_full_disk_refuses_and_leaves_nothing_half_made() {
    let w = World::new();
    let at = |n: &str| w.w.path(n);
    for id in ["claim.kept", "claim.gone"] {
        put(&at("knowledge"), &record(id)).unwrap();
    }
    let one = |name: &str, kind, dir: &Path| Store { name: name.to_owned(), kind, dir: dir.to_owned() };
    let stores = [one("authority", Kind::Authority, &w.w.dirs.dir), one("knowledge", Kind::Evidence, &at("knowledge"))];
    let save = |out: &Path| {
        create(&Backup { stores: &stores, derived: &[], out, anchor: &w.w.dirs.anchor, floors: &[], revision: &sha() }, &w.w.clock.clock(), &undisturbed)
    };
    let tiny = Small::new(at("tiny"), 65_536);
    assert_eq!(code(save(&tiny.0.join("backup"))), "disk_full");
    assert_eq!(tiny.names(), 0, "no half backup is left");
    save(&at("backup")).unwrap();
    let back = |target: &Path, hook: &dyn Fn(&str)| {
        restore(&Restore { backup: &at("backup"), target, anchor: &w.w.dirs.anchor, checks: BTreeMap::new(), unchecked: &[] }, w.w.clock.clock(), hook)
    };
    assert_eq!(code(back(&tiny.0.join("restored"), &undisturbed)), "disk_full");
    assert_eq!(tiny.names(), 0);
    w.plain().revoke("record", "claim.gone", "owner-1", "withdrawn").unwrap();
    // There was enough space when the restore began, and then there was not.
    let small = Small::new(at("small"), 4_194_304);
    let target = small.0.join("restored");
    let mut refused = vec![];
    for stage in ["copied:authority", "copied:knowledge", "recovered", "before-switch"] {
        let hook = |s: &str| {
            if s == stage {
                small.fill();
            }
        };
        let r = back(&target, &hook);
        small.free();
        let Err(e) = r else { break };
        assert!(["disk_full", "authority_unavailable"].contains(&e.code.as_str()), "{stage}: {}", e.code);
        assert_eq!(small.names(), 0, "{stage}");
        refused.push(stage);
    }
    // Before the authority is recovered it must fail. Later only a few bytes are missing, and they may fit. Then the
    // restore has to be complete.
    assert!(refused.starts_with(&["copied:authority", "copied:knowledge"]), "{refused:?}");
    // All four fault injections may refuse, depending on filesystem allocation. In that case
    // no target should exist; prove recovery succeeds now that the space has been freed.
    if refused.len() == 4 {
        assert_eq!(small.names(), 0);
        back(&target, &undisturbed).unwrap();
    }
    let a = Authority::open(&Dirs::new(target.join("authority"), &w.w.dirs.anchor), w.w.clock.clock()).unwrap();
    assert!(a.meta().unwrap().halted && a.verify_audit().unwrap().ok() && target.join("restore.json").exists());
    assert_eq!(read(&target.join("knowledge")).unwrap().into_keys().collect::<Vec<_>>(), ["claim.kept"]);
}

#[test]
fn an_authority_on_a_full_disk_allows_nothing_until_there_is_space() {
    let dir = temporary();
    let small = Small::new(dir.path().join("disk"), 1_048_576);
    let a = Authority::create(&Dirs::new(small.0.join("state"), dir.path().join("anchor")), authority_clock()).unwrap();
    let write = || a.tx(NORMAL, |_, _| a.audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" }))).map(|_| ()).map_err(|e| e.code());
    small.fill();
    assert_eq!(write(), Err("authority_unavailable"));
    small.free();
    assert_eq!(write(), Ok(()));
}
