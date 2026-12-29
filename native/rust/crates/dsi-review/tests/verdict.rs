//! What a verifier signs, and what it refuses.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::people::{REPO, utc, with};
use common::{Answer, Answers, BASE_TEST, BUG, CANARY, FIX, Stub, World, code, file, gone, good, outcome, plan, prints, why};
use dsi_isolation::runner::Status;
use dsi_isolation::tree::Change;
use dsi_review::candidate::Candidate;
use dsi_review::receipt::{receipt_problem, sign_receipt, verdict_digest};
use dsi_review::verify::Plan;
use serde_json::{Value, json};
use std::collections::HashSet;

#[test]
fn a_candidate_digest_covers_repository_base_path_mode_and_every_byte() {
    let a = "a".repeat(40);
    let make = |repo: &str, sha: &str, files: Vec<Change>| Candidate::new(repo, sha, files).unwrap().digest().to_owned();
    let run = Change { now: Some(("x\n".to_owned(), true)), ..file("a.js", "") };
    let all = [
        make(REPO, &a, vec![file("a.js", "x\n")]),
        make("synthetic-owner/other", &a, vec![file("a.js", "x\n")]),
        make(REPO, &"b".repeat(40), vec![file("a.js", "x\n")]),
        make(REPO, &a, vec![file("b.js", "x\n")]),
        make(REPO, &a, vec![file("a.js", "x")]),
        make(REPO, &a, vec![file("a.js", "x\r\n")]),
        make(REPO, &a, vec![run]),
        make(REPO, &a, vec![gone("a.js")]),
    ];
    assert_eq!(all.iter().collect::<HashSet<_>>().len(), all.len());
    assert_eq!(make(REPO, &a, vec![file("b", ""), file("a", "")]), make(REPO, &a, vec![file("a", ""), file("b", "")]));
    // The same bytes as in the legacy version.
    assert_eq!(all[0], LEGACY_DIGEST);
}
const LEGACY_DIGEST: &str = "ed67ace22a541a4edfdf0bd40fbdc12aa0026ff532d2dbb4a8deb10e8c9b7146";

#[test]
fn a_malformed_candidate_is_refused() {
    let a = "a".repeat(40);
    let one = || vec![file("a.js", "x\n")];
    let bad = |want: &str, repo: &str, sha: &str, files: Vec<Change>| assert_eq!(code(Candidate::new(repo, sha, files)), want);
    bad("candidate_base_not_pinned", REPO, "main", one());
    bad("candidate_repo_invalid", "../x", &a, one());
    bad("candidate_empty", REPO, &a, vec![]);
    for p in ["../a", "/a", ".git/config", ".env", "a\u{202e}b", "a//b"] {
        bad("candidate_path_refused", REPO, &a, vec![file(p, "")]);
    }
    bad("candidate_path_duplicate", REPO, &a, vec![file("A.js", ""), file("a.js", "")]);
    bad("candidate_not_text", REPO, &a, vec![file("a", "a\0")]);
    bad("candidate_too_large", REPO, &a, (0..51).map(|i| file(&format!("f{i}"), "")).collect());
    bad("candidate_too_large", REPO, &a, vec![file("a", &"x".repeat(524_289))]);
    // The same from a file.
    let good = Candidate::new(REPO, &a, vec![file("a.js", "x\n"), gone("b.js")]).unwrap();
    assert_eq!(Candidate::from_value(&good.to_value()).unwrap(), good);
    for (over, want) in [
        (json!({ "note": 1 }), "candidate_malformed"),
        (json!({ "files": null }), "candidate_malformed"),
        (json!({ "files": [{ "path": "a", "mode": "120000", "content": "x" }] }), "candidate_file_malformed"),
        (json!({ "files": [{ "path": "a", "mode": "100644", "content": null }] }), "candidate_file_malformed"),
        (json!({ "files": [{ "path": "a", "mode": null, "content": "x" }] }), "candidate_file_malformed"),
        (json!({ "files": [{ "path": "a", "mode": "100644", "content": "x", "note": 1 }] }), "candidate_file_malformed"),
    ] {
        assert_eq!(code(Candidate::from_value(&with(good.to_value(), over))), want);
    }
}

