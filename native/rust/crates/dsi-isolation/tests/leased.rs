//! The way of an agent to the runner, with the real broker and the real jail. Synthetic people only.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
#[path = "../../dsi-authority/tests/common/mod.rs"]
mod people;
use common::{Repo, clean, setup, temporary};
use dsi_authority::broker::{Approvals, Broker, Pin};
use dsi_authority::store::Authority;
use dsi_isolation::leased::{Desk, LeasedWorktree, Who};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{RunOptions, Runner, Status, system_clock};
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use people::{H, MINUTE, WRITER};
use serde_json::json;
use std::time::{Duration, Instant};
use tempfile::TempDir;

struct World {
    h: H,
    r: Runner,
    repo: Repo,
    _dir: TempDir,
}
impl World {
    fn new() -> Self {
        let dir = temporary();
        let r = Runner::prepare(setup(&dir.path().join("state"))).unwrap();
        let mut h = H::at(system_clock()());
        let (version, digest) = r.tool_pin();
        h.tools.insert("sandbox-runner".to_owned(), Pin { version, digest });
        Self { h, r, repo: Repo::new(&[&[("a.txt", Some("a\n"))]]), _dir: dir }
    }
    fn used(&self, field: &str) -> i64 {
        let used: serde_json::Value = serde_json::from_str(&self.h.text("SELECT used FROM sessions WHERE actor = 'agent-a'")).unwrap();
        used[field].as_i64().unwrap()
    }
    fn open<'a>(&'a self, d: &'a Desk<'a, 'a, Runner>, actor: &str, ttl_ms: i64) -> dsi_contracts::error::Result<LeasedWorktree<'a, Runner>> {
        let s = self.h.session_of(actor, WRITER, "task-1");
        let who =
            Who { session: s.session, actor: json!({ "id": actor, "role": WRITER, "kind": "model" }), task_id: "task-1".into(), purpose: "implement".into() };
        d.open(who, &self.repo.path(), &self.repo.shas[0], "wt-1", ttl_ms)
    }
}
fn why<T>(r: dsi_contracts::error::Result<T>) -> (String, String) {
    r.err().map(|e| (e.code, e.detail)).unwrap()
}
fn denied(code: &str) -> (String, String) {
    ("broker_denied".to_owned(), code.to_owned())
}
fn ttl(m: i64) -> i64 {
    m * MINUTE
}

#[test]
fn an_authorized_run_is_metered_and_its_output_accepted_under_the_fencing_token() {
    let w = World::new();
    let (b, now): (Broker, _) = (w.h.broker(), || w.h.clock.t());
    let d = Desk { broker: &b, runner: &w.r, now: &now };
    let mut wt = w.open(&d, "agent-a", ttl(10)).unwrap();
    assert_eq!(why(w.open(&d, "agent-b", ttl(10))), denied("lease_not_current"));
    let out = wt.execute(&["/bin/sh", "-c", "echo b > a.txt; echo hello"], RunOptions::default()).unwrap();
    assert_eq!(out.stdout, "hello\n");
    assert_eq!((w.used("calls"), w.used("bytes")), (1, 6));
    assert!(w.used("wall_ms") > 0);
    let token = wt.lease.fencing_token;
    let done = wt.finish().unwrap();
    let files: Vec<_> = done.files.iter().map(dsi_isolation::tree::Change::to_value).collect();
    assert_eq!(files, [json!({ "path": "a.txt", "mode": "100644", "content": "b\n" })]);
    assert_eq!((done.fencing_token, &done.base_sha), (token, &w.repo.shas[0]));
    assert!(clean(&w.r));
    // Finishing and dropping both give the lease back.
    drop(w.open(&d, "agent-b", ttl(10)).unwrap());
    drop(w.open(&d, "agent-a", ttl(10)).unwrap());
    assert!(clean(&w.r));
    // A commit that cannot be read gives it back as well.
    let who = |s| Who { session: s, actor: json!({ "id": "agent-a", "role": WRITER, "kind": "model" }), task_id: "task-1".into(), purpose: "implement".into() };
    let s = w.h.session_of("agent-a", WRITER, "task-1").session;
    assert_eq!(why(d.open(who(s), &w.repo.path(), &"0".repeat(40), "wt-1", ttl(1))).0, "git_read_failed");
    drop(w.open(&d, "agent-b", ttl(10)).unwrap());
}

#[test]
fn a_disposable_worktree_cannot_export_partial_changes_after_a_signal() {
    let w = World::new();
    let (b, now): (Broker, _) = (w.h.broker(), || w.h.clock.t());
    let d = Desk { broker: &b, runner: &w.r, now: &now };
    let mut wt = w.open(&d, "agent-a", ttl(10)).unwrap();
    let out = wt.execute(&["/bin/sh", "-c", "echo draft > a.txt; kill -TERM $$"], RunOptions::default()).unwrap();
    assert_eq!((out.exit_code, out.exit_signal), (None, Some(15)));
    assert!(wt.execute(&["/bin/sh", "-c", "true"], RunOptions::default()).unwrap().ok());
    assert!(wt.finish().unwrap().files.is_empty());
    assert!(clean(&w.r));
}

#[test]
fn a_halt_a_lost_lease_and_a_spent_budget_stop_leased_work() {
    let w = World::new();
    let (b, now): (Broker, _) = (w.h.broker(), || w.h.clock.t());
    let d = Desk { broker: &b, runner: &w.r, now: &now };
    let mut wt = w.open(&d, "agent-a", ttl(1)).unwrap();
    // A run that never started stays charged in full. Two of them fill the budget for bytes.
    let big = || RunOptions { limits: Limits { output_bytes: 16_777_216, ..Limits::default() }, cwd: "/etc".to_owned(), ..RunOptions::default() };
    for _ in 0..2 {
        assert_eq!(why(wt.execute(&["/usr/bin/true"], big())).0, "command_invalid");
    }
    assert_eq!(why(wt.execute(&["/usr/bin/true"], big())), denied("budget_exhausted"));
    // The lease runs out and another writer takes over.
    w.h.clock.add(MINUTE + 1);
    let mut next = w.open(&d, "agent-b", ttl(10)).unwrap();
    assert_eq!(why(wt.execute(&["/usr/bin/true"], RunOptions::default())), denied("lease_not_current"));
    assert_eq!(why(wt.finish()), denied("lease_not_current"));

    // Another process stops everything. It has its own connection.
    let (dirs, clock) = (w.h.dirs.clone(), w.h.clock.clock());
    let other = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(400));
        let a = Authority::open(&dirs, clock).unwrap();
        let nobody = Principals::from_value(&json!({})).unwrap();
        let at = Instant::now();
        Broker::new(&a, nobody, Default::default(), Policy::shipped(), Approvals::SignedDecision).halt("owner-1", "drill").unwrap();
        at
    });
    let out = next.execute(&["/usr/bin/sleep", "60"], RunOptions::default()).unwrap();
    let at = other.join().unwrap();
    assert_eq!((out.status, out.code.as_deref(), out.ok()), (Status::Cancelled, Some("halted"), false));
    assert!(at.elapsed() < Duration::from_secs(2));
    assert_eq!(why(next.finish()), denied("halted"));
    assert!(clean(&w.r));
}
