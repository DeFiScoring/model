//! Ports of `test/authority/ledger.test.mjs`, the ledger part of
//! `hostile.test.mjs` and `paths.test.mjs`, and the authority side of
//! `services.test.mjs` and `programme.test.mjs`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
mod common;
use common::*;
use dsi_authority::broker::{Approvals, Broker, Opening, request_binding};
use dsi_authority::fault::error;
use dsi_authority::ledger::{Begun, Ledger, Ran, State};
use dsi_authority::store::{Authority, Dirs, NORMAL};
use dsi_contracts::digest;
use dsi_policy::decision::Request;
use dsi_policy::policy::LIFECYCLE_OPERATIONS;
use dsi_policy::policy::Policy;
use dsi_policy::signing::{base64, base64_exact};
use dsi_policy::trust::{OPERATIONS, Trust};
use serde_json::{Value, json};
use std::cell::Cell;

fn target() -> Target {
    Target::default()
}
fn lost() -> Target {
    Target { fail_after: true, silent: true, ..Target::default() }
}
fn code<T>(r: Result<T, dsi_authority::ledger::Refused>) -> &'static str {
    r.map_or_else(|e| e.code, |_| "done")
}
fn key(r: &Request) -> String {
    r.operation_key()
}

#[test]
fn one_decision_has_one_effect_and_a_second_approval_does_not_repeat_it() {
    let w = W::new();
    let (r, mut x) = (request(), target());
    let e = w.approve(&r);
    let first = w.ledger().run(&e, Some(&r), &mut x);
    assert!(matches!(&first, Ran::Ended { state: State::Done, assurance: "human-approval", .. }), "{first:?}");
    assert_eq!(w.run(&e, &r, &mut x), "already_done");
    assert_eq!(w.run(&w.sign(&r, by("owner-2")), &r, &mut x), "already_done");
    assert_eq!(x.effects, [key(&r)]);
    assert_eq!(w.ledger().outcome(&key(&r)).unwrap(), Some((State::Done, 1)));
    // The same decision ID on other work, although it was signed.
    let other = request_on("other");
    let again = w.sign(&other, By { d: json!({ "id": decision_id(&e) }), ..By::default() });
    assert_eq!(w.run(&again, &other, &mut x), "refused:decision_used");
    assert_eq!(x.effects.len(), 1);
}

#[test]
fn changed_input_expiry_and_withdrawn_people_stop_it_before_the_effect() {
    let w = W::new();
    let (r, mut x) = (request(), target());
    let e = w.approve(&r);
    assert_eq!(w.run(&e, &request_on("changed"), &mut x), "refused:input_changed");
    assert_eq!(w.run(&e, &Request { revision: "b".repeat(40), ..r.clone() }, &mut x), "refused:revision_changed");
    w.clock.add(600_000);
    assert_eq!(w.run(&e, &r, &mut x), "refused:decision_expired");
    // Turning the clock back does not bring it back. A small step is tolerated, but time stands still.
    w.clock.add(-1000);
    assert_eq!(w.run(&e, &r, &mut x), "refused:decision_expired");
    w.clock.add(-10_000);
    assert_eq!(w.run(&e, &r, &mut x), "refused:clock_invalid");
    w.clock.add(60_000);
    let e = w.approve(&r);
    w.revoke("approval", &decision_id(&e));
    assert_eq!(w.run(&e, &r, &mut x), "refused:decision_revoked");
    let e = w.approve(&r);
    w.revoke("actor", "owner-1");
    assert_eq!(w.run(&e, &r, &mut x), "refused:reviewer_withdrawn");
    let e = w.sign(&r, by("owner-2"));
    w.revoke("actor", "host-1");
    assert_eq!(w.run(&e, &r, &mut x), "refused:actor_withdrawn");
    assert!(x.effects.is_empty());
}

#[test]
fn a_writer_that_the_broker_knows_cannot_approve_whatever_the_caller_declares() {
    let w = W::new();
    let r = Request { task_id: "task.duty".into(), ..request() };
    w.edit("INSERT INTO duties VALUES ('task.duty', 'writer-human', 'write')");
    let e = w.sign(&r, by("owner-2"));
    assert_eq!(w.ledger().verify(&e, Some(&r)).err(), Some("reviewer_is_author"));
    assert_eq!(w.run(&e, &r, &mut target()), "refused:reviewer_is_author");
    assert_eq!(w.run(&w.approve(&r), &r, &mut target()), "done");
}

#[test]
fn withdrawal_and_halt_during_execution() {
    type Stop = fn(&W);
    let cases: [(Stop, &str); 5] = [
        (|w| w.revoke("actor", "owner-1"), "reviewer_withdrawn"),
        (|w| w.revoke("signing-key", "key-people"), "key_withdrawn"),
        (|w| w.revoke("actor", "host-1"), "actor_withdrawn"),
        (W::halt, "halted"),
        (|w| w.clock.add(MINUTE), "operation_deadline"),
    ];
    for (stop, why) in cases {
        let (w, r) = (W::new(), request());
        let effects = Cell::new(0);
        // The operation asks once more right before the point of no return.
        let mut x = act(|a| {
            stop(&w);
            a.check()?;
            effects.set(effects.get() + 1);
            Ok(json!(1))
        });
        x.found = State::NotDone;
        assert_eq!((w.run(&w.approve(&r), &r, &mut x), effects.get()), (format!("not_done:{why}"), 0));
        // Stopped too late: the record still tells the truth, also after a halt.
        let w = W::new();
        let mut late = act(|_| {
            stop(&w);
            Ok(json!(1))
        });
        assert_eq!(w.run(&w.approve(&r), &r, &mut late), "done", "{why}");
        let w = W::new();
        let l = w.ledger();
        let t = ticket(&l, &w.approve(&r), &r);
        stop(&w);
        assert_eq!(l.check(&t).unwrap().code, why);
    }
}