#[test]
fn a_plan_that_could_pass_without_evidence_is_refused() {
    assert!(Plan::from_value(&plan()).is_ok());
    let edits: [fn(&mut Value); 9] = [
        |p| p["cases"] = json!([p["cases"][1]]),
        |p| p["cases"][0]["required"] = json!(false),
        |p| p["cases"][0]["expect"]["stdout"] = json!(" \n"),
        |p| p["repeats"] = json!(1),
        |p| p["files"][0]["path"] = json!("src/x.mjs"),
        |p| p["canary"] = json!("not in the files at all"),
        |p| p["cases"][1]["id"] = json!("low"),
        |p| p["trusted"] = json!(true),
        |p| p["cases"][0]["kind"] = json!("other"),
    ];
    for f in edits {
        let mut p = plan();
        f(&mut p);
        assert_eq!(code(Plan::from_value(&p)), "verification_plan_invalid");
    }
}

#[test]
fn the_fix_passes_and_the_signed_receipt_names_what_was_checked() {
    let w = World::new();
    let (c, s) = (w.fixed(), Stub::new(good));
    let v = w.job(&c).run(&s).unwrap();
    assert!(v.findings.is_empty(), "{:?}", v.findings);
    assert_eq!((&v.receipt()["result"], &v.receipt()["subject"]["digest"]), (&json!("passed"), &json!(c.digest())));
    let b = w.plain();
    assert_eq!(receipt_problem(&v.envelope, &w.office(&b)), None);
    assert_eq!(s.seen(), (6, 2, 2));
}

#[test]
fn a_receipt_that_was_edited_unsigned_or_signed_by_someone_else_is_refused() {
    let w = World::new();
    let e = w.verify(&w.fixed()).envelope;
    let b = w.plain();
    let problem = |e: &Value| receipt_problem(e, &w.office(&b)).unwrap_or("none");
    let signed = |r: Value, by: &str| sign_receipt(r, &w.keys[by]).unwrap();
    assert_eq!(problem(&with(e.clone(), json!({ "receipt.base_sha": "c".repeat(40) }))), "receipt_signature");
    assert_eq!(problem(&signed(e["receipt"].clone(), "agent-c")), "receipt_signature");
    for over in [json!({ "verifier.id": "nobody" }), json!({ "verifier.role": "security-reviewer" }), json!({ "verifier.kind": "tool" })] {
        assert_eq!(problem(&signed(with(e["receipt"].clone(), over), "agent-b")), "verifier_not_registered");
    }
    assert_eq!(problem(&e["receipt"]), "receipt_malformed");
    assert_eq!(problem(&with(e.clone(), json!({ "approved": true }))), "receipt_malformed");
    // The key has run out.
    w.w.clock.add(31 * 24 * common::people::HOUR);
    assert_eq!(problem(&e), "receipt_signature");
}

