//! Ports of `test/capabilities/broker.test.mjs`, `clock.test.mjs`,
//! `supply.test.mjs` and the broker part of `test/authority/hostile.test.mjs`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic, clippy::float_arithmetic)]
mod common;
use common::*;
use dsi_authority::broker::{Approvals, Broker, Held, request_binding};
use dsi_authority::store::Authority;
use dsi_policy::approval::sign_decision;
use dsi_policy::policy::{NEVER_OPERATIONS, Policy};
use dsi_policy::principals::Principals;
use dsi_policy::shapes::hash;
use dsi_policy::shapes::valid;
use serde_json::{Value, json};
use std::cell::Cell;

#[test]
fn decision_vectors() {
    let table: Value = serde_json::from_str(include_str!("data/capability-vectors.v1.json")).unwrap();
    let known = dsi_policy::denials::codes();
    let vectors = table["vectors"].as_array().unwrap();
    assert!(vectors.len() > 50);
    for v in vectors {
        let (id, role, code) = (&v["id"], v["role"].as_str().unwrap(), v["code"].as_str().unwrap());
        let h = H::new();
        let s = h.session(role);
        let tool = v["tool"].as_str().map_or(json!({}), |t| json!({ "permission.tool": h.tool(t) }));
        let r = with(h.request(role, &s, tool), v["set"].clone());
        let (got, record) = h.broker().authorize(&r);
        assert_eq!((got.code, got.allowed()), (code, code == "allowed"), "{id}");
        assert!(code == "allowed" || known.contains(&code), "{id}");
        assert!(got.audit_id.is_some(), "{id}");
        if !valid("permission", &r["permission"]) {
            assert!(record.is_null(), "{id}");
        } else if !record.is_null() {
            assert!(valid("decision", &record), "{id}");
            assert_eq!((record["reason"].as_str(), record["decided_by"]["role"].as_str()), (Some(code), Some("capability-broker")), "{id}");
        }
    }
}

#[test]
fn no_role_reaches_a_forbidden_operation_even_with_a_signed_approval() {
    let h = H::new();
    for role in Policy::shipped().roles.keys() {
        let s = h.session_of("agent-a", role, &format!("task.{role}"));
        for operation in NEVER_OPERATIONS {
            let r = h.request(role, &s, json!({ "permission.operation": operation }));
            assert_eq!(h.ask(&with_approval(&r, &h.approve(&r, json!({})))), "operation_forbidden");
        }
    }
}

#[test]
fn an_approval_has_one_exact_use() {
    let h = H::new();
    let r = h.submit(&h.session(SUBMITTER));
    let r = with_approval(&r, &h.approve(&r, json!({})));
    assert_eq!(h.ask(&r), "allowed");
    assert_eq!(h.ask(&with(r, json!({ "permission.id": "request.two" }))), "approval_reused");
}