#[test]
fn ambiguous_completion_stays_unknown_until_somebody_finds_out() {
    let w = W::new();
    let (r, mut x) = (request(), lost());
    assert_eq!(w.run(&w.approve(&r), &r, &mut x), "unknown:synthetic_failure");
    assert_eq!(w.run(&w.approve(&r), &r, &mut x), "unknown", "a new approval does not run it again");
    let l = w.ledger();
    assert_eq!(l.reconcile(&key(&r), State::Unknown, "op").unwrap(), Some(State::Unknown), "nobody found out");
    assert_eq!(l.reconcile(&key(&r), State::Done, "op").unwrap(), Some(State::Done));
    assert_eq!(l.reconcile(&"0".repeat(64), State::Done, "op").unwrap_err().code, "operation_unknown");
    assert_eq!(w.run(&w.approve(&r), &r, &mut x), "already_done");
    assert_eq!(x.effects.len(), 1);
}

#[test]
fn a_known_failure_needs_a_new_decision_and_not_the_old_one() {
    let w = W::new();
    let (r, mut x, mut y) = (request(), Target { fail_before: true, ..target() }, target());
    let e = w.approve(&r);
    assert_eq!(w.run(&e, &r, &mut x), "not_done:synthetic_failure");
    assert_eq!(w.run(&e, &r, &mut y), "refused:decision_used");
    assert_eq!(w.run(&w.approve(&r), &r, &mut y), "done");
    assert_eq!((x.effects.len(), y.effects.len(), w.ledger().outcome(&key(&r)).unwrap()), (0, 1, Some((State::Done, 2))));
}

#[test]
fn a_person_states_the_outcome_of_an_operation_that_cannot_be_probed() {
    let w = W::new();
    let (r, c, l) = (request(), context("task.recovery"), w.ledger());
    w.run(&w.approve(&r), &r, &mut lost());
    let k = key(&r);
    let sign = |k: &str, s, b| w.sign(&l.resolution(k, s, &c).unwrap(), b);
    let me = By::default;
    assert_eq!(code(l.resolve(&k, State::Done, &sign(&k, State::NotDone, me()), &c)), "input_changed");
    assert_eq!(code(l.resolve(&k, State::Done, &Value::Null, &c)), "decision_required");
    assert_eq!(l.resolve(&k, State::Done, &sign(&k, State::Done, me()), &c), Ok(State::Done));
    assert_eq!(code(l.resolve(&k, State::NotDone, &sign(&k, State::NotDone, me()), &c)), "operation_not_open");
    assert_eq!(l.report().unwrap()["open"], json!([]));
    // Whoever ran it does not certify how it ended.
    let own = Request { actor: "owner-2".into(), ..request_on("own") };
    w.run(&w.approve(&own), &own, &mut lost());
    let k = key(&own);
    assert_eq!(code(l.resolve(&k, State::Done, &sign(&k, State::Done, by("owner-2")), &c)), "reviewer_is_author");
    assert_eq!(l.resolve(&k, State::Done, &sign(&k, State::Done, me()), &c), Ok(State::Done));
    // While the executor may still act, nobody can say that it did not.
    let r = request_on("two");
    let k = key(&r);
    ticket(&l, &w.approve(&r), &r);
    assert_eq!(code(l.resolve(&k, State::NotDone, &sign(&k, State::NotDone, me()), &c)), "operation_still_running");
    assert_eq!(l.reconcile(&k, State::NotDone, "op").unwrap(), None);
    w.clock.add(MINUTE);
    assert_eq!(l.reconcile(&k, State::NotDone, "op").unwrap(), Some(State::NotDone));
}

#[test]
fn a_statement_about_one_attempt_says_nothing_about_the_next() {
    let w = W::new();
    let (r, c, l) = (request(), context("task.recovery"), w.ledger());
    let k = key(&r);
    let one = ticket(&l, &w.approve(&r), &r);
    let long = By { d: json!({ "expires_at": utc(w.clock.t() + HOUR) }), ..By::default() };
    let early = w.sign(&l.resolution(&k, State::NotDone, &c).unwrap(), long);
    l.finish(&one, State::NotDone, None, None).unwrap();
    ticket(&l, &w.approve(&r), &r);
    w.clock.add(61_000);
    assert_eq!(code(l.resolve(&k, State::NotDone, &early, &c)), "input_changed", "signed about the first attempt");
    assert_eq!(start(&l, &w.approve(&r), &r), "in_progress", "so there is no third effect");
    // The same words about the next attempt are a new statement and work.
    let say = || l.resolve(&k, State::NotDone, &w.approve(&l.resolution(&k, State::NotDone, &c).unwrap()), &c);
    assert_eq!(say(), Ok(State::NotDone));
    ticket(&l, &w.approve(&r), &r);
    w.clock.add(61_000);
    assert_eq!(say(), Ok(State::NotDone));
}

#[test]
fn a_late_success_after_not_done_is_recorded_as_a_conflict() {
    let w = W::new();
    let (r, l) = (request(), w.ledger());
    let t = ticket(&l, &w.approve(&r), &r);
    assert_eq!(l.finish(&t, State::NotDone, None, None).unwrap(), State::NotDone);
    assert_eq!(l.finish(&t, State::Done, Some(&d("result")), None).unwrap(), State::Done);
    let rep = l.report().unwrap();
    assert_eq!((rep["open"].as_array().unwrap().len(), &rep["open"][0]["state"], &rep["open"][0]["next"]), (1, &json!("conflict"), &json!("incident")));
    assert_eq!(l.standing(Some(&r)), Some("not_recorded"), "nobody relies on it");
    let forged = dsi_authority::ledger::Ticket { token: "0".repeat(64), ..t.clone() };
    assert_eq!(l.finish(&forged, State::Done, None, None).unwrap_err().code, "operation_unknown");
    assert_eq!(l.check(&forged).unwrap().code, "operation_unknown");
    for (s, digest, note) in [(State::Started, None, None), (State::Done, Some("x"), None), (State::NotDone, None, Some("Not a code"))] {
        assert_eq!(l.finish(&t, s, digest, note).unwrap_err().code, "operation_state");
    }
}