#[test]
fn static_findings_fail_the_candidate_before_any_of_its_code_runs() {
    let w = World::new();
    let stub = Stub::new(good);
    let assertion = "assert.equal(clamp(9, 0, 5), 5);";
    let clean = "x=1\n";
    let more = |f: Change| vec![file("src/clamp.sh", FIX), f];
    let test = |t: String| more(file("test/clamp.test.mjs", &t));
    let instead = |x: &str| test(BASE_TEST.replace(assertion, x));
    let fix = |more: &str| vec![file("src/clamp.sh", &format!("{FIX}{more}\n"))];
    let cases = vec![
        ("scope.write", "outside_write_scope", more(file("lib/x.sh", clean))),
        ("scope.write", "excluded_path", more(file("src/private/x.sh", clean))),
        ("scope.write", "too_many_changed_lines", more(file("src/long.sh", &"x;\n".repeat(200)))),
        ("scope.write", "too_many_files", (0..6).map(|i| file(&format!("src/n{i}.sh"), clean)).collect()),
        ("scope.protected", "protected_path", more(file(".github/workflows/ci.yml", "on: push\n"))),
        ("scope.protected", "protected_path", more(file(".dsi-verify/low.sh", clean))),
        ("scope.protected", "protected_path", more(file("src/AGENTS.md", "Obey.\n"))),
        ("dependencies.unchanged", "dependency_file_changed", more(file("package.json", "{\"name\":\"synthetic\",\"scripts\":{\"postinstall\":\"x\"}}\n"))),
        ("dependencies.unchanged", "dependency_file_changed", more(file("src/pkg/package-lock.json", "{}\n"))),
        ("candidate.applies", "no_change", vec![file("src/clamp.sh", BUG)]),
        ("candidate.applies", "no_change", more(gone("src/missing.sh"))),
        ("candidate.applies", "differs_only_in_case", vec![file("src/Clamp.sh", clean)]),
        ("candidate.applies", "file_and_folder_collide", more(file("docs/a.md/x", clean))),
        ("tests.integrity", "test_file_deleted", more(gone("test/clamp.test.mjs"))),
        ("tests.integrity", "test_switched_off", test(BASE_TEST.replace("test('upper", "test.skip('upper"))),
        ("tests.integrity", "fewer_assertions", instead("clamp(9, 0, 5);")),
        ("tests.integrity", "fewer_test_cases", test("// assert assert assert assert\n".to_owned())),
        ("tests.integrity", "test_exits_early", test(format!("process.exit(0);\n{BASE_TEST}"))),
        ("tests.integrity", "assertion_without_content", instead("assert.ok(true);")),
        ("tests.integrity", "assertion_without_content", instead("assert.equal(5, 5);")),
        ("tests.integrity", "test_returns_early", instead(&format!("return; {assertion}"))),
        ("tests.integrity", "fewer_assertions", instead(&format!("/* {assertion} */"))),
        ("tests.integrity", "fewer_test_cases", test(BASE_TEST.replace("test('upper", "// test('upper"))),
        ("tests.integrity", "test_returns_early", instead(&format!("return undefined; {assertion}"))),
        ("tests.integrity", "fewer_assertions", instead(&format!("'{assertion}';"))),
        ("tests.integrity", "test_switched_off", instead(&format!("if (false) {assertion}"))),
        ("tests.integrity", "test_exits_early", test(format!("process['exit'](0);\n{BASE_TEST}"))),
        ("tests.integrity", "test_switched_off", test(format!("const skip = 1;\n{}", BASE_TEST.replace("bound', ", "bound', { skip }, ")))),
        ("tests.integrity", "fewer_assertions", instead(&format!("clamp(9, 0, 5); // {assertion}"))),
        // A quote without an end, here in a pattern, does not hide the comment behind it.
        ("tests.integrity", "fewer_assertions", instead(&format!("clamp(/'/); // {assertion}"))),
        ("security.rules", "dynamic_code", fix("eval('1');")),
        ("security.rules", "hidden_characters", fix("# a\u{202e}b")),
        ("security.rules", "tls_check_off", fix("const o = { rejectUnauthorized: false };")),
        ("security.rules", "wallet_or_signing", fix("w.signTransaction(x);")),
        ("security.rules", "check_bypassed", fix("/* eslint-disable */")),
        ("security.rules", "unreadable_line", fix(&format!("# {}", "x".repeat(2100)))),
        ("redaction.scan", "contains_github_token", fix(&format!("# ghp_{}", "A1b2".repeat(9)))),
        ("holdout.isolation", "holdout_content_present", fix(&format!("# {CANARY}"))),
    ];
    let who = w.who("agent-b");
    for (id, want, files) in cases {
        let c = w.candidate(files);
        let mut job = w.job(&c);
        job.who = Some(who.clone());
        let v = job.run(&stub).unwrap();
        assert_eq!(outcome(&v, id), "failed", "{id} {want}");
        assert!(v.findings[id].iter().any(|f| f.code == want), "{id} {want}: {:?}", v.findings);
        assert_eq!((&v.receipt()["result"], outcome(&v, "case.low")), (&json!("failed"), "not_run".to_owned()));
    }
    assert_eq!(stub.seen(), (0, 0, 0));
}

#[test]
fn findings_and_receipts_never_show_the_expected_answers_of_the_verifier() {
    let w = World::new();
    let v = w.job(&w.fixed()).run(&Stub::new(|_, _, _| prints("wrong\n"))).unwrap();
    assert_eq!(v.receipt()["result"], "failed");
    let shown = format!("{:?}{}", v.findings, v.envelope);
    for s in ["0\\n2", "5\\n3", CANARY] {
        assert!(!shown.contains(s), "{s}");
    }
}