#[test]
fn every_mismatch_of_an_approval_is_refused_and_does_not_consume_it() {
    let h = H::new();
    let s = h.session(SUBMITTER);
    let r = h.submit(&s);
    let t = h.clock.t();
    let good = h.approve(&r, json!({}));
    let other = with(r.clone(), json!({ "permission.inputs": [{ "digest": "3".repeat(64), "classification": "public", "bytes": 500 }] }));
    let human = |id: &str| json!({ "decided_by": { "id": id, "role": "human-owner", "kind": "human" } });
    let signed = |over: Value| with_approval(&r, &h.approve(&r, over));
    let epoch = h.a().meta().unwrap().epoch;
    let cases = [
        (with_approval(&other, &good), "approval_mismatch"),
        (with_approval(&r, &with(good.clone(), json!({ "decision.expires_at": utc(t + 700_000) }))), "approval_signature"),
        (with_approval(&r, &with(good.clone(), json!({ "note": "x" }))), "approval_malformed"),
        (with_approval(&r, &good["decision"]), "approval_malformed"),
        (signed(human("agent-a")), "approver_not_authorized"),
        (with_approval(&r, &h.sign(&r, human("agent-narrow"), &h.agent, epoch)), "approver_not_authorized"),
        (with_approval(&r, &h.sign(&r, json!({}), &h.agent, epoch)), "approval_signature"),
        (signed(json!({ "outcome": "deny" })), "approval_mismatch"),
        (signed(json!({ "policy_digest": "4".repeat(64) })), "approval_mismatch"),
        (signed(json!({ "kind": "review" })), "approval_mismatch"),
        (with_approval(&r, &h.sign(&r, json!({}), &h.owner, 99)), "approval_stale_epoch"),
        (signed(json!({ "expires_at": utc(t + HOUR + 1) })), "approval_lifetime"),
        (signed(json!({ "decided_at": utc(t + 1000) })), "approval_not_yet_valid"),
        (signed(json!({ "decided_at": utc(t - 1000), "expires_at": utc(t) })), "approval_expired"),
        (with(r.clone(), json!({ "approval": good })), "approval_mismatch"),
    ];
    for (i, (x, code)) in cases.iter().enumerate() {
        assert_eq!(h.ask(x), *code, "case {i}");
    }
    assert_eq!(h.ask(&with_approval(&r, &good)), "allowed");
}

#[test]
fn turning_the_clock_back_does_not_revive_an_approval() {
    let h = H::new();
    let r = h.submit(&h.session(SUBMITTER));
    let r = with_approval(&r, &h.approve(&r, json!({ "expires_at": utc(h.clock.t() + 1000) })));
    h.clock.add(2500);
    assert_eq!(h.ask(&r), "approval_expired");
    h.clock.add(-2400);
    assert_eq!(h.ask(&r), "clock_invalid");
    h.clock.add(500); // inside the tolerated skew: the highest time seen still applies
    assert_eq!(h.ask(&r), "approval_expired");
}

#[test]
fn duties_stay_separate_for_each_task_in_both_directions() {
    let h = H::new();
    let open = |actor, role, task| h.open_as(actor, role, task).map_or_else(|c| c, |_| "allowed");
    for (actor, role, task, code) in [
        ("agent-a", WRITER, "t1", "allowed"),
        ("agent-a", REVIEWER, "t1", "separation_of_duties"),
        ("agent-a", SUBMITTER, "t1", "separation_of_duties"),
        ("agent-b", REVIEWER, "t1", "allowed"),
        ("agent-b", "typescript-cloudflare-engineer", "t1", "separation_of_duties"),
        ("agent-a", REVIEWER, "t2", "allowed"),
        ("agent-narrow", REVIEWER, "t3", "role_not_held"),
        ("owner-1", REVIEWER, "t3", "role_not_held"),
        ("agent-a", "root", "t", "role_unknown"),
        ("nobody", REVIEWER, "t", "actor_unknown"),
    ] {
        assert_eq!(open(actor, role, task), code, "{actor} {role} {task}");
    }
    assert_eq!(h.broker().writers_of("t1").unwrap(), ["agent-a"]);
}

#[test]
fn a_session_that_read_internal_data_cannot_send_whatever_class_it_declares() {
    let h = H::new();
    let internal = Policy::shipped().rank("internal").unwrap() as i64;
    let s = h.session(ANALYST);
    let read =
        json!({ "permission.operation": "knowledge_read", "permission.tool": h.tool("knowledge-reader"), "permission.paths": ["knowledge-release/a.json"] });
    assert_eq!(h.ask(&h.request(ANALYST, &s, read)), "allowed");
    assert_eq!(h.number("SELECT taint FROM sessions"), internal);
    // The shipped roles never combine internal reads with submission. Give the submitter such a read to test the control itself.
    let s = h.session_of("agent-a", SUBMITTER, "task-2");
    h.edit(&format!("UPDATE sessions SET taint = {internal} WHERE session_ref = '{}'", s.session_ref));
    let r = h.submit(&s);
    assert_eq!(h.ask(&with_approval(&r, &h.approve(&r, json!({})))), "session_tainted");
}