#[test]
fn when_the_outcome_cannot_be_written_the_caller_sees_unknown_and_nothing_repeats() {
    let w = W::new();
    let (r, e) = (request(), w.approve(&request()));
    let effects = Cell::new(0);
    let blocker = w.db();
    let mut x = act(|_| {
        effects.set(effects.get() + 1);
        blocker.execute_batch("BEGIN EXCLUSIVE").unwrap();
        Ok(json!(1))
    });
    assert_eq!(w.run(&e, &r, &mut x), "unknown:outcome_not_recorded");
    blocker.execute_batch("ROLLBACK").unwrap();
    assert_eq!(w.run(&e, &r, &mut target()), "in_progress");
    assert_eq!(w.ledger().reconcile(&key(&r), State::Done, "op").unwrap(), Some(State::Done));
    assert_eq!(effects.get(), 1);
}

#[test]
fn a_new_trust_policy_is_signed_and_in_order_and_old_decisions_end() {
    let mut w = W::new();
    let r = request();
    let old = w.approve(&r);
    let c = context("trust.policy");
    let mut next = w.policy.clone();
    next["epoch"] = 2.into();
    next["principals"]["owner-2"]["status"] = "withdrawn".into();
    next["issuers"]["issuer-people"]["keys"].as_array_mut().unwrap().push(key_entry("key-new", &new_key()));
    let parse = |v: &Value| Trust::from_value(v).unwrap();
    let ask = |v: &Value, b: By| w.sign(&Ledger::policy_update(&parse(v), &c), b);
    let l = w.ledger();
    let second = w.ledger();
    let adopt = |v: &Value, e: &Value| code(l.adopt_policy(parse(v), e, &c));
    assert_eq!(adopt(&next, &Value::Null), "decision_required");
    let third = with(next.clone(), json!({ "epoch": 3 }));
    assert_eq!(adopt(&third, &ask(&third, By::default())), "trust_epoch_not_next");
    let other = with(next.clone(), json!({ "principals": w.policy["principals"] }));
    assert_eq!(adopt(&next, &ask(&other, By::default())), "input_changed");
    assert_eq!(adopt(&next, &ask(&next, By { d: json!({ "kind": "review" }), ..model() })), "issuer_not_allowed");
    assert_eq!(adopt(&next, &ask(&next, By::default())), "done");
    assert_eq!(say(&l.run(&old, Some(&r), &mut target())), "refused:trust_policy_changed");
    assert_eq!(say(&second.run(&old, Some(&r), &mut target())), "refused:trust_policy_changed", "a process with the old policy stops too");
    assert_eq!((second.verify(&old, Some(&r)).err(), second.standing(Some(&r))), (Some("trust_policy_changed"), Some("trust_policy_changed")));
    assert_eq!(Ledger::open(w.a(), w.trust()).err().unwrap().code, "trust_policy_not_current");
    assert_eq!(Ledger::install(w.a(), parse(&next)).err().unwrap().code, "trust_policy_exists");
    drop((l, second));
    w.policy = next;
    assert_eq!(w.run(&w.sign(&r, by("owner-2")), &r, &mut target()), "refused:reviewer_withdrawn");
    assert_eq!(w.run(&w.approve(&r), &r, &mut target()), "done");
    assert!(w.ledger().verify_audit().unwrap().ok());
}

#[test]
fn an_authority_without_a_trust_policy_has_no_ledger() {
    let (w, st) = (W::new(), State0::new(T0));
    assert_eq!(Ledger::open(st.a(), w.trust()).err().unwrap().code, "trust_policy_missing");
}

#[test]
fn failure_output_and_the_audit_hold_no_input_path_or_secret() {
    let w = W::new();
    let r = request();
    let mut x =
        act(|_| Err(dsi_contracts::error::DsiError::with(dsi_contracts::error::Kind::Refused, "synthetic_failure", "secret=hunter2hunter2 /home/person/file")));
    let out = w.ledger().run(&w.approve(&r), Some(&r), &mut x);
    let forged = w.ledger().run(&json!({ "password": "hunter2hunter2" }), Some(&Request { task_id: "secret=hunter2hunter2".into(), ..r }), &mut target());
    assert_eq!(say(&forged), "refused:request_malformed");
    let rows = std::fs::read(w.dirs.anchor.join("anchor.sqlite")).unwrap();
    let all = format!("{out:?} {forged:?} {} {:?} {}", w.ledger().report().unwrap(), w.bodies(), String::from_utf8_lossy(&rows));
    for s in ["/home/", "hunter2"] {
        assert!(!all.contains(s), "{s}");
    }
}

#[test]
fn the_audit_check_finds_a_removed_or_invented_record() {
    let w = W::new();
    let r = request();
    w.run(&w.approve(&r), &r, &mut target());
    assert!(w.ledger().verify_audit().unwrap().ok());
    w.edit_anchor("UPDATE operations SET begin_audit = 'audit-1-000000000000'");
    assert!(!w.ledger().verify_audit().unwrap().ok());
    w.edit_anchor("DELETE FROM operations");
    let v = w.ledger().verify_audit().unwrap();
    assert_eq!((v.ok(), v.missing.into_iter().collect::<Vec<_>>()), (false, vec![key(&r)]));
}

#[test]
fn a_real_effect_is_refused_before_the_decision_is_used() {
    struct Real;
    impl dsi_authority::ledger::Effect for Real {
        fn external(&self) -> bool {
            true
        }
        fn perform(&mut self, _: &dsi_authority::ledger::Act) -> Result<Value, dsi_contracts::error::DsiError> {
            panic!("never")
        }
    }
    let w = W::new();
    let (r, e) = (request(), w.approve(&request()));
    assert_eq!(w.run(&e, &r, &mut Real), "refused:real_effect_not_authorized");
    assert_eq!(w.run(&e, &r, &mut target()), "done");
}

