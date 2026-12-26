//! The verifier with real isolation. Needs root on a disposable VM.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::jail::{clean, setup, temporary};
use common::{FIX, World, file, why};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{Runner, system_clock};
use dsi_review::receipt::{receipt_problem, verdict_digest};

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