#[test]
fn a_grant_is_bound_to_the_exact_request_works_once_and_is_checked_while_running() {
    let h = H::new();
    let r = h.read(&h.session(ANALYST));
    let b = h.broker();
    let g = b.authorize(&r).0.value.unwrap().grant_id;
    assert_eq!(b.redeem(&g, &with(r.clone(), json!({ "permission.paths": ["product-snapshot/src/other.js"] }))).code, "grant_mismatch");
    assert_eq!(b.check(&g), Some("grant_not_active"));
    assert_eq!(b.redeem(&g, &r).value.as_deref(), Some("repo_read"));
    assert_eq!(b.redeem(&g, &r).code, "grant_not_issued");
    assert_eq!(b.check(&g), None);
    h.clock.add(MINUTE);
    assert_eq!(b.check(&g), Some("grant_expired"));
    assert_eq!(b.redeem("g-guess", &r).code, "grant_unknown");
}

#[test]
fn reservations_count_until_settled_and_an_overrun_is_never_free_again() {
    let h = H::new();
    let s = h.session(ANALYST);
    let b = h.broker();
    let ask = |tokens: i64| {
        let budget = json!({ "max_steps": 1, "max_wall_ms": 1, "max_tokens": tokens, "max_files": 0, "max_changed_lines": 0 });
        h.request(ANALYST, &s, json!({ "permission.max_bytes": 0, "permission.budget": budget }))
    };
    let r = ask(300_000);
    let g = b.authorize(&r).0.value.unwrap().grant_id;
    assert_eq!(h.ask(&r), "budget_exhausted");
    b.redeem(&g, &r);
    assert_eq!(b.settle(&g, &with(usage(1, 0, 1, 1), json!({ "extra": 1 }))).code, "request_malformed");
    assert_eq!(b.settle(&g, &usage(1, 0, 1000, 1)).code, "allowed");
    assert_eq!(b.settle(&g, &usage(1, 0, 0, 1)).code, "grant_not_active");
    let second = b.authorize(&r).0.value.unwrap().grant_id;
    b.settle(&second, &usage(1, 0, 900_000, 1));
    assert_eq!(h.ask(&ask(0)), "budget_exhausted");
    // A sum beyond the largest whole number stays at the top.
    let s = h.session_of("agent-a", ANALYST, "task-2");
    let r = h.read(&s);
    for _ in 0..2 {
        let Some(g) = b.authorize(&r).0.value else { break };
        assert_eq!(b.settle(&g.grant_id, &usage(9_007_199_254_740_991, 0, 0, 0)).code, "allowed");
    }
    assert_eq!(h.ask(&r), "budget_exhausted");
}

#[test]
fn an_unpinned_tool_is_refused() {
    let mut h = H::new();
    let r = h.read(&h.session(ANALYST));
    h.tools.remove("repo-reader");
    assert_eq!(h.ask(&r), "tool_unpinned");
}