// ------------------------------------------------------------------ a service has to ask who decided
#[test]
fn a_service_that_does_not_ask_who_decided_is_not_recorded_as_signed() {
    let w = W::new();
    let l = w.ledger();
    let run = |input: &str, x: &mut dyn dsi_authority::ledger::Effect| {
        let r = request_on(input);
        (say(&l.run(&w.approve(&r), Some(&r), x)), r)
    };
    let mut silent = act(|_| Ok(json!(1)));
    silent.asks = true;
    let (out, r) = run("silent", &mut silent);
    assert_eq!(out, "unknown:authentication_missing");
    // Whatever the target says, the effect never counts as signed. Once somebody has removed it, that can be recorded.
    let c = context("task.recovery");
    let sign = |s| w.approve(&l.resolution(&key(&r), s, &c).unwrap());
    assert_eq!(l.reconcile(&key(&r), State::Done, "op").unwrap(), Some(State::Unknown));
    assert_eq!(code(l.resolve(&key(&r), State::Done, &sign(State::Done), &c)), "authentication_missing");
    assert_eq!(l.standing(Some(&r)), Some("not_recorded"));
    assert_eq!(l.resolve(&key(&r), State::NotDone, &sign(State::NotDone), &c), Ok(State::NotDone));
    let mut asks = act(|a| {
        a.confirm()?;
        Ok(json!(1))
    });
    asks.asks = true;
    let (out, r) = run("asks", &mut asks);
    assert_eq!((out.as_str(), l.standing(Some(&r))), ("done", None));
}

#[test]
fn a_service_that_is_too_late_stores_nothing_and_after_a_crash_only_one_that_had_asked_counts() {
    let w = W::new();
    let l = w.ledger();
    for asked in [true, false] {
        let r = request_on(if asked { "asked" } else { "not" });
        let Ok(Begun::Started { ticket: t, .. }) = l.begin(&w.approve(&r), Some(&r), true) else { panic!() };
        if asked {
            l.confirm(&t).unwrap();
        }
        // The process is gone, and the target says that the effect is there.
        assert_eq!(l.reconcile(&key(&r), State::Done, "op").unwrap(), Some(if asked { State::Done } else { State::Unknown }));
        assert_eq!(l.confirm(&t).unwrap_err().code, "operation_not_started", "too late");
    }
    // It stores something although somebody has recorded that it did not. The mark stays, so that never counts as signed.
    let r = request_on("late");
    let Ok(Begun::Started { ticket: t, .. }) = l.begin(&w.approve(&r), Some(&r), true) else { panic!() };
    w.clock.add(MINUTE);
    assert_eq!(l.reconcile(&key(&r), State::NotDone, "op").unwrap(), Some(State::NotDone));
    assert_eq!(l.finish(&t, State::Done, None, None).unwrap(), State::Unknown);
    assert_eq!(l.report().unwrap()["open"].as_array().unwrap().iter().filter(|o| o["state"] == "conflict").count(), 1);
}

#[test]
fn a_decision_that_others_rely_on_ends_with_its_reviewer_its_key_itself_or_a_stop() {
    for (kind, id, why) in [
        ("actor", "owner-1", "reviewer_withdrawn"),
        ("actor", "owner-1b", "reviewer_withdrawn"),
        ("signing-key", "key-people", "key_withdrawn"),
        ("approval", "", "decision_revoked"),
        ("actor", "host-1", ""),
    ] {
        let w = W::new();
        let (r, e) = (request(), w.approve(&request()));
        assert_eq!(w.ledger().standing(Some(&r)), Some("not_recorded"));
        w.run(&e, &r, &mut target());
        assert_eq!(w.ledger().standing(Some(&r)), None);
        w.revoke(kind, if id.is_empty() { decision_id(&e).leak() } else { id });
        // The executor who recorded it does not matter any more.
        assert_eq!(w.ledger().standing(Some(&r)), Some(why).filter(|w| !w.is_empty()));
    }
    let w = W::new();
    let r = request();
    w.run(&w.approve(&r), &r, &mut target());
    w.a().announce_stop().unwrap();
    assert_eq!(
        (w.a().meta().unwrap().halted, w.ledger().standing(Some(&r)), w.ledger().verify(&Value::Null, Some(&r)).err()),
        (false, Some("halted"), Some("halted"))
    );
    w.halt();
    assert_eq!((w.a().stopping(), w.ledger().standing(Some(&r))), (false, Some("halted")));
}

// ------------------------------------------------------------------ operations
fn ask(name: &str) -> Request {
    let o = dsi_policy::trust::rule(name).unwrap();
    let subject = d("same");
    let mut r =
        Request { operation: name.into(), audience: o.audience.into(), subject_kind: o.subjects[0].into(), subject_digest: subject.clone(), ..request() };
    if let Some(purpose) = dsi_policy::trust::scoped_purpose(name) {
        r.purpose = purpose.into();
        r.input_digest = subject;
        r.patch_digest = None;
    }
    r
}
fn how(name: &str) -> By {
    let o = dsi_policy::trust::rule(name).unwrap();
    By { d: json!({ "outcome": o.outcomes[0] }), ..if o.person { By::default() } else { model() } }
}

#[test]
fn a_signature_for_one_operation_never_counts_for_another() {
    let w = W::new();
    let l = w.ledger();
    let mut tried = 0;
    for signed in &OPERATIONS {
        let e = w.sign(&ask(signed.name), how(signed.name));
        assert!(l.verify(&e, Some(&ask(signed.name))).is_ok(), "{}", signed.name);
        for other in OPERATIONS.iter().filter(|o| o.name != signed.name) {
            // Even with audience and subject of the signed one, so that only the operation differs.
            for r in [ask(other.name), Request { operation: other.name.into(), ..ask(signed.name) }] {
                assert!(l.verify(&e, Some(&r)).is_err(), "{} used for {}", signed.name, other.name);
                tried += 1;
            }
        }
    }
    assert_eq!(tried, 2 * OPERATIONS.len() * (OPERATIONS.len() - 1));
}

#[test]
fn an_operation_that_the_policy_does_not_name_is_not_allowed() {
    let w = W::with(T0, |p| {
        p["operations"].as_object_mut().unwrap().remove("workflow_rollback");
    });
    let begin = |name| start(&w.ledger(), &w.sign(&ask(name), how(name)), &ask(name));
    assert_eq!((begin("workflow_rollback"), begin("workflow_restart")), ("operation_not_enabled", "started"));
}

#[test]
fn each_step_of_the_lifecycle_has_its_own_operation_for_a_person() {
    let steps = ["release_decide", "workflow_restart", "workflow_rollback", "workflow_close", "lifecycle_restart", "lifecycle_adopt"];
    let listed: Vec<_> = OPERATIONS.iter().filter(|o| o.audience == "operations").map(|o| (o.name, o.person)).collect();
    assert_eq!(listed, steps.iter().chain(&LIFECYCLE_OPERATIONS).map(|s| (*s, true)).collect::<Vec<_>>());
}

