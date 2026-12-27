//! From a verified candidate to one draft at the mock.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::people::{REPO, T0, all_tools, say, with};
use common::{FIX, Stub, World, code, file, good};
use dsi_authority::broker::{Broker, request_binding};
use dsi_contracts::digest;
use dsi_isolation::leased::Who;
use dsi_isolation::runner::Status;
use dsi_policy::approval::sign_decision;
use dsi_policy::policy::Policy;
use dsi_review::Finding;
use dsi_review::bundle::{Bundle, Parts, RECEIPT_MAX_AGE_MS, build_bundle};
use dsi_review::receipt::sign_receipt;
use dsi_review::submit::{Fault, MockGitHub, Pull, Submission, Submitted, submission_permission, submission_request, submit_bundle, submit_draft};
use serde_json::{Value, json};
use std::cell::Cell;

struct Ready {
    w: World,
    parts: Parts,
    who: Who,
    n: Cell<u32>,
}
#[derive(Clone)]
struct Signed {
    permission: Value,
    approval: Value,
}
impl Ready {
    fn new() -> Self {
        let w = World::new();
        let c = w.fixed();
        let parts = w.parts(&c, &w.verify(&c));
        let who = w.who("agent-s");
        Self { w, parts, who, n: Cell::new(0) }
    }
    fn github(&self) -> MockGitHub {
        let heads = [REPO, "synthetic-owner/other"].map(|r| ((r.to_owned(), "main".to_owned()), self.w.repo.shas[0].clone()));
        MockGitHub::new(heads.into())
    }
    fn bundle_of(&self, p: &Parts) -> Bundle {
        let b = self.w.plain();
        build_bundle(p, &self.w.office(&b)).unwrap()
    }
    fn bundle(&self) -> Bundle {
        self.bundle_of(&self.parts)
    }
    fn signed(&self) -> Signed {
        self.n.set(self.n.get() + 1);
        let n = self.n.get();
        let p = submission_permission(&self.bundle(), &self.who, &all_tools()["pr-submitter"], &format!("submit.n{n}"), self.w.now()).unwrap();
        let t = self.w.now();
        let d = json!({
            "schema": "dsi.decision.v1", "id": format!("approval.n{n}"), "kind": "human-approval", "subject": { "kind": "permission", "digest": request_binding(&p).unwrap() },
            "outcome": "allow", "reason": "reviewed", "decided_by": { "id": "owner-1", "role": "human-owner", "kind": "human" }, "policy_digest": Policy::shipped().digest,
            "evidence_ids": [], "decided_at": common::people::utc(t), "expires_at": common::people::utc(t + 600_000),
        });
        let approval = sign_decision(d, self.w.w.a().meta().unwrap().epoch, &self.w.w.keys["people"]).unwrap();
        Signed { permission: with(p, json!({ "approval_digest": digest(&approval).unwrap() })), approval }
    }
    fn send(&self, s: &Signed, github: &mut MockGitHub) -> dsi_contracts::error::Result<Submitted> {
        self.send_parts(s, &self.parts, &self.bundle().digest, github)
    }
    fn send_parts(&self, s: &Signed, parts: &Parts, bundle_digest: &str, github: &mut MockGitHub) -> dsi_contracts::error::Result<Submitted> {
        let b = self.w.plain();
        let x = Submission { parts, bundle_digest, permission: &s.permission, session: &self.who.session, approval: &s.approval };
        submit_draft(&x, &b, &self.w.office(&b), github)
    }
}