#[test]
fn one_writer_a_rising_fencing_token_and_no_late_writer() {
    let h = H::new();
    let b = h.broker();
    let (one, two) = (h.session(WRITER), h.session_of("agent-b", "typescript-cloudflare-engineer", "task-1"));
    let ask = |s: &Opened| b.acquire_lease(&s.session, "wt-1", &sha(), 1000);
    let first = ask(&one).value.unwrap();
    assert_eq!(ask(&two).code, "lease_not_current");
    assert_eq!(ask(&one).code, "lease_not_current", "the holder cannot fork its own lease");
    h.clock.add(1001);
    let second = ask(&two).value.unwrap();
    assert!(second.fencing_token > first.fencing_token);
    let late = Held { session: &one.session, worktree_id: "wt-1", fencing_token: first.fencing_token };
    let accepted = Cell::new(0);
    let take = |l| {
        let out = b.accept_output(l, || {
            accepted.set(accepted.get() + 1);
            Ok(())
        });
        out.code
    };
    assert_eq!([take(late), b.renew_lease(late, 1000).code, b.release_lease(late).code], ["lease_not_current"; 3]);
    assert_eq!(take(Held { fencing_token: second.fencing_token, ..late }), "lease_not_current", "a stolen token needs its own session");
    assert_eq!(accepted.get(), 0);
    let good = Held { session: &two.session, fencing_token: second.fencing_token, ..late };
    assert_eq!(b.check_lease_base(good, &sha()).code, "allowed");
    assert_eq!(b.check_lease_base(good, &"f".repeat(40)).code, "revision_changed");
    assert_eq!(b.check_lease_base(late, &sha()).code, "lease_not_current");
    assert_eq!(b.check_lease_base(Held { fencing_token: second.fencing_token, ..late }, &sha()).code, "lease_not_current");
    let take_at = |l, base: &str| {
        b.accept_output_at_base(l, base, || {
            accepted.set(accepted.get() + 1);
            Ok(())
        })
        .code
    };
    assert_eq!(take_at(good, &"f".repeat(40)), "revision_changed");
    assert_eq!(take_at(late, &sha()), "lease_not_current");
    assert_eq!(accepted.get(), 0);
    assert_eq!((take_at(good, &sha()), accepted.get()), ("allowed", 1));
    assert_eq!(b.renew_lease(good, 2000).value, Some(h.clock.t() + 2000));
    assert_eq!([b.release_lease(good).code, take(good)], ["allowed", "lease_not_current"]);
    let reviewer = h.session_of("agent-a", REVIEWER, "t9");
    assert_eq!(b.acquire_lease(&reviewer.session, "wt-2", &sha(), 1000).code, "operation_not_allowed");
    for bad in [
        b.acquire_lease(&one.session, "wt-2", "main", 1000),
        b.acquire_lease(&one.session, "wt-2", &sha(), 0),
        b.acquire_lease(&one.session, "../x", &sha(), 1),
    ] {
        assert_eq!(bad.code, "request_malformed");
    }
}

#[test]
fn concurrent_writers_cannot_bind_two_bases_to_one_worktree() {
    let h = H::new();
    let one = h.session(WRITER);
    let two = h.session_of("agent-b", "typescript-cloudflare-engineer", "task-1");
    let start = std::sync::Barrier::new(2);
    let replies = std::thread::scope(|scope| {
        let run = |session: Opened, base: String| {
            let dirs = h.dirs.clone();
            let clock = h.clock.clone();
            let principals = h.principals.clone();
            let tools = h.tools.clone();
            let start = &start;
            scope.spawn(move || {
                let authority = Authority::open(&dirs, clock.clock());
                start.wait();
                let a = authority.unwrap();
                let b = Broker::new(&a, Principals::from_value(&principals).unwrap(), tools, Policy::shipped(), Approvals::SignedDecision);
                (b.acquire_lease(&session.session, "wt-1", &base, MINUTE), session, base)
            })
        };
        let jobs = [run(one, sha()), run(two, "f".repeat(40))];
        jobs.map(|job| job.join().unwrap())
    });
    let b = h.broker();
    let mut winners = 0;
    for (reply, session, base) in &replies {
        if let Some(lease) = &reply.value {
            winners += 1;
            let held = Held { session: &session.session, worktree_id: "wt-1", fencing_token: lease.fencing_token };
            assert_eq!(lease.base_sha, *base);
            assert_eq!(b.check_lease_base(held, base).code, "allowed");
        } else {
            assert_eq!(reply.code, "lease_not_current");
        }
    }
    assert_eq!(winners, 1);
}

#[test]
fn a_worktree_write_works_with_the_current_lease_and_stops_with_it() {
    let h = H::new();
    let s = h.session(WRITER);
    let b = h.broker();
    let l = b.acquire_lease(&s.session, "wt-1", &sha(), 1000).value.unwrap();
    let r = h.request(
        WRITER,
        &s,
        json!({
            "permission.operation": "worktree_write", "permission.tool": h.tool("worktree-editor"), "permission.paths": ["worktree/src/a.js"],
            "lease": { "worktree_id": "wt-1", "fencing_token": l.fencing_token },
        }),
    );
    let g = b.authorize(&r).0.value.unwrap().grant_id;
    h.clock.add(1001);
    assert_eq!(b.redeem(&g, &r).code, "lease_not_current");
}

