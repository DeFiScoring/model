//! `dsi-isolation serve` as another program uses it, with the real authority and the real jail.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
#[path = "../../dsi-authority/tests/common/mod.rs"]
mod people;
use common::{Repo, setup, temporary};
use dsi_authority::broker::{Lease, Opening};
use dsi_contracts::process::{Program, Request, call, read_message};
use dsi_contracts::{canonical, digest};
use dsi_isolation::command::serve;
use dsi_isolation::runner::{Leftovers, Runner, system_clock};
use dsi_isolation::tree::{Entry, tree_digest};
use people::{MINUTE, W, WRITER, with};
use serde_json::{Value, json};
use std::ffi::OsString;
use std::io::{BufReader, Write};
use std::os::fd::AsFd;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};
use tempfile::TempDir;

struct World {
    w: W,
    repo: Repo,
    dir: TempDir,
    session: String,
    lease: Lease,
}
impl World {
    fn new(lease_ms: i64) -> Self {
        let dir = temporary();
        let w = W::with(system_clock()(), |_| {});
        let (version, pin) = Runner::prepare(setup(&dir.path().join("probed"))).unwrap().tool_pin();
        std::fs::write(w.path("policy.json"), w.policy.to_string()).unwrap();
        std::fs::write(w.path("tools.json"), json!({ "sandbox-runner": { "version": version, "digest": pin } }).to_string()).unwrap();
        let files = [("a.txt", Some("a\n")), (".env", Some("SYNTHETIC=1")), ("evaluation/HoldOut/x.txt", Some("canary-h")), ("own/x.txt", Some("canary-o"))];
        let files = [&files[..], &[("copy.txt", Some("canary-h"))]].concat();
        let repo = Repo::new(&[&files, &[("a.txt", Some("different revision\n"))]]);
        let l = w.ledger();
        let b = w.broker(&l);
        let s = b.open_session(Opening { actor: "model-writer", role: WRITER, purpose: "implement", task_id: "task-1", ttl_ms: 60 * MINUTE }).value.unwrap();
        let lease = b.acquire_lease(&s.token, "wt-1", &repo.shas[0], lease_ms).value.unwrap();
        drop(b);
        drop(l);
        Self { w, repo, dir, session: s.token, lease }
    }
    fn args(&self) -> Vec<String> {
        let (repo, runner) = (self.repo.path(), self.dir.path().join("runner"));
        let list =
            ["serve", "--state", "authority", "--anchor", "anchor", "--policy", "policy.json", "--tools", "tools.json", "--repo", repo.to_str().unwrap()];
        let more = ["--runner", runner.to_str().unwrap(), "--disposable-vm", "synthetic-test-operator", "--leave-out", "own/"];
        list.iter().chain(&more).map(|x| (*x).to_owned()).collect()
    }
    fn job(&self, script: &str) -> Value {
        json!({
            "session": self.session, "actor": { "id": "model-writer", "role": WRITER, "kind": "model" }, "task_id": "task-1", "purpose": "implement",
            "lease": { "worktree_id": "wt-1", "fencing_token": self.lease.fencing_token }, "base_sha": self.repo.shas[0], "tree_digest": null, "changes": [],
            "argv": ["/bin/sh", "-c", script], "cwd": "/work", "limits": {}, "return_changes": true,
        })
    }
    /// Answers of one process that gets all of these.
    fn ask(&self, jobs: &[Value]) -> Vec<Result<Value, String>> {
        let lines: String = jobs.iter().enumerate().map(|(i, j)| line(&format!("job-{i}"), "run", j)).collect();
        let (mut out, nobody) = (vec![], std::fs::File::open("/dev/null").unwrap());
        serve(&self.args(), &self.w.path("."), &mut lines.as_bytes(), &mut out, nobody.as_fd()).unwrap();
        let mut out = out.as_slice();
        let answer = |v: Value| if v["error"].is_null() { Ok(v["output"].clone()) } else { Err(v["error"]["code"].as_str().unwrap().to_owned()) };
        std::iter::from_fn(|| read_message(&mut out, "process-response").unwrap()).map(answer).collect()
    }
    fn left(&self) -> Leftovers {
        dsi_isolation::runner::Leftovers {
            jobs: std::fs::read_dir(self.dir.path().join("runner/jobs")).unwrap().map(|e| e.unwrap().file_name().into_string().unwrap()).collect(),
            mounts: dsi_isolation::host::mounts_under(&self.dir.path().join("runner")),
            cgroups: vec![],
        }
    }
}
fn line(id: &str, command: &str, input: &Value) -> String {
    let m = json!({
        "schema": "dsi.process-request.v1", "id": id, "command": command, "revision": null, "input": input, "input_digest": digest(input).unwrap(), "deadline_ms": 100_000,
    });
    canonical(&m).unwrap() + "\n"
}