#[test]
fn no_model_closes_a_gap_whatever_the_policy_says() {
    let w = W::with(T0, |p| {
        p["operations"]["gap_close"]["reviewer_roles"] = json!([REVIEWER]);
        p["issuers"]["issuer-model"]["audiences"].as_array_mut().unwrap().push(json!("research"));
    });
    let r = ask("gap_close");
    let e = w.sign(&r, model());
    assert_eq!(start(&w.ledger(), &e, &r), "reviewer_not_allowed");
}

#[test]
fn an_abstention_is_signed_says_nothing_in_favour_and_is_no_review() {
    let w = W::new();
    let l = w.ledger();
    let (r, review) = (ask("review_abstain"), ask("task_review"));
    let sign = |q: &Request, outcome: &str| w.sign(q, By { d: json!({ "outcome": outcome }), ..model() });
    assert_eq!(start(&l, &sign(&review, "abstain"), &review), "not_allowed");
    for outcome in ["allow", "deny"] {
        assert_eq!(start(&l, &sign(&r, outcome), &r), "not_allowed");
    }
    assert_eq!(start(&l, &sign(&r, "abstain"), &review), "wrong_operation");
    assert_eq!(start(&l, &sign(&r, "abstain"), &r), "started");
    assert_eq!(start(&l, &sign(&review, "allow"), &review), "started", "the real review is still possible");
}

// ------------------------------------------------------------------ with the broker
/// A submission: the permission, its request to the ledger and a session of the submitter.
struct Submission {
    permission: Value,
    request: Request,
    envelope: Value,
    session: String,
}
fn submission(w: &W, b: &Broker, actor: &str) -> Submission {
    sending(w, b, actor, "pr_submit", "pr-submitter")
}
fn sending(w: &W, b: &Broker, actor: &str, operation: &str, tool: &str) -> Submission {
    let s = b.open_session(Opening { actor, role: SUBMITTER, purpose: "submit", task_id: "task-1", ttl_ms: HOUR }).value.unwrap();
    let t = w.clock.t();
    let pin = &all_tools()[tool];
    let mut permission = json!({
        "schema": "dsi.permission.v1", "id": "submit.n1", "actor": { "id": actor, "role": SUBMITTER, "kind": "model" }, "task_id": "task-1", "purpose": "submit",
        "operation": operation, "tool": { "name": tool, "version": pin.version, "digest": pin.digest },
        "inputs": [{ "digest": d("bundle"), "classification": "public", "bytes": 500 }], "paths": [], "host": "github-mock", "max_bytes": 1000,
        "budget": { "max_steps": 1, "max_wall_ms": 1000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 },
        "approval_digest": null, "requested_at": utc(t), "expires_at": utc(t + MINUTE),
    });
    let binding = request_binding(&permission).unwrap();
    let request = Request {
        operation: operation.into(),
        audience: dsi_policy::trust::rule(operation).unwrap().audience.into(),
        purpose: "submit".into(),
        actor: actor.into(),
        task_id: "task-1".into(),
        issue: 18,
        input_digest: d("bundle"),
        subject_kind: "permission".into(),
        subject_digest: binding,
        ..request()
    };
    let envelope = w.approve(&request);
    permission["approval_digest"] = digest(&envelope).unwrap().into();
    Submission { permission, request, envelope, session: s.token }
}
impl Submission {
    fn with(&self, over: Value) -> Value {
        let p = with(self.permission.clone(), over);
        json!({ "permission": p, "session": self.session, "lease": null, "approval": self.envelope })
    }
}
fn people(p: &mut Value) {
    for (id, identity, role) in [("agent-a", "agent-a", WRITER), ("agent-c", "agent-c", SUBMITTER), ("agent-d", "agent-a", SUBMITTER)] {
        p["principals"][id] = json!({ "identity": identity, "kind": "model", "roles": [role], "status": "active" });
    }
}

#[test]
fn one_signature_covers_ledger_and_broker_once_and_exactly_the_signed_permission() {
    let w = W::with(T0, people);
    let l = w.ledger();
    let b = w.broker(&l);
    let s = submission(&w, &b, "agent-c");
    let ask = |over| b.authorize(&s.with(over)).0;
    // The broker alone does not accept it: the ledger has to start the operation first.
    assert_eq!(ask(json!({})).code, "approval_mismatch");
    let t = ticket(&l, &s.envelope, &s.request);
    assert_eq!(ask(json!({ "max_bytes": 1001 })).code, "approval_mismatch");
    assert_eq!(ask(json!({ "inputs": [{ "digest": d("other"), "classification": "public", "bytes": 500 }] })).code, "approval_mismatch");
    w.clock.add(MINUTE - 1);
    let g = ask(json!({})).value.unwrap();
    assert_eq!(b.redeem(&g.grant_id, &s.with(json!({}))).code, "allowed");
    assert_eq!(ask(json!({ "id": "submit.again" })).code, "approval_reused");
    l.finish(&t, State::NotDone, None, None).unwrap();
    assert_eq!(ask(json!({ "id": "submit.later" })).code, "approval_mismatch");
    assert!(l.verify_audit().unwrap().ok());
}