#[test]
fn the_binding_covers_every_field_that_changes_the_effect() {
    let h = H::new();
    let p = h.read(&h.session(ANALYST))["permission"].take();
    let base = request_binding(&p);
    for k in p.as_object().unwrap().keys() {
        let outside = ["id", "approval_digest", "requested_at", "expires_at"].contains(&k.as_str());
        let mut x = p.clone();
        x[k] = "changed".into();
        assert_eq!(request_binding(&x) == base, outside, "{k}");
    }
}

// ------------------------------------------------------------------ clock
/// Signs `to` as the right time.
fn right_time(h: &H, to: &str) -> Value {
    let e = h.broker().clock_binding(to).unwrap();
    sign_decision(h.decision(&e.digest, json!({ "id": "clock.one" })), e.epoch, &h.owner).unwrap()
}
/// Runs ahead by a year, is used meanwhile, and is then corrected.
fn jumped(h: &H) -> (i64, Value, String) {
    let right = h.clock.t();
    h.clock.add(YEAR);
    let (_, r, g) = h.running();
    h.clock.set(right + MINUTE);
    (right, r, g)
}

#[test]
fn after_the_clock_ran_ahead_only_a_stop_a_signed_time_and_a_signed_restart_bring_work_back() {
    let h = H::new().may_reset_clock();
    let (right, r, g) = jumped(&h);
    let b = h.broker();
    let to = utc(right + MINUTE);
    assert_eq!((h.ask(&r), b.check(&g)), ("clock_invalid", Some("clock_invalid")));
    assert_eq!(b.reset_clock(&right_time(&h, &to), &to).code, "not_halted");
    h.halt();
    assert_eq!(h.resume("resume.early"), "clock_invalid", "a restart alone does not help");
    assert_eq!(b.reset_clock(&Value::Null, &to).code, "approval_required");
    assert_eq!(b.reset_clock(&right_time(&h, &utc(right + 2 * MINUTE)), &to).code, "approval_mismatch", "signed for another time");
    let e = b.resume_binding().unwrap();
    let restart = sign_decision(h.decision(&e.digest, json!({})), e.epoch, &h.owner).unwrap();
    assert_eq!(b.reset_clock(&restart, &to).code, "approval_mismatch", "a restart is not a clock reset");
    for wrong in [&utc(right + YEAR), &utc(right - HOUR), "yesterday", ""] {
        assert_eq!(b.reset_clock(&right_time(&h, wrong), wrong).code, "clock_not_confirmed", "{wrong}");
    }
    assert_eq!(h.a().meta().unwrap().last_seen_ms, right + YEAR, "no refusal moved the time");
    let good = right_time(&h, &to);
    assert_eq!(b.reset_clock(&good, &to).code, "allowed");
    let m = h.a().meta().unwrap();
    assert_eq!((m.halted, m.last_seen_ms), (true, h.clock.t()));
    assert!(!b.reset_clock(&good, &to).allowed());
    assert_eq!((h.ask(&r), h.resume("resume.later")), ("halted", "allowed"));
    // The old session and grant would still be inside their time.
    assert_eq!((h.ask(&r), b.check(&g)), ("session_revoked", Some("grant_revoked")));
    assert!(h.whole());
}

