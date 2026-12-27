//! Times of backup, restore, migration, stop and sweep.
//! `cargo run --release --features jail-tests --example recovery_times -p dsi-recovery`
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
#[path = "../../dsi-isolation/tests/common/mod.rs"]
mod jail;
use dsi_authority::broker::{Approvals, Broker};
use dsi_authority::store::{Authority, Dirs, NORMAL, system_clock};
use dsi_isolation::runner::{Runner, leftovers, sweep};
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_recovery::backup::{Backup, Kind, Restore, Store, create, restore};
use dsi_recovery::emergency::{Stop, stop};
use dsi_recovery::evidence::put;
use dsi_recovery::first_run::record;
use dsi_recovery::migrate::{compare, migrate};
use dsi_recovery::undisturbed;
use serde_json::json;
use std::collections::BTreeMap;
use std::path::Path;
use std::time::{Duration, Instant};

fn spread(name: &str, mut t: Vec<f64>) {
    t.sort_by(f64::total_cmp);
    let n = t.len();
    println!("{name}: p50 {:.1} p95 {:.1} max {:.1} ms (n={n})", t[n / 2], t[n * 95 / 100], t[n - 1]);
}
fn ms(f: impl FnOnce()) -> f64 {
    let begin = Instant::now();
    f();
    begin.elapsed().as_secs_f64() * 1000.0
}
fn halt(dirs: &Dirs, runner: Option<&Path>) -> dsi_recovery::emergency::Stopped {
    stop(Stop { dirs, clock: system_clock(), by: "owner-1", reason: "drill", switches: &[], runner })
}

fn sizes(records: usize, entries: usize, n: usize) {
    let dir = tempfile::tempdir().unwrap();
    let at = |x: String| dir.path().join(x);
    let dirs = Dirs::new(at("authority".into()), at("anchor".into()));
    let a = Authority::create(&dirs, system_clock()).unwrap();
    a.tx(NORMAL, |_, _| (0..entries).try_for_each(|_| a.audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" })).map(|_| ()))).unwrap();
    for i in 0..records {
        put(&at("knowledge".into()), &record(&format!("claim.n{i}"))).unwrap();
    }
    let one = |name: &str, kind| Store { name: name.to_owned(), kind, dir: at(name.to_owned()) };
    let stores = [one("authority", Kind::Authority), one("knowledge", Kind::Evidence)];
    let name = format!("{records} records, {entries} audit entries");
    let save = |i: usize| {
        let out = at(format!("backup-{i}"));
        create(
            &Backup { stores: &stores, derived: &[], out: &out, anchor: &dirs.anchor, floors: &[], revision: &"a".repeat(40) },
            &system_clock(),
            &undisturbed,
        )
        .unwrap();
    };
    spread(&format!("backup, {name}"), (0..n).map(|i| ms(|| save(i))).collect());
    let b = Broker::new(&a, Principals::from_value(&json!({})).unwrap(), BTreeMap::new(), Policy::shipped(), Approvals::SignedDecision);
    for i in 0..records / 10 {
        b.revoke("record", &format!("claim.n{i}"), "owner-1", "withdrawn").unwrap();
    }
    halt(&dirs, Some(&at("no-runner".into())));
    let copies: Vec<_> = (0..n).map(|i| Dirs::new(at(format!("m-{i}")), at(format!("ma-{i}")))).collect();
    spread(&format!("migrate, {name}"), copies.iter().map(|to| ms(|| drop(migrate(&dirs, to, None, system_clock(), &undisturbed).unwrap()))).collect());
    spread(&format!("compare, {name}"), copies.iter().map(|to| ms(|| assert_eq!(compare(&dirs, to).unwrap()["safe_to_go_back"], true))).collect());
    let back = |i: usize| {
        let r = Restore { backup: &at("backup-0".into()), target: &at(format!("restored-{i}")), anchor: &dirs.anchor, checks: BTreeMap::new(), unchecked: &[] };
        assert_eq!(restore(&r, system_clock(), &undisturbed).unwrap()["withheld"]["knowledge"], records / 10);
    };
    spread(&format!("restore, {name}"), (0..n).map(|i| ms(|| back(i))).collect());
}

fn jobs() {
    let (dir, repo) = (jail::temporary(), jail::Repo::new(&[&[("a.txt", Some("a"))]]));
    let state = dir.path().join("runner");
    let r = Runner::prepare(jail::setup(&state)).unwrap();
    let running = |n: usize| {
        while leftovers(&state).unwrap().cgroups.iter().filter(|c| !dsi_isolation::host::members(c).unwrap_or_default().is_empty()).count() < n {
            std::thread::sleep(Duration::from_millis(2));
        }
    };
    for (jobs, works) in [(1, true), (1, false), (3, true)] {
        let (mut all, mut first) = (vec![], vec![]);
        for i in 0..20 {
            let dirs = Dirs::new(dir.path().join(format!("a-{jobs}-{works}-{i}")), dir.path().join(format!("b-{jobs}-{works}-{i}")));
            if works {
                Authority::create(&dirs, system_clock()).unwrap();
            }
            std::thread::scope(|s| {
                for _ in 0..jobs {
                    s.spawn(|| {
                        let mut ws = r.create_workspace(&repo.path(), &repo.shas[0], &[]).unwrap();
                        r.run(&mut ws, &["/bin/sh", "-c", "for i in 1 2 3 4; do sleep 60 & done; wait"], &Default::default()).unwrap();
                        r.destroy(ws).unwrap();
                    });
                }
                running(jobs);
                let mut x = None;
                all.push(ms(|| x = Some(halt(&dirs, Some(&state)))));
                let x = x.unwrap();
                assert_eq!((x.ok(), x.jobs_killed), (works, jobs));
                first.push(f64::from(u32::try_from(x.first_kill_ms).unwrap()));
            });
        }
        let name = format!("stop {jobs} job(s){}", if works { "" } else { " without an authority" });
        spread(&name, all);
        spread(&format!("{name}, first job dead"), first);
    }
    let program = std::env::current_exe().unwrap().parent().unwrap().join("abandoned");
    let one = || {
        let mut c = std::process::Command::new(&program).args([&state, &repo.path()]).arg(&repo.shas[0]).spawn().unwrap();
        running(1);
        c.kill().unwrap();
        c.wait().unwrap();
        ms(|| assert_eq!(sweep(&state).unwrap().removed.len(), 1))
    };
    spread("sweep one abandoned job", (0..20).map(|_| one()).collect());
}

fn main() {
    sizes(50, 1000, 20);
    sizes(1000, 50_000, 10);
    jobs();
    let status = std::fs::read_to_string("/proc/self/status").unwrap();
    println!("{}", status.lines().find(|l| l.starts_with("VmHWM")).unwrap());
}