#[test]
fn a_person_approves_each_step_on_github_and_each_signature_counts_for_one_step() {
    // Even a policy that lets the model speak about these steps.
    let w = W::with(T0, |p| {
        people(p);
        p["issuers"]["issuer-model"]["audiences"].as_array_mut().unwrap().push(json!("operations"));
        for step in LIFECYCLE_OPERATIONS {
            p["operations"][step]["reviewer_roles"] = json!(["human-owner", REVIEWER]);
        }
    });
    let l = w.ledger();
    let b = w.broker(&l);
    let code = |s: &Submission, over| b.authorize(&s.with(over)).0.code;
    for (i, step) in LIFECYCLE_OPERATIONS.into_iter().enumerate() {
        let s = sending(&w, &b, "agent-c", step, "github-lifecycle");
        let mut unsigned = s.with(json!({ "approval_digest": null }));
        unsigned["approval"] = Value::Null;
        assert_eq!(b.authorize(&unsigned).0.code, "approval_required", "{step}");
        // A model cannot decide about a step, neither with a review nor with what looks like the approval of a person.
        for (kind, code) in [("review", "wrong_decision_kind"), ("human-approval", "statement_malformed")] {
            let e = w.sign(&s.request, By { d: json!({ "kind": kind }), ..model() });
            assert_eq!(start(&l, &e, &s.request), code, "{step}");
        }
        let t = ticket(&l, &s.envelope, &s.request);
        let next = LIFECYCLE_OPERATIONS[(i + 1) % LIFECYCLE_OPERATIONS.len()];
        assert_eq!(code(&s, json!({ "operation": next })), "approval_mismatch", "{step} used for {next}");
        // The input names the branch, the commit and the attempt.
        let other = json!({ "inputs": [{ "digest": d("other"), "classification": "public", "bytes": 500 }] });
        assert_eq!(code(&s, other), "approval_mismatch", "{step}");
        assert_eq!(code(&s, json!({ "host": "github-draft-pr" })), "destination_not_allowed", "{step}");
        let g = b.authorize(&s.with(json!({}))).0.value.unwrap();
        assert_eq!(b.redeem(&g.grant_id, &s.with(json!({}))).code, "allowed", "{step}");
        assert_eq!(b.redeem(&g.grant_id, &s.with(json!({}))).code, "grant_not_issued", "{step}");
        assert_eq!(code(&s, json!({ "id": "submit.again" })), "approval_reused", "{step}");
        l.finish(&t, State::Done, None, None).unwrap();
        assert_ne!(start(&l, &s.envelope, &s.request), "started", "{step}");
    }
    assert!(l.verify_audit().unwrap().ok());
}

#[test]
fn a_step_on_github_needs_the_role_that_submits_and_a_policy_that_names_it() {
    let w = W::with(T0, |p| {
        people(p);
        p["operations"].as_object_mut().unwrap().remove("push_commit");
    });
    let l = w.ledger();
    let b = w.broker(&l);
    let s = sending(&w, &b, "agent-c", "push_commit", "github-lifecycle");
    assert_eq!(start(&l, &s.envelope, &s.request), "operation_not_enabled");
    assert_eq!(b.authorize(&s.with(json!({}))).0.code, "approval_mismatch");
    let writer = b.open_session(Opening { actor: "agent-a", role: WRITER, purpose: "implement", task_id: "task-1", ttl_ms: HOUR }).value.unwrap();
    for step in LIFECYCLE_OPERATIONS {
        let mut r = s.with(json!({ "operation": step, "actor": { "id": "agent-a", "role": WRITER, "kind": "model" }, "purpose": "implement" }));
        r["session"] = writer.token.clone().into();
        assert_eq!(b.authorize(&r).0.code, "operation_not_allowed", "{step}");
    }
}

#[test]
fn the_writer_submits_under_no_name() {
    let w = W::with(T0, people);
    let l = w.ledger();
    let b = w.broker(&l);
    let open = |actor, role| {
        b.open_session(Opening { actor, role, purpose: if role == WRITER { "implement" } else { "submit" }, task_id: "task-1", ttl_ms: HOUR }).code
    };
    assert_eq!([open("agent-a", SUBMITTER), open("agent-a", WRITER)], ["role_not_held", "allowed"]);
    assert_eq!([open("agent-d", SUBMITTER), open("agent-c", SUBMITTER)], ["separation_of_duties", "allowed"]);
}

#[test]
fn an_emergency_stop_ends_authority_and_a_person_signs_the_restart_once() {
    let w = W::new();
    let l = w.ledger();
    let b = w.broker(&l);
    let (r, other) = (request(), request_on("two"));
    let t = ticket(&l, &w.approve(&r), &r);
    w.halt();
    assert_eq!(l.check(&t).unwrap().code, "halted");
    assert_eq!(w.run(&w.approve(&other), &other, &mut target()), "refused:halted");
    assert_eq!(l.finish(&t, State::NotDone, None, None).unwrap(), State::NotDone, "an outcome can still be recorded");
    let ask = w.resume_context.request("authority_resume", "authority", "permission", &b.resume_binding().unwrap().digest);
    assert_eq!(b.resume(&Value::Null).code, "approval_required");
    assert_eq!(b.resume(&w.sign(&ask, By { epoch: Some(1), ..By::default() })).code, "approval_mismatch");
    assert_eq!(b.resume(&w.sign(&ask, by("nobody"))).code, "approval_mismatch");
    let without = Broker::new(w.a(), l.trust().broker_principals(), all_tools(), Policy::shipped(), Approvals::Ledger { ledger: &l, resume: None });
    let good = w.approve(&ask);
    assert_eq!(without.resume(&good).code, "approver_not_authorized");
    assert!(b.resume(&good).allowed());
    assert!(!b.resume(&good).allowed());
    assert_eq!(w.run(&w.approve(&other), &other, &mut target()), "done");
}

#[test]
fn restored_twice_used_and_unused_decisions_stay_dead_and_nothing_repeats() {
    let mut w = W::new();
    let mut x = target();
    let copy = w.copy_to("copy");
    // After the copy: one effect, one operation cut off by the loss, one approval never used.
    let (r, cut, unused) = (request(), request_on("cut"), request_on("unused"));
    let (e, e_unused) = (w.approve(&r), w.approve(&unused));
    assert_eq!(w.run(&e, &r, &mut x), "done");
    ticket(&w.ledger(), &w.approve(&cut), &cut);
    let anchor = w.dirs.anchor.clone();
    for i in ["one", "two"] {
        w.close();
        copy_dir(&copy, &w.path(i));
        w.st.dirs = Dirs::new(w.path(i), &anchor);
        let (a, _) = w.recover().unwrap();
        w.set(a);
        assert_eq!(w.run(&e_unused, &unused, &mut x), "refused:halted");
        assert_eq!(w.resume(), "allowed");
        for (e, r) in [(&e, &r), (&e_unused, &unused)] {
            assert_eq!(w.run(e, r, &mut x), "refused:authority_epoch_changed");
        }
        // The restored files never knew the effect. The anchor does.
        assert_eq!(w.run(&w.approve(&r), &r, &mut x), "already_done");
        assert_eq!(w.run(&w.approve(&cut), &cut, &mut x), "in_progress");
        assert_eq!(x.effects.len(), 1);
        let v = w.ledger().verify_audit().unwrap();
        assert_eq!((v.ok(), v.lost.len()), (true, 2), "the lost audit entries are counted, not hidden");
    }
}