#[test]
fn a_clock_reset_revives_no_used_expired_or_withdrawn_permission() {
    let h = H::new().may_reset_clock();
    let b = h.broker();
    let right = h.clock.t();
    let r = h.submit(&h.session(SUBMITTER));
    let used = h.approve(&r, json!({}));
    assert_eq!(h.ask(&with_approval(&r, &used)), "allowed");
    let unused = h.approve(&r, json!({ "id": "approval.unused" }));
    b.revoke("actor", "agent-b", "owner-1", "left").unwrap();
    h.clock.add(YEAR);
    assert_ne!(h.ask(&r), "allowed");
    h.clock.set(right + 1000);
    h.halt();
    let to = utc(h.clock.t());
    assert_eq!((b.reset_clock(&right_time(&h, &to), &to).code, h.resume("resume.later")), ("allowed", "allowed"));
    let again = h.session(SUBMITTER);
    for a in [used, unused] {
        assert_eq!(h.ask(&with(with_approval(&r, &a), json!({ "session": again.session }))), "approval_stale_epoch");
    }
    assert_eq!(h.open_as("agent-b", ANALYST, "task-2"), Err("actor_revoked"));
}

#[test]
fn a_sound_clock_cannot_be_turned_back_and_nobody_has_that_right_by_default() {
    let h = H::new().may_reset_clock();
    h.halt();
    let to = utc(h.clock.t());
    assert_eq!(h.broker().reset_clock(&right_time(&h, &to), &to).code, "clock_not_ahead");
    let h = H::new();
    jumped(&h);
    h.halt();
    let to = utc(h.clock.t());
    assert_eq!(h.broker().reset_clock(&right_time(&h, &to), &to).code, "approver_not_authorized", "the right to restart is not enough");
}

#[test]
fn a_clock_that_gives_no_number_refuses_everything_and_a_stop_still_works() {
    let h = H::new();
    let (_, r, g) = h.running();
    let at = h.clock.t();
    h.clock.set(NONE);
    assert_eq!((h.ask(&r), h.broker().check(&g)), ("clock_invalid", Some("clock_invalid")));
    h.halt();
    h.clock.set(at);
    assert_eq!(h.state(), (true, false));
    assert!(h.whole());
}

// ------------------------------------------------------------------ audit and hostile input
#[test]
fn every_call_that_changes_something_leaves_an_entry_refused_or_not_without_raw_input() {
    let h = H::new();
    let b = h.broker();
    let secret = "raw-input-hunter2";
    let count = || h.a().floor().unwrap().audit_seq;
    let before = Cell::new(count());
    let traced = |name: &str| {
        assert!(count() > before.get(), "{name} left no entry");
        before.set(count());
    };
    let s = h.session(WRITER);
    traced("open_session");
    h.open_on(&b, secret, secret, secret, 1).unwrap_err();
    traced("open_session, refused");
    let l = b.acquire_lease(&s.session, "wt-1", &sha(), MINUTE).value.unwrap();
    traced("acquire_lease");
    let held = Held { session: &s.session, worktree_id: "wt-1", fencing_token: l.fencing_token };
    b.renew_lease(held, MINUTE);
    traced("renew_lease");
    b.accept_output(held, || Ok(()));
    traced("accept_output");
    b.release_lease(held);
    traced("release_lease");
    b.release_lease(Held { worktree_id: secret, ..held });
    traced("release_lease, refused");
    let a = h.session_of("agent-a", ANALYST, "task-2");
    let r = h.read(&a);
    before.set(count());
    let g = b.authorize(&r).0.value.unwrap().grant_id;
    traced("authorize");
    h.ask(&with(r.clone(), json!({ "session": secret })));
    traced("authorize, refused");
    b.redeem(&g, &r);
    traced("redeem");
    b.redeem(secret, &r);
    traced("redeem, refused");
    b.settle(&g, &usage(1, 1, 0, 1));
    traced("settle");
    b.settle(secret, &Value::Null);
    traced("settle, refused");
    b.revoke("record", secret, "owner-1", secret).unwrap();
    traced("revoke");
    b.revoke_session(&a.session_ref, "owner-1").unwrap();
    traced("revoke_session");
    b.resume(&json!({ "secret": secret }));
    traced("resume, refused");
    b.halt("owner-1", secret).unwrap();
    traced("halt");
    b.reset_clock(&json!({ "secret": secret }), secret);
    traced("reset_clock, refused");
    assert_eq!(h.resume("resume.one"), "allowed");
    traced("resume");
    assert!(h.bodies().iter().all(|e| !e.to_string().contains(secret)));
    assert!(h.whole());
}

