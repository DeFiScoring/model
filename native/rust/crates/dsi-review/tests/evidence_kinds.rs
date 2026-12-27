//! Four kinds of evidence stay four kinds, and nobody reviews the own change.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::people::with;
use common::{CANARY, FIX, Stub, World, code, file, good, outcome, plan, prints, why};
use dsi_review::bundle::build_bundle;
use dsi_review::candidate::Candidate;
use dsi_review::evidence::{Evidence, KINDS, evidence_report, handoff};
use dsi_review::receipt::sign_receipt;
use dsi_review::submit::{submission_permission, submission_request};
use dsi_review::verify::{Reviews, Verdict};
use serde_json::{Value, json};

struct Set {
    w: World,
    c: Candidate,
    v: Verdict,
    reviews: Reviews,
}
impl Set {
    fn new() -> Self {
        let w = World::new();
        let c = w.fixed();
        let v = w.verify(&c);
        let reviews = w.reviews(&c);
        Self { w, c, v, reviews }
    }
    /// The same receipt from somebody else.
    fn by(&self, name: &str, over: Value) -> Value {
        let r = with(self.v.receipt().clone(), json!({ "verifier": common::actor(name) }));
        sign_receipt(with(r, over), &self.w.keys[name]).unwrap()
    }
    fn report(&self, receipts: &[Value], reviews: &Reviews) -> Value {
        let b = self.w.plain();
        let e = Evidence { candidate: &self.c, receipts, reviews, author: &common::actor("agent-a"), approval: None };
        let r = evidence_report(&e, &self.w.office(&b)).unwrap();
        for i in r["evidence"].as_array().unwrap() {
            assert!(KINDS.iter().any(|(k, _)| i["kind"] == *k));
        }
        r
    }
    fn own(&self) -> Value {
        self.report(std::slice::from_ref(&self.v.envelope), &self.reviews)
    }
}
fn kinds(r: &Value) -> Vec<Value> {
    r["evidence"].as_array().unwrap().iter().map(|i| json!([i["kind"], i["counts"], i["code"]])).collect()
}
fn lacks(r: &Value, what: &str) -> bool {
    r["missing"].as_array().unwrap().contains(&json!(what))
}

#[test]
fn each_kind_is_named_and_what_is_missing_stays_missing() {
    let s = Set::new();
    let one = s.own();
    assert_eq!(kinds(&one), [json!(["automated-test", true, null]), json!(["human-review", true, null]), json!(["human-review", true, null])]);
    assert_eq!((&one["missing"], &one["reproduced"], &one["qualified"]), (&json!(["human-approval", "second-verifier"]), &json!(false), &json!(false)));
    let e = &s.v.envelope;
    assert_eq!(s.report(&[e.clone(), e.clone()], &s.reviews)["reproduced"], false, "the same verifier twice is one opinion");
    let both = [e.clone(), s.by("agent-c", json!({}))];
    let two = s.report(&both, &s.reviews);
    assert_eq!((&two["reproduced"], &two["missing"]), (&json!(true), &json!(["human-approval"])));

    // An approval counts when the ledger knows it for this patch, and as long as it stands.
    let b = s.w.plain();
    let l = s.w.w.ledger();
    let who = s.w.who("agent-s");
    let draft = build_bundle(&s.w.parts(&s.c, &s.v), &s.w.office(&b)).unwrap();
    let p = submission_permission(&draft, &who, &common::people::all_tools()["pr-submitter"], "submit.one", s.w.now()).unwrap();
    let request = submission_request(&draft, &s.w.parts(&s.c, &s.v), &p, 18).unwrap();
    let missing = |r: &dsi_policy::decision::Request| {
        let e = Evidence { candidate: &s.c, receipts: &both, reviews: &s.reviews, author: &common::actor("agent-a"), approval: Some((&l, r)) };
        let r = evidence_report(&e, &s.w.office(&b)).unwrap();
        assert_eq!(r["qualified"], false, "complete is still not qualified");
        lacks(&r, "human-approval")
    };
    assert!(missing(&request), "nobody signed it");
    let mut effect = common::people::act(|_| Ok(json!({})));
    assert_eq!(common::people::say(&l.run(&s.w.w.approve(&request), Some(&request), &mut effect)), "done");
    assert!(!missing(&request));
    for other in [
        dsi_policy::decision::Request { patch_digest: Some("b".repeat(64)), ..request.clone() },
        dsi_policy::decision::Request { operation: "knowledge_admit".to_owned(), ..request.clone() },
        dsi_policy::decision::Request { task_id: "task-2".to_owned(), ..request.clone() },
    ] {
        assert!(missing(&other));
    }
    s.w.w.revoke("actor", "owner-1");
    assert!(missing(&request));
}