// ------------------------------------------------------------------ signed sessions
fn session_request(w: &W, over: Value, signer: &str) -> Value {
    let v = json!({
        "schema": "dsi.session-request.v1", "actor": "model-reviewer", "role": REVIEWER, "purpose": "review", "task_id": "task-1", "ttl_ms": MINUTE,
        "nonce": d("nonce"), "issued_at": utc(w.clock.t()), "authority_epoch": w.a().meta().unwrap().epoch,
    });
    dsi_policy::envelope::seal(dsi_policy::envelope::SESSION_REQUEST, &with(v, over), &format!("key-{signer}"), &w.keys[signer]).unwrap()
}

#[test]
fn a_session_needs_the_key_of_that_actor_and_the_request_counts_once() {
    let w = W::new();
    let l = w.ledger();
    let b = w.broker(&l);
    let ask = |e: &Value| b.open_session_signed(&l, e).code;
    let n = |i: &str| json!({ "nonce": d(i) });
    let good = session_request(&w, json!({}), "model");
    assert_eq!([ask(&good), ask(&good)], ["allowed", "session_request_reused"]);
    let again = session_request(&w, json!({ "ttl_ms": 1000 }), "model");
    assert_eq!(ask(&again), "session_request_reused", "a nonce counts once, whatever is asked with it");
    // The key of somebody else, a key that speaks for several people, an unknown key, and none.
    assert_eq!(ask(&session_request(&w, n("a"), "tool")), "session_signature");
    assert_eq!(ask(&session_request(&w, json!({ "nonce": d("b"), "actor": "owner-1" }), "people")), "session_signature");
    assert_eq!(ask(&session_request(&w, n("c"), "stranger")), "session_signature");
    let other = with(session_request(&w, n("d"), "model"), json!({ "signatures": session_request(&w, n("e"), "model")["signatures"] }));
    for bad in [other, Value::Null, json!({}), w.approve(&request())] {
        assert_eq!(ask(&bad), "session_signature");
    }
    for over in [json!({ "nonce": "short" }), json!({ "extra": 1 }), json!({ "ttl_ms": -1 }), json!({ "issued_at": "now" })] {
        assert_eq!(ask(&session_request(&w, over, "model")), "request_malformed");
    }
    // Too old, from the future, of another epoch, and a role or purpose that this actor does not have.
    let t = w.clock.t();
    for (over, why) in [
        (json!({ "issued_at": utc(t - MINUTE - 1) }), "request_expired"),
        (json!({ "issued_at": utc(t + 1) }), "request_expired"),
        (json!({ "authority_epoch": 2 }), "session_stale_epoch"),
        (json!({ "role": WRITER }), "role_not_held"),
        (json!({ "purpose": "implement" }), "purpose_not_allowed"),
    ] {
        assert_eq!(ask(&session_request(&w, with(over, n("f")), "model")), why);
    }
    // A refusal has used nothing up.
    assert_eq!(ask(&session_request(&w, n("f"), "model")), "allowed");
    let held = session_request(&w, n("g"), "model");
    w.revoke("signing-key", "key-model");
    assert_eq!(ask(&held), "session_signature");
    let stopped = session_request(&w, json!({ "nonce": d("h"), "actor": "tool-verifier", "role": "test-simulation-engineer", "purpose": "verify" }), "tool");
    w.halt();
    assert_eq!(ask(&stopped), "halted");
    assert!(w.whole());
}

#[test]
fn a_used_session_request_stays_used_after_a_restore() {
    let mut w = W::new();
    let copy = w.copy_to("copy");
    let e = session_request(&w, json!({}), "model");
    let open = |w: &W| w.broker(&w.ledger()).open_session_signed(&w.ledger(), &e).code;
    assert_eq!(open(&w), "allowed");
    w.close();
    copy_dir(&copy, &w.dirs.dir);
    let (a, _) = w.recover().unwrap();
    w.set(a);
    assert_eq!((open(&w), w.resume(), open(&w)), ("halted", "allowed", "session_stale_epoch"));
}

// ------------------------------------------------------------------ hostile input
#[test]
fn hundreds_of_changed_requests_and_envelopes_with_one_signature_give_one_effect() {
    let w = W::new();
    let l = w.ledger();
    let (r, mut x, mut tried) = (request(), target(), 0);
    let e = w.approve(&r);
    let refused = |e: &Value, r: Option<&Request>, x: &mut Target| {
        let out = say(&l.run(e, r, x));
        assert!(out.starts_with("refused:"), "{out}");
    };
    let odd = [
        json!(null),
        json!(""),
        json!(0),
        json!(-1),
        json!(1.5),
        json!(true),
        json!([]),
        json!({}),
        json!("x".repeat(100_000)),
        json!("\u{202e}"),
        json!(["allow"]),
        json!("deploy"),
    ];
    let v = r.to_value();
    for k in [
        "operation",
        "audience",
        "purpose",
        "actor",
        "task_id",
        "issue",
        "repo",
        "revision",
        "input_digest",
        "patch_digest",
        "subject",
        "subject.kind",
        "subject.digest",
        "authors",
    ] {
        for o in &odd {
            let changed = with(v.clone(), json!({ k: o }));
            refused(&e, Request::from_value(&changed).as_ref(), &mut x);
            tried += 1;
        }
    }
    let raw = base64_exact(e["payload"].as_str().unwrap()).unwrap();
    for i in 0..200 {
        let mut b = raw.clone();
        let at = (i * 7919) % b.len();
        b[at] ^= 1 << (i % 8);
        refused(&with(e.clone(), json!({ "payload": base64(&b) })), Some(&r), &mut x);
        tried += 1;
    }
    for k in ["payload", "payloadType", "signatures", "extra"] {
        for o in &odd {
            refused(&with(e.clone(), json!({ k: o })), Some(&r), &mut x);
            tried += 1;
        }
    }
    let deep = (0..100).fold(json!({}), |x, _| json!({ "a": x }));
    for bad in [deep, with(e.clone(), json!({ "payload": "A".repeat(3_000_000) }))] {
        refused(&bad, Some(&r), &mut x);
        tried += 1;
    }
    assert!(tried >= 400, "{tried} attempts");
    assert_eq!(x.effects.len(), 0);
    assert_eq!((say(&l.run(&e, Some(&r), &mut x)), x.effects.len()), ("done".into(), 1));
    assert!(l.verify_audit().unwrap().ok());
    assert!(w.a().floor().unwrap().audit_seq >= tried, "every refusal is in the audit");
}