/// Every path to a leaf or an object.
fn paths(v: &Value, at: &str, out: &mut Vec<String>) {
    if !at.is_empty() {
        out.push(at.to_owned());
    }
    for (k, x) in v.as_object().into_iter().flatten() {
        paths(x, &if at.is_empty() { k.clone() } else { format!("{at}.{k}") }, out);
    }
}
fn all_paths(v: &Value) -> Vec<String> {
    let mut out = vec![];
    paths(v, "", &mut out);
    out
}
fn deep(n: usize) -> Value {
    (0..n).fold(json!({}), |x, _| json!({ "a": x }))
}
fn odd() -> Vec<Value> {
    vec![
        Value::Null,
        json!(""),
        json!(0),
        json!(-1),
        json!(1.5),
        json!(9_007_199_254_740_992_i64),
        json!(u64::MAX),
        json!(1e300),
        json!(true),
        json!([]),
        json!({}),
        json!("x".repeat(100_000)),
        json!("\u{202e}"),
        json!("__proto__"),
        json!(["allow"]),
        json!("owner-1"),
        json!("deploy"),
        json!("../../etc/passwd"),
        json!("2026-01-01T00:00:00Z"),
    ]
}
/// Seeded, so a failure can be repeated.
fn picker(seed: &'static str) -> impl FnMut(&[Value]) -> Value {
    let mut n = 0;
    move |l| {
        n += 1;
        l[usize::from_str_radix(&hash(&format!("{seed}:{n}"))[..8], 16).unwrap() % l.len()].clone()
    }
}

#[test]
fn no_single_change_of_an_allowed_request_turns_into_a_use_of_its_grant() {
    let h = H::new();
    let b = h.broker();
    let r = h.read(&h.session(ANALYST));
    let g = b.authorize(&r).0.value.unwrap().grant_id;
    let (mut pick, odd, mut tried) = (picker("grant"), odd(), 0);
    // These may change: they are no part of the effect. See request_binding().
    let free = ["permission.id", "permission.requested_at", "permission.expires_at", "permission.approval_digest", "session", "lease", "approval"];
    for path in all_paths(&r).iter().filter(|p| !free.contains(&p.as_str())) {
        for _ in 0..6 {
            let x = with(r.clone(), json!({ path: pick(&odd) }));
            if x == r {
                continue;
            }
            let code = b.redeem(&g, &x).code;
            assert!(["grant_mismatch", "request_malformed"].contains(&code), "{path}: {code}");
            tried += 1;
        }
    }
    assert!(tried > 80, "{tried} changes");
    assert_eq!(b.redeem(&g, &r).code, "allowed", "the refusals used nothing up");
}

#[test]
fn odd_deep_and_huge_requests_are_refused_and_each_leaves_an_audit_entry() {
    let h = H::new();
    let r = h.read(&h.session(ANALYST));
    let (mut pick, odd) = (picker("odd"), odd());
    let mut all: Vec<(Value, String)> = vec![];
    for p in all_paths(&r) {
        for _ in 0..4 {
            all.push((with(r.clone(), json!({ &p: pick(&odd) })), p.clone()));
        }
    }
    all.extend(odd.into_iter().map(|x| (x, String::new())));
    let many: Vec<_> = std::iter::repeat_n("product-snapshot/a", 200_000).collect();
    for over in [json!({ "permission": deep(100) }), json!({ "permission.paths": many }), json!({ "approval": deep(100) })] {
        all.push((with(r.clone(), over), String::new()));
    }
    let before = h.a().floor().unwrap().audit_seq;
    let mut ids = std::collections::HashSet::new();
    for (x, changed) in &all {
        let got = h.broker().authorize(x).0;
        ids.insert(got.audit_id.clone().expect(got.code));
        // Only a label, and limits that are smaller than what the role may ask for, can change without a refusal.
        let harmless = ["permission.id", "permission.max_bytes"].contains(&changed.as_str()) || changed.starts_with("permission.budget.max_");
        assert!(!got.allowed() || harmless || *x == r, "{changed} changed and it was allowed");
    }
    assert_eq!(ids.len(), all.len(), "one entry each");
    assert!(h.a().floor().unwrap().audit_seq - before >= all.len() as i64);
    assert!(h.whole());
    assert!(h.number("SELECT MAX(LENGTH(body)) FROM audit") < 4096);
}