#[test]
fn a_current_lease_only_runs_its_pinned_base() {
    let w = World::new(10 * MINUTE);
    let job = w.job("cat a.txt");
    let other_base = with(job.clone(), json!({ "base_sha": w.repo.shas[1] }));
    let no_writer = with(job.clone(), json!({ "lease": null }));
    let replies = w.ask(&[other_base, no_writer, job]);
    assert_eq!(replies[0], Err("revision_changed".to_owned()));
    assert_eq!(replies[1], Err("lease_required".to_owned()));
    assert_eq!(replies[2].as_ref().unwrap()["stdout"], "a\n");
    assert_eq!(w.w.number("SELECT count(*) FROM grants"), 1);
    assert_eq!(w.left(), Leftovers::default());
}
fn text(path: &str, content: &str) -> Value {
    json!({ "path": path, "mode": "100644", "content": content })
}

#[test]
fn another_program_gets_the_result_and_the_changes_of_its_own_tree() {
    let w = World::new(10 * MINUTE);
    let args: Vec<OsString> = w.args().into_iter().map(OsString::from).collect();
    let mut job = w.job("cat a.txt n.txt; ls -A /base /work; echo c > c.txt; rm a.txt; exit 3");
    job["changes"] = json!([text("n.txt", "new\n")]);
    let start = [("a.txt", "a\n"), ("n.txt", "new\n")].map(|(p, c)| (p.to_owned(), Entry::new(c.into(), false))).into();
    job["tree_digest"] = json!(tree_digest(&start).unwrap());
    let m = Request { id: "one".into(), command: "run".into(), revision: Some(w.repo.shas[0].clone()), input: job.clone(), deadline_ms: 100_000 };
    let v = call(&Program { path: env!("CARGO_BIN_EXE_dsi-isolation").as_ref(), args: &args, env: &[], dir: &w.w.path(".") }, &m).unwrap();
    // A command that fails is an answer.
    assert_eq!(
        (&v["status"], &v["exit_code"], &v["stdout"], &v["truncated"]),
        (&json!("completed"), &json!(3), &json!("a\nnew\n/base:\na.txt\nn.txt\n\n/work:\na.txt\nn.txt\n"), &json!(false))
    );
    assert_eq!(v["changes"], json!([{ "path": "a.txt", "mode": null, "content": null }, text("c.txt", "c\n")]));
    assert_eq!(v["changes_digest"], digest(&v["changes"]).unwrap());
    assert_eq!((&v["tree_digest"], &v["fencing_token"]), (&job["tree_digest"], &json!(w.lease.fencing_token)));
    assert_eq!(v["left_out"], json!({ "credentials": 1, "protected": 3 }));
    assert_eq!((&v["receipt"]["base_sha"], &v["receipt"]["ok"]), (&json!(w.repo.shas[0]), &json!(false)));
    // One run was charged, by the runner alone.
    let used: Value = serde_json::from_str(&w.w.text("SELECT used FROM sessions")).unwrap();
    assert_eq!((&used["calls"], w.w.number("SELECT count(*) FROM grants")), (&json!(1), 1));
    assert_eq!(w.left(), Leftovers::default());
}