#[test]
fn a_verified_candidate_becomes_one_deterministic_ready_draft() {
    let r = Ready::new();
    let b = r.bundle();
    assert_eq!((b.ready(), &b.blockers, &b.content["draft"]), (true, &vec![], &json!(true)));
    assert_eq!(b.digest, r.bundle().digest);
    for s in
        ["## Change", "## Reproduction", "## Evidence", "## Open risks", "## Rollback", r.parts.candidate.digest(), &r.w.repo.shas[0], "It approves nothing"]
    {
        assert!(b.text("body").contains(s), "{s}");
    }
    let loud = Parts { rationale: "Thanks @octocat. Fixes #12. <!-- hidden --> closes synthetic-owner/x#3\n# Big".to_owned(), ..r.parts.clone() };
    let body = r.bundle_of(&loud).text("body").to_owned();
    assert!(body.contains("Thanks @ octocat. Fixes issue #12. &lt;!-- hidden --> closes issue synthetic-owner/x#3\n\\# Big"), "{body}");
    let plain = r.w.plain();
    let refused = |p: Parts| code(build_bundle(&p, &r.w.office(&plain)));
    assert_eq!(refused(Parts { rationale: format!("key ghp_{}", "A1b2".repeat(9)), ..r.parts.clone() }), "bundle_text_sensitive: rationale");
    for title in ["a\u{202e}b", "a\nb", " ", &"x".repeat(121)] {
        assert_eq!(refused(Parts { title: title.to_owned(), ..r.parts.clone() }), "bundle_text_invalid: title");
    }
    for base_branch in ["../x", "", "a b"] {
        assert_eq!(refused(Parts { base_branch: base_branch.to_owned(), ..r.parts.clone() }), "bundle_target_invalid");
    }
}

#[test]
fn incomplete_failed_foreign_or_old_evidence_is_never_ready() {
    let r = Ready::new();
    let (w, c) = (&r.w, &r.parts.candidate);
    let p = || r.parts.clone();
    let blocked = |p: Parts| {
        let b = r.bundle_of(&p);
        assert!(!b.ready());
        b.blockers
    };
    let with_reviews = |change: &dyn Fn(&mut dsi_review::verify::Reviews)| {
        let mut job = w.job(c);
        change(&mut job.reviews);
        job.run(&Stub::new(good)).unwrap().envelope
    };
    let missing = with_reviews(&|l| l.clear());
    assert_eq!(blocked(Parts { envelope: missing, ..p() }), ["check_review_code", "check_review_security", "checks_not_all_passed", "verification_incomplete"]);
    let rejected = with_reviews(&|l| {
        l.insert("review.security".to_owned(), w.review_by("reviewer-security", c, json!({ "outcome": "deny" })));
    });
    assert!(blocked(Parts { envelope: rejected, ..p() }).contains(&"verification_failed".to_owned()));
    let has = |p: Parts, want: &str| assert!(blocked(p).contains(&want.to_owned()), "{want}");
    has(Parts { candidate: w.candidate(vec![file("src/clamp.sh", &format!("{FIX} "))]), ..p() }, "receipt_for_another_patch");
    has(Parts { task: with(w.task.clone(), json!({ "goal": "Something else" })), ..p() }, "receipt_for_another_task");
    has(Parts { repo: "synthetic-owner/other".to_owned(), ..p() }, "wrong_repository");
    assert_eq!(blocked(Parts { risks: vec![Finding { code: "x".into(), path: Some("y".to_owned()) }], ..p() }), ["risks_do_not_match_receipt"]);
    assert_eq!(blocked(Parts { envelope: Value::Null, ..p() }), ["receipt_malformed"]);
    let receipt = &r.parts.envelope["receipt"];
    assert_eq!(blocked(Parts { envelope: sign_receipt(receipt.clone(), &w.keys["agent-c"]).unwrap(), ..p() }), ["receipt_signature"]);
    // A registered verifier that signs a receipt without the required checks.
    let checks: Vec<&Value> =
        receipt["checks"].as_array().unwrap().iter().filter(|x| x["id"] != "security.rules" && !x["id"].as_str().unwrap().starts_with("case.")).collect();
    let thin = with(receipt.clone(), json!({ "checks": checks, "counts.passed": checks.len() }));
    assert_eq!(blocked(Parts { envelope: sign_receipt(thin, &w.keys["agent-b"]).unwrap(), ..p() }), ["check_security_rules", "no_regression_case"]);
    // The author signs under a second name.
    let own = with(receipt.clone(), json!({ "verifier": common::actor("agent-a3") }));
    assert_eq!(blocked(Parts { envelope: sign_receipt(own, &w.keys["agent-a3"]).unwrap(), ..p() }), ["not_independent"]);
    w.w.clock.set(T0 + RECEIPT_MAX_AGE_MS + 1);
    assert_eq!(blocked(p()), ["receipt_not_current"]);
}