#[test]
fn a_model_review_is_only_independent_when_somebody_else_signed_it() {
    let s = Set::new();
    let see = |review: Value| {
        let mut l = s.reviews.clone();
        l.insert("review.security".to_owned(), review);
        let r = s.report(std::slice::from_ref(&s.v.envelope), &l);
        (kinds(&r)[2].clone(), lacks(&r, "review.security"))
    };
    let by = |name: &str, over: Value| s.w.review_by(name, &s.c, over);
    assert_eq!(see(by("model-security", json!({}))), (json!(["independent-agent-review", true, null]), false));
    assert_eq!(see(by("agent-a2", json!({}))), (json!(["model-review", false, "reviewer_not_independent"]), true), "the author under a second name");
    assert_eq!(see(json!({ "text": "Looks good to me" })), (json!(["model-review", false, "review_malformed"]), true));
    let foreign = s.w.review_with("model-security", &s.c, json!({}), &s.w.keys["agent-c"], s.w.w.a().meta().unwrap().epoch);
    assert_eq!(see(foreign), (json!(["model-review", false, "review_signature"]), true));
    // A valid objection keeps its kind.
    assert_eq!(see(by("reviewer-security", json!({ "outcome": "deny" }))), (json!(["human-review", false, "review_rejected"]), true));
    let only = Reviews::from([("review.security".to_owned(), by("model-security", json!({})))]);
    let r = s.report(std::slice::from_ref(&s.v.envelope), &only);
    assert_eq!(r["missing"], json!(["human-approval", "human-review", "review.code", "second-verifier"]), "agents do not replace a person");
}

#[test]
fn receipts_of_the_author_for_other_bytes_or_without_a_pass_do_not_count() {
    let s = Set::new();
    let w = &s.w;
    let other = w.verify(&w.candidate(vec![file("src/clamp.sh", &format!("{FIX}#\n"))]));
    let failed = w.job(&s.c).run(&Stub::new(|_, _, _| prints("x\n"))).unwrap();
    let own = s.by("agent-a3", json!({}));
    for (e, want) in [
        (own.clone(), "verifier_is_author"),
        (other.envelope, "receipt_for_another_patch"),
        (failed.envelope, "verification_failed"),
        (with(s.v.envelope.clone(), json!({ "signature": own["signature"] })), "receipt_signature"),
        (s.by("agent-c", json!({ "author": common::actor("agent-d") })), "receipt_names_another_author"),
    ] {
        let r = s.report(&[e], &s.reviews);
        assert_eq!((&r["evidence"][0]["code"], &r["verdict_digest"], lacks(&r, "automated-test")), (&json!(want), &json!(null), true));
    }
    let fewer: Vec<Value> = s.v.receipt()["checks"].as_array().unwrap()[1..].to_vec();
    let split = s.by("agent-c", json!({ "checks": fewer, "counts.passed": fewer.len() }));
    let r = s.report(&[s.v.envelope.clone(), split], &s.reviews);
    assert!(r["reproduced"] == false && lacks(&r, "second-verifier") && lacks(&r, "verifiers-disagree"), "{r}");
}