#[test]
fn a_message_cannot_reach_beyond_its_session_its_tree_or_its_limits() {
    let w = World::new(10 * MINUTE);
    let ok = w.job("true");
    let cases: Vec<(Value, &str)> = vec![
        // Whose job it is.
        (json!({ "session": "0".repeat(64) }), "session_unknown"),
        (json!({ "actor.id": "model-reviewer" }), "session_mismatch"),
        (json!({ "task_id": "task-2" }), "session_mismatch"),
        (json!({ "lease.fencing_token": w.lease.fencing_token + 1 }), "lease_not_current"),
        (json!({ "lease.worktree_id": "wt-2" }), "lease_not_current"),
        // A folder or a repository of the host has no name here.
        (json!({ "repo": "/etc" }), "request_malformed"),
        (json!({ "directory": "/etc" }), "request_malformed"),
        (json!({ "cwd": "/etc" }), "command_invalid"),
        (json!({ "argv": ["sh"] }), "command_invalid"),
        (json!({ "base_sha": "main" }), "revision_not_pinned"),
        (json!({ "tree_digest": "0".repeat(64) }), "tree_mismatch"),
        // What root would write.
        (json!({ "changes": [text("../../escape", "x")] }), "change_path_refused"),
        (json!({ "changes": [text("/etc/escape", "x")] }), "change_path_refused"),
        (json!({ "changes": [text(".env", "x")] }), "change_path_refused"),
        (json!({ "changes": [text("b", "x"), text("B", "x")] }), "change_path_refused"),
        (json!({ "changes": [text("evaluation/holdout/x.txt", "x")] }), "change_path_left_out"),
        (json!({ "changes": [text("copy.txt", "x")] }), "change_path_left_out"),
        (json!({ "changes": [text("own/y", "x")] }), "change_path_left_out"),
        (json!({ "changes": [text("big", &"x".repeat(600_000))] }), "changes_too_large"),
        (json!({ "changes": [{ "path": "b", "mode": "120000", "content": "a.txt" }] }), "request_malformed"),
        // Limits.
        (json!({ "limits": { "output_bytes": 262_145 } }), "limit_out_of_range"),
        (json!({ "limits": { "wall_ms": 100_000 } }), "limit_beyond_deadline"),
        (json!({ "limits": { "network": 1 } }), "limit_unknown"),
    ];
    // What the job leaves.
    let scripts = [
        ("printf '\\377' > b", "output_binary"),
        ("cp -s /work/a.txt l", "output_symlink"),
        ("i=0; while [ $i -lt 51 ]; do echo x > f$i; i=$((i+1)); done", "output_too_large"),
        ("mkdir own; echo x > own/x.txt", "output_path_left_out"),
        ("echo x > copy.txt", "output_path_left_out"),
    ];
    let mut jobs: Vec<Value> = cases.iter().map(|(over, _)| with(ok.clone(), over.clone())).collect();
    jobs.extend(scripts.map(|s| w.job(s.0)));
    let codes = cases.iter().map(|c| c.1).chain(scripts.map(|s| s.1));
    // The same without the changes is an answer. A flood is cut and says so. And the first job still works at the end.
    jobs.push(with(w.job("cp -s /work/a.txt l; echo done"), json!({ "return_changes": false })));
    jobs.push(with(w.job("while :; do echo xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx; done"), json!({ "return_changes": false })));
    jobs.push(ok);
    let mut got = w.ask(&jobs);
    assert_eq!(got.len(), jobs.len());
    let (last, flood, plain) = (got.pop().unwrap().unwrap(), got.pop().unwrap().unwrap(), got.pop().unwrap().unwrap());
    for ((got, code), job) in got.iter().zip(codes).zip(&jobs) {
        assert_eq!(got.as_ref().err().map(String::as_str), Some(code), "{}", job["argv"]);
    }
    assert_eq!((&plain["stdout"], &plain["changes"], &plain["changes_digest"]), (&json!("done\n"), &Value::Null, &Value::Null));
    assert_eq!((&flood["status"], &flood["code"], &flood["truncated"]), (&json!("limit"), &json!("output_limit"), &json!(true)));
    assert_eq!(flood["stdout"].as_str().unwrap().len(), 262_144);
    assert_eq!((&last["exit_code"], &last["changes"]), (&json!(0), &json!([])));
    assert_eq!(w.left(), Leftovers::default());
}

#[test]
fn a_signalled_command_does_not_export_its_changes() {
    let w = World::new(10 * MINUTE);
    let v = w.ask(&[w.job("echo draft > a.txt; kill -TERM $$")]).remove(0).unwrap();
    assert_eq!((&v["exit_code"], &v["exit_signal"]), (&Value::Null, &json!(15)));
    assert_eq!(v["changes"], json!([]));
    assert_eq!(v["changes_digest"], digest(&json!([])).unwrap());
    assert_eq!(w.left(), Leftovers::default());
}

#[test]
fn a_job_ends_with_its_lease_and_with_the_program_that_asked() {
    let w = World::new(8000);
    let at = Instant::now();
    let v = w.ask(&[w.job("echo draft > a.txt; sleep 60")]).remove(0).unwrap();
    assert_eq!((&v["status"], &v["code"]), (&json!("cancelled"), &json!("lease_not_current")));
    assert_eq!(v["changes"], json!([]));
    assert_eq!(v["changes_digest"], digest(&json!([])).unwrap());
    assert!(at.elapsed() < Duration::from_secs(15));
    // Too late for another one.
    assert_eq!(w.ask(&[w.job("true")]), [Err("lease_not_current".to_owned())]);

    let w = World::new(10 * MINUTE);
    let mut c = Command::new(env!("CARGO_BIN_EXE_dsi-isolation"));
    let mut child = c.args(w.args()).current_dir(w.w.path(".")).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
    let mut stdin = child.stdin.take().unwrap();
    let out = BufReader::new(child.stdout.take().unwrap());
    stdin.write_all(line("one", "run", &w.job("sleep 60 & sleep 60")).as_bytes()).unwrap();
    let until = Instant::now() + Duration::from_secs(20);
    while w.w.number("SELECT count(*) FROM grants WHERE state = 'redeemed'") == 0 {
        assert!(Instant::now() < until);
        std::thread::sleep(Duration::from_millis(20));
    }
    // The caller is killed: both ends of its pipes close, and nobody tells this program.
    let at = Instant::now();
    drop((stdin, out));
    assert!(!child.wait().unwrap().success());
    assert!(at.elapsed() < Duration::from_secs(5), "{:?}", at.elapsed());
    assert_eq!(w.left(), Leftovers::default());
    assert_eq!(w.w.number("SELECT count(*) FROM grants WHERE state = 'settled'"), 1, "what it used is charged");
}