#[test]
fn a_required_case_that_did_not_run_keeps_the_bundle_from_being_ready() {
    let r = Ready::new();
    let v = r.w.job(&r.parts.candidate).run(&Stub::new(|_, _, _| (Status::Refused, "", None))).unwrap();
    assert_eq!(r.bundle_of(&r.w.parts(&r.parts.candidate, &v)).blockers, ["checks_not_all_passed", "verification_incomplete"]);
}

#[test]
fn one_approval_one_draft_and_no_second_call() {
    let r = Ready::new();
    let (s, mut g) = (r.signed(), r.github());
    assert_eq!(r.send(&s, &mut g).unwrap(), Submitted::New(1));
    assert_eq!(g.calls, ["find_by_head", "branch_head", "create_draft"]);
    assert_eq!(g.pulls[0].content["draft"], true);
    assert_eq!(r.send(&s, &mut g).unwrap(), Submitted::Already(1));
    assert_eq!(g.pulls.len(), 1);
    // Even if the draft disappears, the approval is spent.
    g.pulls.clear();
    assert_eq!(code(r.send(&s, &mut g)), "broker_denied: approval_reused");
}

#[test]
fn nothing_is_sent_when_anything_changed() {
    let r = Ready::new();
    let (s, mut g) = (r.signed(), r.github());
    let mine = r.bundle().digest;
    assert_eq!(code(r.send_parts(&s, &r.parts, &"0".repeat(64), &mut g)), "bundle_changed");
    let titled = Parts { title: "Another title".to_owned(), ..r.parts.clone() };
    assert_eq!(code(r.send_parts(&s, &titled, &mine, &mut g)), "bundle_changed");
    let altered = Parts { candidate: r.w.candidate(vec![file("src/clamp.sh", &format!("{FIX} "))]), ..r.parts.clone() };
    assert!(code(r.send_parts(&s, &altered, &r.bundle_of(&altered).digest, &mut g)).starts_with("bundle_not_ready"));
    let mut send = |over: Value| {
        let x = with(json!({ "permission": s.permission, "approval": s.approval }), over);
        code(r.send(&Signed { permission: x["permission"].clone(), approval: x["approval"].clone() }, &mut g))
    };
    assert_eq!(send(json!({ "permission.inputs": [{ "digest": "1".repeat(64), "classification": "public", "bytes": 1 }] })), "permission_for_another_bundle");
    assert_eq!(send(json!({ "approval": null })), "broker_denied: approval_required");
    assert_eq!(send(json!({ "permission.max_bytes": 900_000 })), "broker_denied: approval_mismatch");
    // The writer and the verifier, by name and under a second name, and somebody unknown.
    for name in ["agent-a", "agent-b", "agent-s2", "agent-s3"] {
        assert_eq!(send(json!({ "permission.actor": common::actor(name) })), "submitter_not_independent");
    }
    assert_eq!(send(json!({ "permission.actor.id": "nobody" })), "identity_not_registered");
    r.w.w.clock.add(700_000);
    assert!(code(r.send(&s, &mut g)).starts_with("broker_denied"));
    g.heads.insert((REPO.to_owned(), "main".to_owned()), "d".repeat(40));
    assert_eq!(code(r.send(&r.signed(), &mut g)), "base_moved");
    assert!(!g.calls.contains(&"create_draft"));
}