#[test]
fn nothing_starts_after_a_withdrawal_among_many_requests() {
    let w = W::new();
    let (l, mut x) = (w.ledger(), target());
    let jobs: Vec<_> = (0..40).map(|i| request_on(&format!("many {i}"))).map(|r| (w.approve(&r), r)).collect();
    let tickets: Vec<_> = jobs[..20].iter().map(|(e, r)| ticket(&l, e, r)).collect();
    w.revoke("signing-key", "key-people");
    for t in &tickets {
        assert_eq!(l.check(t).unwrap().code, "key_withdrawn");
    }
    for (e, r) in &jobs[20..] {
        assert_eq!(say(&l.run(e, Some(r), &mut x)), "refused:key_withdrawn");
    }
    assert!(x.effects.is_empty());
}

#[test]
fn a_report_shows_open_work_with_the_next_step_and_changes_nothing() {
    let w = W::new();
    let (r, l) = (request(), w.ledger());
    w.run(&w.approve(&r), &r, &mut lost());
    let before = w.a().meta().unwrap();
    let rep = l.report().unwrap();
    assert_eq!((&rep["open"][0]["state"], &rep["open"][0]["next"]), (&json!("unknown"), &json!("reconcile_or_resolve")));
    assert_eq!(
        (&rep["qualified"], &rep["audit"]["ok"], &rep["counts"]),
        (&json!(false), &json!(true), &json!({ "started": 0, "done": 0, "not_done": 0, "unknown": 1 }))
    );
    assert_eq!(w.a().meta().unwrap(), before);
    // The effect may be somebody else's work: a withdrawn key puts it on the list.
    l.reconcile(&key(&r), State::Done, "op").unwrap();
    assert_eq!(l.report().unwrap()["doubtful"], json!([]));
    w.revoke("signing-key", "key-people");
    assert_eq!(l.report().unwrap()["doubtful"], json!([key(&r)]));
}

#[test]
fn a_time_reset_lets_an_open_operation_end_after_its_own_running_time() {
    let w = W::new();
    let l = w.ledger();
    let b = w.broker(&l);
    let right = w.clock.t();
    w.clock.add(HOUR);
    let r = request();
    ticket(&l, &w.approve(&r), &r);
    w.clock.set(right);
    w.halt();
    let to = utc(right);
    let ask = w.resume_context.request("clock_reset", "authority", "permission", &b.clock_binding(&to).unwrap().digest);
    let signed = w.approve(&ask);
    assert_eq!(b.reset_clock(&signed, &to).code, "allowed");
    assert_eq!(l.reconcile(&key(&r), State::NotDone, "op").unwrap(), None);
    w.clock.add(MINUTE);
    assert_eq!(l.reconcile(&key(&r), State::NotDone, "op").unwrap(), Some(State::NotDone));
}

#[test]
fn writes_outside_a_transaction_and_nested_ones_are_refused() {
    let w = W::new();
    let a: &Authority = w.a();
    assert_eq!(a.audit(json!({})).unwrap_err().code(), "write_outside_transaction");
    assert_eq!(a.read(|| a.audit(json!({}))).unwrap_err().code(), "write_outside_transaction");
    assert_eq!(a.tx(NORMAL, |_, _| a.tx(NORMAL, |_, _| Ok(()))).unwrap_err().code(), "nested_transaction");
    assert_eq!(error("authority_busy").code, "authority_busy");
}

#[test]
fn an_objection_outlives_a_stop_and_its_lifetime_but_an_approval_does_not() {
    let w = W::new();
    let r = Request { operation: "task_review".into(), audience: "scheduler".into(), subject_kind: "patch".into(), purpose: "delivery".into(), ..request() };
    let deny = w.sign(&r, By { d: json!({ "kind": "review", "outcome": "deny" }), ..model() });
    let allow = w.sign(&r, By { d: json!({ "kind": "review", "outcome": "allow" }), ..model() });
    let object = |e: &Value, r: &Request| w.ledger().objection(e, Some(r)).map(|a| a.reviewer().to_owned());
    let counts = |e: &Value| w.ledger().verify(e, Some(&r)).map(|a| a.reviewer().to_owned());
    let yes = Ok("model-reviewer".to_owned());
    assert_eq!((object(&deny, &r), object(&allow, &r), counts(&allow)), (yes.clone(), Err("not_allowed"), yes.clone()));
    w.halt();
    assert_eq!(object(&deny, &r), Err("halted"));
    assert_eq!(w.resume(), "allowed");
    assert_eq!((counts(&deny), counts(&allow)), (Err("authority_epoch_changed"), Err("authority_epoch_changed")));
    assert_eq!((object(&deny, &r), object(&allow, &r)), (yes.clone(), Err("not_allowed")));
    w.clock.add(2 * HOUR);
    assert_eq!((object(&deny, &r), object(&allow, &r)), (yes, Err("not_allowed")));
    // Not for another patch, not with changed bytes, not from a later epoch, and not from a withdrawn key.
    assert!(object(&deny, &Request { subject_digest: d("other"), ..r.clone() }).is_err());
    let forged = with(deny.clone(), json!({ "signatures": allow["signatures"] }));
    assert_eq!(object(&forged, &r), Err("signature_invalid"));
    let later = w.sign(&r, By { epoch: Some(99), d: json!({ "kind": "review", "outcome": "deny" }), ..model() });
    assert_eq!(object(&later, &r), Err("authority_epoch_changed"));
    w.revoke("signing-key", "key-model");
    assert_eq!(object(&deny, &r), Err("key_withdrawn"));
}