/// What gets built is fixed by content.
#[test]
fn dependencies_have_exact_versions_content_digests_and_one_registry() {
    let mut n = 0;
    for toml in [include_str!("../Cargo.toml"), include_str!("../../dsi-policy/Cargo.toml"), include_str!("../../../Cargo.toml")] {
        let deps = toml.split("dependencies]").skip(1).flat_map(|s| s.split("\n[").next().unwrap().lines());
        for l in deps.filter(|l| l.contains('=') && !l.starts_with('#')) {
            assert!(["\"=", "workspace = true", "path = "].iter().any(|x| l.contains(x)), "not exact: {l}");
            n += usize::from(l.contains("\"="));
        }
    }
    assert!(n >= 8);
    let mut from_registry = 0;
    for p in include_str!("../../../Cargo.lock").split("[[package]]").skip(1) {
        if let Some(source) = p.lines().find(|l| l.starts_with("source")) {
            assert_eq!(source, "source = \"registry+https://github.com/rust-lang/crates.io-index\"");
            let sum = p.lines().find_map(|l| l.strip_prefix("checksum = \"")).expect("a digest").trim_end_matches('"');
            assert_eq!(sum.len(), 64);
            from_registry += 1;
        } else {
            assert!(p.contains("name = \"dsi-"), "{p}");
        }
    }
    assert!(from_registry > 10);
}

/// Port of `test/authority/denials.test.mjs`, now for every module.
#[test]
fn every_refusal_has_a_next_step_and_the_list_has_no_code_twice() {
    let mut known = dsi_policy::denials::codes();
    let n = known.len();
    known.sort_unstable();
    known.dedup();
    assert_eq!(known.len(), n);
    let mut found = std::collections::BTreeSet::new();
    let folders = [concat!(env!("CARGO_MANIFEST_DIR"), "/src"), concat!(env!("CARGO_MANIFEST_DIR"), "/../dsi-policy/src")];
    let only = ["approval.rs", "decision.rs", "paths.rs"];
    for (i, folder) in folders.iter().enumerate() {
        for f in std::fs::read_dir(folder).unwrap().map(|e| e.unwrap()) {
            let name = f.file_name().into_string().unwrap();
            if i == 0 && name != "tests.rs" || only.contains(&name.as_str()) {
                let text = std::fs::read_to_string(f.path()).unwrap();
                for call in ["deny(", "refuse(", "Deny(", "Authority(", "error(", "no(", "Some(", "code: ", "refused(", "return ", "Err("] {
                    for part in text.split(&format!("{call}\"")).skip(1) {
                        let code = part.split('"').next().unwrap();
                        if code.contains('_') && code.bytes().all(|b| b.is_ascii_lowercase() || b == b'_') {
                            found.insert(code.to_owned());
                        }
                    }
                }
            }
        }
    }
    // Two notes of the ledger about who said how an operation ended, and two faults of a program that uses the store wrongly.
    let no_refusal = ["reconciled", "resolved_by_person", "nested_transaction", "write_outside_transaction"];
    let missing: Vec<_> = found.iter().filter(|c| !known.contains(&c.as_str()) && !no_refusal.contains(&c.as_str())).collect();
    assert!(found.len() > 100, "{}", found.len());
    assert!(missing.is_empty(), "{missing:?}");
}