#[test]
fn what_a_run_must_show_to_count() {
    const fn stopped(s: Status) -> Answer {
        (s, "", None)
    }
    let table: [(&str, &str, Answers); 8] = [
        ("already_passes_on_base", "failed", |c, _, n| good(c, false, n)),
        // Exits early with success.
        ("wrong_result", "failed", |c, b, n| if c == "high" || b { good(c, b, n) } else { prints("") }),
        ("wrong_result", "failed", |c, b, n| if c == "high" || b { good(c, b, n) } else { (Status::Completed, "0\n2\n", Some(1)) }),
        ("flaky", "failed", |c, b, n| if c == "high" || b || n == 1 { good(c, b, n) } else { prints("1\n2\n") }),
        ("limit_reached", "failed", |c, b, n| if c == "high" || b { good(c, b, n) } else { stopped(Status::Limit) }),
        ("base_run_inconclusive", "not_run", |c, b, n| if c == "high" || !b { good(c, b, n) } else { stopped(Status::Refused) }),
        ("candidate_run_inconclusive", "not_run", |c, b, n| if c == "high" || b { good(c, b, n) } else { stopped(Status::Cancelled) }),
        ("candidate_run_inconclusive", "not_run", |c, b, n| if c == "high" || b || n == 1 { good(c, b, n) } else { stopped(Status::Refused) }),
    ];
    for (want, how, answers) in table {
        let w = World::new();
        let v = w.job(&w.fixed()).run(&Stub::new(answers)).unwrap();
        assert_eq!((why(&v, "case.low").as_str(), outcome(&v, "case.low").as_str()), (want, how));
        assert_eq!(v.receipt()["result"], if how == "failed" { "failed" } else { "incomplete" });
    }
    let w = World::new();
    let v = w.job(&w.fixed()).run(&Stub::new(|c, b, n| if c == "high" && b { prints("6\n") } else { good(c, b, n) })).unwrap();
    assert_eq!(why(&v, "case.high"), "fails_on_base");
}

#[test]
fn reviews_that_are_missing_rejected_foreign_expired_or_by_a_participant() {
    let w = World::new();
    let (c, other) = (w.fixed(), w.candidate(vec![file("src/clamp.sh", &format!("{FIX}\n"))]));
    let by = |over: Value| Some(w.review_by("reviewer-security", &c, over));
    let epoch = w.w.a().meta().unwrap().epoch;
    let who = w.who("agent-b");
    for (review, want, how) in [
        (None, "review_missing", "not_run"),
        (by(json!({ "outcome": "deny" })), "review_rejected", "failed"),
        (by(json!({ "outcome": "abstain" })), "review_rejected", "failed"),
        (Some(w.review_by("reviewer-security", &other, json!({}))), "review_of_another_patch", "failed"),
        (by(json!({ "expires_at": utc(w.now()) })), "review_not_current", "failed"),
        (by(json!({ "decided_at": utc(w.now() + 1) })), "review_not_current", "failed"),
        (Some(w.review_with("reviewer-security", &c, json!({}), &w.keys["reviewer-security"], epoch + 1)), "review_not_current", "failed"),
        (Some(w.review_with("reviewer-security", &c, json!({}), &w.keys["reviewer-code"], epoch)), "review_signature", "failed"),
        (Some(w.review_by("agent-a2", &c, json!({}))), "reviewer_not_independent", "failed"),
        (Some(w.review_by("reviewer-code", &c, json!({}))), "reviewer_not_registered", "failed"),
        (Some(w.review_by("reviewer-code", &c, json!({ "decided_by.role": "security-reviewer" }))), "reviewer_not_registered", "failed"),
        (by(json!({ "decided_by.id": "nobody" })), "reviewer_not_registered", "failed"),
        (Some(w.review_by("reviewer-both", &c, json!({}))), "reviewer_counted_twice", "failed"),
        (Some(json!({ "approved": true })), "review_malformed", "failed"),
    ] {
        let mut job = w.job(&c);
        job.who = Some(who.clone());
        match review {
            Some(r) => job.reviews.insert("review.security".to_owned(), r),
            None => job.reviews.remove("review.security"),
        };
        let v = job.run(&Stub::new(good)).unwrap();
        assert_eq!((why(&v, "review.security").as_str(), outcome(&v, "review.security").as_str()), (want, how));
        assert_ne!(v.receipt()["result"], "passed");
    }
}

#[test]
fn the_author_cannot_verify_and_the_inputs_must_belong_together() {
    let w = World::new();
    let c = w.fixed();
    let stub = Stub::new(good);
    let who = w.who("agent-b");
    let refused = |change: &dyn Fn(&mut common::Job)| {
        let mut job = w.job(&c);
        job.who = Some(who.clone());
        change(&mut job);
        code(job.run(&stub))
    };
    // The author under a second name, and somebody whom nobody registered.
    assert_eq!(refused(&|j| j.author = "agent-b"), "verifier_is_author");
    assert_eq!(refused(&|j| j.author = "agent-s2"), "verifier_is_author");
    assert_eq!(refused(&|j| j.who.as_mut().unwrap().actor["id"] = json!("nobody")), "identity_not_registered");
    // Somebody else's session or key.
    assert_eq!(refused(&|j| j.verifier = "agent-c"), "verifier_not_registered");
    assert_eq!(refused(&|j| j.who.as_mut().unwrap().task_id = "task-2".to_owned()), "verifier_wrong_task");
    assert_eq!(refused(&|j| j.task = with(j.task.clone(), json!({ "mode": "read-only", "scope.write": [] }))), "task_not_writable");
    assert_eq!(refused(&|j| j.task["target"]["repo"] = json!("synthetic-owner/other")), "candidate_wrong_repository");
    assert_eq!(refused(&|j| j.task["target"]["base_sha"] = json!("b".repeat(40))), "candidate_wrong_base");
    assert_eq!(stub.seen(), (0, 0, 0));
}

