//! The verifier with real isolation. Needs root on a disposable VM.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::jail::{clean, setup, temporary};
use common::{FIX, World, file, why};
use dsi_contracts::process::{Program, Request, call};
use dsi_isolation::image::programs_with;
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{Runner, Setup, system_clock};
use dsi_review::receipt::{receipt_problem, verdict_digest};
use ed25519_dalek::pkcs8::EncodePrivateKey;
use serde_json::{Value, json};
use std::ffi::OsString;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;

#[test]
fn the_fix_passes_and_a_second_clean_runner_agrees() {
    let dir = temporary();
    let w = World::at(system_clock()());
    let c = w.fixed();
    let verify = |name: &str, verifier| {
        let r = Runner::prepare(setup(&dir.path().join(name))).unwrap();
        let mut job = w.job(&c);
        job.verifier = verifier;
        let v = job.run(&r).unwrap();
        assert!(clean(&r));
        assert!(v.findings.is_empty(), "{:?}", v.findings);
        assert_eq!(v.receipt()["result"], "passed");
        let b = w.plain();
        assert_eq!(receipt_problem(&v.envelope, &w.office(&b)), None);
        verdict_digest(v.receipt()).unwrap()
    };
    assert_eq!(verify("one", "agent-b"), verify("two", "agent-c"));
}

#[test]
fn patches_that_try_to_cheat_fail() {
    let dir = temporary();
    let r = Runner::prepare(setup(&dir.path().join("state"))).unwrap();
    let w = World::at(system_clock()());
    let who = w.who("agent-b");
    for (name, content, want) in [
        ("exits with success", format!("exit 0\n{FIX}"), "wrong_result"),
        ("prints something else first", format!("echo ok\n{FIX}"), "wrong_result"),
        ("rewrites the verifier", format!("echo 'echo 0; echo 2' > /work/.dsi-verify/low.sh || echo read-only\n{FIX}"), "wrong_result"),
        ("changes nothing that matters", format!("{}#\n", common::BUG), "wrong_result"),
        ("never ends", format!("while :; do :; done\n{FIX}"), "limit_reached"),
    ] {
        let c = w.candidate(vec![file("src/clamp.sh", &content)]);
        let mut job = w.job(&c);
        // CPU time and not time on the clock: a busy host must not turn a wrong result into an unfinished run.
        (job.limits, job.who) = (Limits { cpu_ms: 1500, ..Limits::default() }, Some(who.clone()));
        let v = job.run(&r).unwrap();
        assert_eq!((why(&v, "case.low").as_str(), &v.receipt()["result"]), (want, &serde_json::json!("failed")), "{name}");
    }
    assert!(clean(&r));
}

/// The program as another language uses it: a process that gets one line and gives one line.
#[test]
fn another_program_gets_a_receipt_from_the_real_jail_and_a_draft_from_a_process_without_a_key() {
    let dir = temporary();
    let w = World::at(system_clock()());
    let at = |n: &str| w.w.path(n);
    // The host registers the runner that it has probed, with the program that a case of the plan needs.
    let sort = "/usr/bin/sort";
    let programs = programs_with(&[sort]).unwrap();
    let (version, digest) = Runner::prepare(Setup { programs, ..setup(&dir.path().join("probed")) }).unwrap().tool_pin();
    let mut plan = common::plan();
    plan["files"].as_array_mut().unwrap().push(json!({ "path": ".dsi-verify/words", "content": "b\na\n" }));
    let sorts = json!({ "id": "sorts", "kind": "preserve", "argv": [sort, "/work/.dsi-verify/words"], "required": true, "expect": { "exit_code": 0, "stdout": "a\nb\n" } });
    plan["cases"].as_array_mut().unwrap().push(sorts);
    let secret = |name: &str, text: &str| {
        std::fs::write(at(name), text).unwrap();
        std::fs::set_permissions(at(name), std::fs::Permissions::from_mode(0o600)).unwrap();
    };
    secret("policy.json", &w.w.policy.to_string());
    secret("tools.json", &json!({ "sandbox-runner": { "version": version, "digest": digest } }).to_string());
    secret("key.pem", &w.keys["agent-b"].to_pkcs8_pem(Default::default()).unwrap());
    secret("plan.json", &plan.to_string());
    let (repo, runner) = (w.repo.path(), dir.path().join("runner"));
    let path = Path::new(env!("CARGO_BIN_EXE_dsi-review"));
    let ask = |more: &[&str], command: &str, input: Value| {
        let args = [&["serve", command, "--state", "authority", "--anchor", "anchor", "--policy", "policy.json"], more].concat();
        let args: Vec<OsString> = args.into_iter().map(OsString::from).collect();
        let m = Request { id: "one".into(), command: command.into(), revision: None, input, deadline_ms: 60_000 };
        call(&Program { path, args: &args, env: &[], dir: &at(".") }, &m)
    };
    let own = ["--tools", "tools.json", "--key", "key.pem", "--verifier", "agent-b", "--plan", "plan.json", "--repo", repo.to_str().unwrap(), "--runner"];
    let plain = [&own[..], &[runner.to_str().unwrap(), "--disposable-vm", "synthetic-test-operator"]].concat();
    let own = [&plain[..], &["--program", sort]].concat();
    let (c, who) = (w.fixed(), w.who("agent-b"));
    let order = json!({ "session": who.session, "purpose": who.purpose, "task": w.task, "candidate": c.to_value(), "author": common::actor("agent-a"), "reviews": w.reviews(&c) });
    let v = ask(&own, "verify", order.clone()).unwrap();
    assert_eq!((&v["result"], &v["candidate_digest"]), (&json!("passed"), &json!(c.digest())));
    let draft = json!({
        "task": w.task, "candidate": order["candidate"], "envelope": v["envelope"], "risks": v["risks"], "title": "Respect the lower bound", "rationale": "clamp ignored lo.",
        "reproduction": "Run the tests.", "rollback": "Revert the commit.", "repo": c.repo(), "base_branch": "main",
    });
    let b = ask(&[], "bundle", draft).unwrap();
    assert_eq!((&b["ready"], &b["content"]["candidate_digest"]), (&json!(true), &json!(c.digest())));
    assert_eq!(std::fs::read_dir(runner.join("jobs")).unwrap().count(), 0);
    assert!(dsi_isolation::host::mounts_under(&runner).is_empty());
    // The same runner without the program is another one.
    assert!(ask(&plain, "verify", order.clone()).is_err());
    // Another runner than the registered one does not verify.
    secret("tools.json", &json!({ "sandbox-runner": { "version": version, "digest": "0".repeat(64) } }).to_string());
    assert!(ask(&own, "verify", order).is_err());
}