#[test]
fn a_verifier_does_not_also_review() {
    let s = Set::new();
    let mut l = s.reviews.clone();
    l.insert("review.code".to_owned(), s.w.review_by("agent-b", &s.c, json!({})));
    let r = s.report(std::slice::from_ref(&s.v.envelope), &l);
    assert_eq!(r["evidence"][1]["code"], "reviewer_not_independent");
    let mut job = s.w.job(&s.c);
    job.reviews = l.clone();
    assert_eq!(why(&job.run(&Stub::new(good)).unwrap(), "review.code"), "reviewer_not_independent");
    // Also not when the second verifier reviews for the first.
    let main = s.by("agent-c", json!({}));
    let r = s.report(&[main, s.v.envelope.clone()], &l);
    assert_eq!(r["evidence"][2]["code"], "reviewer_counted_twice");
}

#[test]
fn one_key_cannot_belong_to_two_names() {
    let w = World::new();
    let mut p = w.w.policy.clone();
    p["issuers"]["issuer-reviewer-security"]["keys"][0]["public_key"] = p["issuers"]["issuer-reviewer-code"]["keys"][0]["public_key"].clone();
    assert!(dsi_policy::trust::Trust::from_value(&p).is_err());
}

#[test]
fn a_handoff_holds_digests_and_the_revision_but_never_the_plan() {
    let s = Set::new();
    let x = handoff(&s.own(), &s.w.task, &plan(), &"7".repeat(64)).unwrap();
    assert_eq!(
        (&x["base_sha"], &x["inputs"]["plan"], &x["qualified"]),
        (&json!(s.w.repo.shas[0]), &json!(dsi_contracts::digest(&plan()).unwrap()), &json!(false))
    );
    let text = x.to_string();
    for secret in [CANARY, "clamp", "5\\n3"] {
        assert!(!text.contains(secret), "{secret}");
    }
    assert_eq!(code(handoff(&s.own(), &with(s.w.task.clone(), json!({ "target.base_sha": "b".repeat(40) })), &plan(), "")), "handoff_does_not_match");
}

#[test]
fn whoever_was_withdrawn_no_longer_counts_in_the_verdict_the_report_and_the_bundle() {
    let s = Set::new();
    let b = s.w.plain();
    let who = s.w.who("agent-b");
    let gone = |id: &str| b.revoke("actor", id, "owner-1", "left").unwrap();
    let again = || {
        let mut job = s.w.job(&s.c);
        job.who = Some(who.clone());
        job.run(&Stub::new(good))
    };
    let blockers = || build_bundle(&s.w.parts(&s.c, &s.v), &s.w.office(&b)).unwrap().blockers;
    // Another name of the same person is enough.
    gone("reviewer-both");
    let v = again().unwrap();
    assert_eq!((outcome(&v, "review.code").as_str(), why(&v, "review.code").as_str()), ("failed", "identity_withdrawn"));
    assert_eq!(kinds(&s.own())[1], json!(["model-review", false, "identity_withdrawn"]));
    assert!(blockers().is_empty());
    gone("agent-b");
    assert_eq!(kinds(&s.own())[0], json!(["automated-test", false, "identity_withdrawn"]));
    assert_eq!(blockers(), ["identity_withdrawn"]);
    assert_eq!(code(again()), "verifier_withdrawn");
}

#[test]
fn a_stolen_key_no_longer_counts_whoever_holds_the_name() {
    let s = Set::new();
    let b = s.w.plain();
    let who = s.w.who("agent-b");
    let steal = |name: &str| b.revoke("signing-key", &format!("key-{name}"), "owner-1", "stolen").unwrap();
    let again = || {
        let mut job = s.w.job(&s.c);
        job.who = Some(who.clone());
        job.run(&Stub::new(good))
    };
    steal("reviewer-code");
    assert_eq!(why(&again().unwrap(), "review.code"), "key_withdrawn");
    assert_eq!(kinds(&s.own())[1][2], "key_withdrawn");
    steal("agent-b");
    assert_eq!(kinds(&s.own())[0][2], "identity_withdrawn");
    assert_eq!(build_bundle(&s.w.parts(&s.c, &s.v), &s.w.office(&b)).unwrap().blockers, ["identity_withdrawn"]);
    assert_eq!(code(again()), "verifier_withdrawn");
}