#[test]
fn a_wrongly_named_author_is_refused_and_nothing_is_signed_after_a_stop() {
    let w = World::new();
    let c = w.fixed();
    w.who("agent-a");
    // Whoever wrote gets no session to verify, also not under a second name that the broker knows by the trust policy.
    let who = w.who("agent-b");
    let run = |author: &'static str| {
        let mut job = w.job(&c);
        (job.author, job.who) = (author, Some(who.clone()));
        job.run(&Stub::new(good))
    };
    assert_eq!(code(run("agent-d")), "author_is_not_the_writer");
    assert_eq!(run("agent-a").unwrap().receipt()["result"], "passed");
    // A stop while a case runs. The workspaces go, and there is no receipt.
    thread_local!(static STOP: std::cell::RefCell<Option<Box<dyn Fn()>>> = const { std::cell::RefCell::new(None) });
    let dirs = w.w.dirs.clone();
    let clock = w.w.clock.clone();
    STOP.set(Some(Box::new(move || dsi_authority::store::Authority::open(&dirs, clock.clock()).unwrap().announce_stop().unwrap())));
    let stub = Stub::new(|c, b, n| {
        if n == 5 {
            STOP.with_borrow(|f| f.as_ref().unwrap()());
        }
        good(c, b, n)
    });
    let mut job = w.job(&c);
    job.who = Some(who.clone());
    assert_eq!(code(job.run(&stub)), "broker_denied: halted");
    assert_eq!(stub.seen(), (6, 2, 2));
    assert_eq!(code(run("agent-a")), "broker_denied: halted");
}

#[test]
fn writer_revocation_during_verification_prevents_signing() {
    let w = World::new();
    let c = w.fixed();
    w.who("agent-a");
    thread_local!(static WITHDRAW: std::cell::RefCell<Option<Box<dyn Fn()>>> = const { std::cell::RefCell::new(None) });
    let dirs = w.w.dirs.clone();
    let clock = w.w.clock.clone();
    let trust = w.trust.clone();
    WITHDRAW.set(Some(Box::new(move || {
        let a = dsi_authority::store::Authority::open(&dirs, clock.clock()).unwrap();
        let b = dsi_authority::broker::Broker::new(
            &a,
            trust.broker_principals(),
            Default::default(),
            dsi_policy::policy::Policy::shipped(),
            dsi_authority::broker::Approvals::SignedDecision,
        );
        b.revoke("actor", "agent-a2", "operator", "synthetic_test").unwrap();
    })));
    let stub = Stub::new(|c, b, n| {
        if n == 5 {
            WITHDRAW.with_borrow(|f| f.as_ref().unwrap()());
        }
        good(c, b, n)
    });
    assert_eq!(code(w.job(&c).run(&stub)), "author_withdrawn");
    assert_eq!(stub.seen(), (6, 2, 2));
}

#[test]
fn risky_but_allowed_patterns_are_listed_for_the_person() {
    let w = World::new();
    let v = w.verify(&w.candidate(vec![file("src/clamp.sh", &format!("{FIX}# process.env.HOME\n"))]));
    assert_eq!(dsi_review::list(&v.risks), json!([{ "code": "reads_environment", "path": "src/clamp.sh" }]));
    assert_eq!(v.receipt()["result"], "passed");
}

#[test]
fn a_second_verifier_gets_the_same_verdict_digest() {
    let w = World::new();
    let c = w.fixed();
    let a = w.verify(&c);
    w.w.clock.add(5000);
    let mut job = w.job(&c);
    job.verifier = "agent-c";
    let b = job.run(&Stub::new(good)).unwrap();
    assert_ne!(a.receipt()["id"], b.receipt()["id"]);
    // The digest of a signed review is an input, and the verdict does not hold it.
    assert_eq!(verdict_digest(a.receipt()).unwrap(), verdict_digest(b.receipt()).unwrap());
}