#[test]
fn a_refusal_before_sending_keeps_the_approval_usable() {
    let r = Ready::new();
    let (s, mut g) = (r.signed(), r.github());
    let main = (REPO.to_owned(), "main".to_owned());
    let sha = g.heads.insert(main.clone(), "d".repeat(40)).unwrap();
    assert_eq!(code(r.send(&s, &mut g)), "base_moved");
    g.heads.insert(main, sha);
    g.fail("branch_head", 0, Fault::Reject);
    assert_eq!(code(r.send(&s, &mut g)), "transport_unavailable");
    assert_eq!(r.send(&s, &mut g).unwrap(), Submitted::New(1));
}

#[test]
fn a_lost_reply_is_reconciled_and_a_failure_needs_a_new_approval() {
    let a = Ready::new();
    let mut g = a.github();
    g.fail("create_draft", 0, Fault::LostReply);
    assert_eq!(a.send(&a.signed(), &mut g).unwrap(), Submitted::Reconciled(1));
    assert_eq!(g.pulls.len(), 1);

    let b = Ready::new();
    let (s, mut g) = (b.signed(), b.github());
    g.fail("create_draft", 0, Fault::Reject);
    assert_eq!(code(b.send(&s, &mut g)), "submission_failed");
    assert_eq!(code(b.send(&s, &mut g)), "broker_denied: approval_reused");
    assert_eq!(b.send(&b.signed(), &mut g).unwrap(), Submitted::New(1));

    let c = Ready::new();
    let mut g = c.github();
    g.fail("create_draft", 0, Fault::LostReply);
    g.fail("find_by_head", 1, Fault::Reject);
    assert_eq!(code(c.send(&c.signed(), &mut g)), "submission_outcome_unknown");
    assert_eq!(g.calls.iter().filter(|x| **x == "create_draft").count(), 1);
}

#[test]
fn a_branch_with_other_content_is_never_adopted() {
    let r = Ready::new();
    let mut g = r.github();
    let b = r.bundle();
    g.pulls.push(Pull { number: 9, content: b.content.clone(), bundle_digest: b.digest, files: vec![] });
    assert_eq!(code(r.send(&r.signed(), &mut g)), "head_branch_in_use");
}

#[test]
fn a_halt_stops_a_submission_that_a_person_already_approved() {
    let r = Ready::new();
    let (s, mut g) = (r.signed(), r.github());
    r.w.plain().halt("owner-1", "drill").unwrap();
    assert_eq!(code(r.send(&s, &mut g)), "broker_denied: halted");
    assert!(g.pulls.is_empty());
}

#[test]
fn through_the_ledger_one_envelope_covers_both_and_a_repeated_delivery_finds_the_record() {
    let r = Ready::new();
    let w = &r.w.w;
    let l = w.ledger();
    let broker: Broker = w.broker(&l);
    let office = r.w.office(&broker);
    let b = build_bundle(&r.parts, &office).unwrap();
    let p = submission_permission(&b, &r.who, &all_tools()["pr-submitter"], "submit.one", r.w.now()).unwrap();
    let request = submission_request(&b, &r.parts, &p, 18).unwrap();
    let approval = w.approve(&request);
    let permission = with(p, json!({ "approval_digest": digest(&approval).unwrap() }));
    let mut g = r.github();
    let mut send = |approval: &Value, fault: Option<Fault>| {
        if let Some(f) = fault {
            g.fail("create_draft", 0, f);
        }
        let x = Submission { parts: &r.parts, bundle_digest: &b.digest, permission: &permission, session: &r.who.session, approval };
        let out = say(&submit_bundle(&l, 18, &x, &broker, &office, &mut g).unwrap());
        (out, g.pulls.len())
    };
    // Signed by a model, and without a signature.
    let model = w.sign(&request, common::people::model());
    assert!(send(&model, None).0.starts_with("refused:"));
    assert!(send(&json!({}), None).0.starts_with("refused:"));
    assert_eq!(send(&approval, Some(Fault::LostReply)), ("done".to_owned(), 1));
    assert_eq!(send(&approval, None), ("already_done".to_owned(), 1));
}
