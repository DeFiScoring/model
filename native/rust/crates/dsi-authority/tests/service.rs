//! The command line and the service as another program sees them. Ports `test/authority/operator.test.mjs` and adds
//! what the native processes need.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::*;
use dsi_authority::command::{SUMMARY, Surroundings, run};
use dsi_authority::service::{HOST_COMMANDS, WORKER_COMMANDS};
use dsi_contracts::process::{Program, Request as Message, call, read_message};
use dsi_contracts::{DsiError, canonical, digest};
use dsi_policy::policy::Policy;
use serde_json::{Value, json};
use std::ffi::OsString;
use std::path::Path;

/// Exit code, output and error of one command. Files are relative to the folder of this world.
fn cli_with(w: &W, argv: &[&str], input: &[u8]) -> (u8, String, String) {
    let argv: Vec<String> = argv.iter().map(|a| (*a).to_owned()).collect();
    let mut out = vec![];
    let around = Surroundings { dir: &w.path("."), input: &mut { input }, out: &mut out, clock: Some(w.clock.clock()) };
    let (exit, err) = match run(&argv, around) {
        Ok(x) => (x, String::new()),
        Err(e) => (e.kind.exit(), e.to_string()),
    };
    (exit, String::from_utf8(out).unwrap(), err)
}
fn cli(w: &W, argv: &[&str]) -> (u8, Value, String) {
    let (exit, out, err) = cli_with(w, argv, b"");
    (exit, serde_json::from_str(&out).unwrap_or(Value::Null), err)
}
fn file(w: &W, name: &str, v: &Value) {
    std::fs::write(w.path(name), v.to_string()).unwrap();
}
/// The state with its files beside it, as an operator has them.
fn world() -> W {
    let w = W::new();
    file(&w, "policy.json", &w.policy);
    let tools: serde_json::Map<_, _> = all_tools().into_iter().map(|(n, p)| (n, json!({ "version": p.version, "digest": p.digest }))).collect();
    file(&w, "tools.json", &Value::Object(tools));
    let c = &w.resume_context;
    file(
        &w,
        "context.json",
        &json!({ "purpose": c.purpose, "actor": c.actor, "task_id": c.task_id, "issue": c.issue, "repo": c.repo, "revision": c.revision, "authors": c.authors }),
    );
    w
}
fn store<'a>(w: &'a W, before: &[&'a str], after: &[&'a str]) -> Vec<&'a str> {
    let (dir, anchor) = (w.dirs.dir.to_str().unwrap(), w.dirs.anchor.to_str().unwrap());
    [before, &["--state", dir, "--anchor", anchor, "--policy", "policy.json"], after].concat()
}
fn line(id: &str, command: &str, input: &Value) -> String {
    let m = json!({
        "schema": "dsi.process-request.v1", "id": id, "command": command, "revision": null, "input": input, "input_digest": digest(input).unwrap(), "deadline_ms": 5000,
    });
    canonical(&m).unwrap() + "\n"
}
/// One question to a service of its own, as after a restart of the service between any two questions.
fn ask(w: &W, who: &str, command: &str, input: Value) -> Result<Value, String> {
    let (exit, out, err) = cli_with(w, &store(w, &["serve", who], &["--tools", "tools.json"]), line("one", command, &input).as_bytes());
    assert_eq!((exit, err.as_str()), (0, ""));
    let mut out = out.as_bytes();
    let answer = read_message(&mut out, "process-response").unwrap().unwrap();
    assert!(out.is_empty());
    if answer["error"].is_null() { Ok(answer["output"].clone()) } else { Err(answer["error"]["code"].as_str().unwrap().to_owned()) }
}
fn no(code: &str) -> Result<Value, String> {
    Err(code.to_owned())
}

fn model_request(operation: &str, purpose: &str, statement: &Value) -> dsi_policy::decision::Request {
    let subject = digest(statement).unwrap();
    dsi_policy::decision::Request {
        operation: operation.into(),
        audience: "models".into(),
        purpose: purpose.into(),
        input_digest: subject.clone(),
        subject_digest: subject,
        patch_digest: None,
        ..request()
    }
}

#[test]
fn model_approval_only_records_the_signed_local_effect() {
    let w = world();
    let admission = json!({"schema": "dsi.model-admission.v1", "profile": d("artifact profile"), "use": "local_trial"});
    let qualification = json!({"schema": "dsi.model-qualification.v2", "profile": d("artifact profile"), "task_kind": "protocol_intelligence",
        "evidence": [d("eligible evaluation")], "version": 1});
    for (operation, purpose, statement) in [("model_admit", "local_trial", admission), ("model_qualify", "specialist_qualification", qualification)] {
        let r = model_request(operation, purpose, &statement);
        let request = r.to_value();
        let e = w.approve(&r);
        let begin = |request: Value, envelope: Value| ask(&w, "host", "operation.begin", json!({"request": request, "envelope": envelope, "asks": true}));
        let standing = || ask(&w, "host", "operation.standing", json!({"request": request}));
        assert_eq!(standing(), no("not_recorded"));
        assert_eq!(begin(with(request.clone(), json!({"audience": "operations"})), e.clone()), no("request_malformed"));
        assert_eq!(begin(with(request.clone(), json!({"purpose": "delivery"})), e.clone()), no("request_malformed"));
        assert_eq!(begin(with(request.clone(), json!({"input_digest": d("changed"), "subject.digest": d("changed")})), e.clone()), no("input_changed"));
        let authors = dsi_policy::decision::Request { authors: vec!["owner-1b".into()], ..r.clone() };
        let signed_by_author = w.approve(&authors);
        assert_eq!(begin(authors.to_value(), signed_by_author.clone()), no("reviewer_is_author"));
        assert_eq!(begin(request.clone(), signed_by_author), no("author_unknown"));
        let unrelated_reviewer = w.sign(&r, By { id: "writer-human", role: WRITER, ..By::default() });
        assert_eq!(begin(request.clone(), unrelated_reviewer), no("reviewer_not_allowed"));
        let denied = w.sign(&r, By { d: json!({"outcome": "deny"}), ..By::default() });
        assert_eq!(begin(request.clone(), denied), no("not_allowed"));
        assert_eq!(ask(&w, "worker", "operation.begin", json!({"request": request, "envelope": e, "asks": true})), no("unknown_command"));
        let started = begin(request.clone(), e.clone()).unwrap();
        assert_eq!(started["accepted"]["assurance"], "human-approval");
        assert_eq!(begin(request.clone(), e.clone()).unwrap()["state"], "in_progress");
        let ticket = &started["ticket"];
        ask(&w, "host", "operation.confirm", json!({"ticket": ticket})).unwrap();
        assert_eq!(
            ask(&w, "host", "operation.finish", json!({"ticket": ticket, "state": "done", "result_digest": d("one effect"), "code": null})).unwrap()["state"],
            "done"
        );
        assert_eq!(begin(request.clone(), e).unwrap()["state"], "already_done");
        assert_eq!(standing().unwrap()["standing"], true);
        w.clock.add(10 * MINUTE);
        assert_eq!(standing(), no("decision_expired"));
    }
}

#[test]
fn dataset_use_only_records_the_signed_research_effect() {
    let w = world();
    let r = dsi_policy::decision::Request {
        audience: "datasets".into(),
        ..model_request("dataset_use", "dataset_research", &json!({"manifest": d("dataset"), "notice": d("generation one")}))
    };
    let req = r.to_value();
    let envelope = w.approve(&r);
    let begin = |request: Value, envelope: Value| ask(&w, "host", "operation.begin", json!({"request": request, "envelope": envelope, "asks": false}));
    let standing = |request: Value| ask(&w, "host", "operation.standing", json!({"request": request}));
    assert_eq!(begin(with(req.clone(), json!({"purpose": "training"})), envelope.clone()), no("request_malformed"));
    assert_eq!(begin(with(req.clone(), json!({"audience": "models"})), envelope.clone()), no("request_malformed"));
    assert_eq!(begin(with(req.clone(), json!({"input_digest": d("changed"), "subject.digest": d("changed")})), envelope.clone()), no("input_changed"));
    let authored = dsi_policy::decision::Request { authors: vec!["owner-1b".into()], ..r.clone() };
    assert_eq!(begin(authored.to_value(), w.approve(&authored)), no("reviewer_is_author"));
    let started = begin(req.clone(), envelope.clone()).unwrap();
    let ticket = &started["ticket"];
    ask(&w, "host", "operation.confirm", json!({"ticket": ticket})).unwrap();
    let ended = ask(&w, "host", "operation.finish", json!({"ticket": ticket, "state": "done", "result_digest": d("dataset evidence"), "code": null}));
    assert_eq!(ended.unwrap()["state"], "done");
    assert_eq!(begin(req.clone(), envelope).unwrap()["state"], "already_done");
    assert_eq!(standing(req.clone()).unwrap()["standing"], true);
    assert_eq!(standing(with(req.clone(), json!({"actor": "owner-2"}))), no("wrong_actor"));

    let unchecked = dsi_policy::decision::Request {
        audience: "datasets".into(),
        ..model_request("dataset_use", "dataset_research", &json!({"manifest": d("another dataset"), "notice": d("generation one")}))
    };
    let started = begin(unchecked.to_value(), w.approve(&unchecked)).unwrap();
    let done = json!({"ticket": started["ticket"], "state": "done", "result_digest": d("unchecked"), "code": null});
    assert_eq!(ask(&w, "host", "operation.finish", done).unwrap()["state"], "unknown");
    assert_eq!(standing(unchecked.to_value()), no("not_recorded"));

    w.clock.add(10 * MINUTE);
    assert_eq!(standing(req.clone()), no("decision_expired"));
    w.halt();
    assert_eq!(standing(req.clone()), no("halted"));
    assert_eq!(w.resume(), "allowed");
    assert_eq!(standing(req), no("authority_epoch_changed"));
}

#[test]
fn a_withdrawn_subject_cannot_keep_a_pending_scoped_decision() {
    let w = world();
    for (operation, purpose, audience) in
        [("dataset_use", "dataset_research", "datasets"), ("model_admit", "local_trial", "models"), ("model_qualify", "specialist_qualification", "models")]
    {
        let r = dsi_policy::decision::Request { audience: audience.into(), ..model_request(operation, purpose, &json!({"synthetic_subject": operation})) };
        let request = r.to_value();
        let envelope = w.approve(&r);
        let verify = || ask(&w, "host", "decision.verify", json!({"request": request, "envelope": envelope}));
        assert!(verify().is_ok());
        let begun = ask(&w, "host", "operation.begin", json!({"request": request, "envelope": envelope, "asks": true})).unwrap();
        let ticket = &begun["ticket"];
        let check = || ask(&w, "host", "operation.check", json!({"ticket": ticket}));
        assert!(check().is_ok());
        w.revoke("record-digest", &r.subject_digest);
        assert_eq!(verify(), no("decision_revoked"));
        assert_eq!(check(), no("decision_revoked"));
        assert_eq!(ask(&w, "host", "operation.confirm", json!({"ticket": ticket})), no("decision_revoked"));
        let finish = json!({"ticket": ticket, "state": "done", "result_digest": d("unchecked"), "code": null});
        assert_eq!(ask(&w, "host", "operation.finish", finish).unwrap()["state"], "unknown");
        assert_eq!(ask(&w, "host", "operation.standing", json!({"request": request})), no("not_recorded"));
    }
}

#[test]
fn an_old_anchor_keeps_completed_standing_without_resuming_an_unbound_ticket() {
    let w = world();
    let request = |name| dsi_policy::decision::Request {
        audience: "datasets".into(),
        ..model_request("dataset_use", "dataset_research", &json!({"synthetic_subject": name}))
    };
    let begin = |r: &dsi_policy::decision::Request| {
        ask(&w, "host", "operation.begin", json!({"request": r.to_value(), "envelope": w.approve(r), "asks": true})).unwrap()
    };
    let completed = request("completed");
    let first = begin(&completed);
    let ticket = &first["ticket"];
    ask(&w, "host", "operation.confirm", json!({"ticket": ticket})).unwrap();
    ask(&w, "host", "operation.finish", json!({"ticket": ticket, "state": "done", "result_digest": d("old result"), "code": null})).unwrap();
    let pending = begin(&request("pending"));
    let rows = || dsi_authority::copy::tables(&w.dirs).unwrap().0.remove("anchor.operation_subjects").map(|rows| rows.len());
    assert_eq!(rows(), Some(2));

    // The old layout kept outcomes and tickets, but had no subject table.
    w.edit_anchor("DROP TABLE operation_subjects");
    assert_eq!(rows(), None);
    let check = |ticket: &Value| ask(&w, "host", "operation.check", json!({"ticket": ticket}));
    assert_eq!(check(&pending["ticket"]), no("authentication_missing"));
    assert_eq!(ask(&w, "host", "operation.standing", json!({"request": completed.to_value()})).unwrap()["standing"], true);
    let fresh = begin(&request("fresh"));
    assert_eq!(rows(), Some(1));
    assert!(check(&fresh["ticket"]).is_ok());
    assert_eq!(check(&pending["ticket"]), no("authentication_missing"));
}
fn session_request(w: &W, actor: &str, role: &str, purpose: &str, signer: &str, nonce: &str) -> Value {
    let s = json!({
        "schema": "dsi.session-request.v1", "actor": actor, "role": role, "purpose": purpose, "task_id": "task-1", "ttl_ms": MINUTE, "nonce": d(nonce),
        "issued_at": utc(w.clock.t()), "authority_epoch": w.a().meta().unwrap().epoch,
    });
    dsi_policy::envelope::seal(dsi_policy::envelope::SESSION_REQUEST, &s, &format!("key-{signer}"), &w.keys[signer]).unwrap()
}
fn reviewer(w: &W, nonce: &str) -> Opened {
    let s = ask(w, "worker", "session.open", json!({ "envelope": session_request(w, "model-reviewer", REVIEWER, "review", "model", nonce) })).unwrap();
    Opened { session: s["session"].as_str().unwrap().into(), session_ref: s["session_ref"].as_str().unwrap().into(), task_id: "task-1".into() }
}
fn read_request(w: &W, s: &Opened) -> Value {
    let p = Policy::shipped();
    assert!(p.roles[REVIEWER].purposes.iter().any(|x| x == "review"));
    let tool = &all_tools()["repo-reader"];
    let t = w.clock.t();
    json!({ "session": s.session, "lease": null, "approval": null, "permission": {
        "schema": "dsi.permission.v1", "id": "request.one", "actor": { "id": "model-reviewer", "role": REVIEWER, "kind": "model" }, "task_id": s.task_id,
        "purpose": "review", "operation": "repo_read", "tool": { "name": "repo-reader", "version": tool.version, "digest": tool.digest }, "inputs": [],
        "paths": ["product-snapshot/src/index.js"], "host": null, "max_bytes": 1000,
        "budget": { "max_steps": 1, "max_wall_ms": 1000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0 },
        "approval_digest": null, "requested_at": utc(t), "expires_at": utc(t + MINUTE),
    } })
}

// ------------------------------------------------------------------ operator
#[test]
fn status_shows_open_work_with_the_next_step_and_changes_nothing() {
    let w = world();
    let r = request();
    let e = w.approve(&r);
    assert_eq!(w.run(&e, &r, &mut Target { fail_after: true, silent: true, ..Target::default() }), "unknown:synthetic_failure");
    let before = w.a().meta().unwrap().generation;
    let (exit, rep, _) = cli(&w, &store(&w, &["status"], &[]));
    assert_eq!((exit, &rep["open"][0]["state"], &rep["open"][0]["next"]), (1, &json!("unknown"), &json!("reconcile_or_resolve")));
    assert_eq!((&rep["qualified"], &rep["audit"]["ok"], w.a().meta().unwrap().generation), (&json!(false), &json!(true), before));
    let key = rep["open"][0]["op_key"].as_str().unwrap().to_owned();
    // A person states the outcome. Without the signature the command only says what has to be signed.
    let args = store(&w, &["resolve", &key, "done"], &["--context", "context.json"]);
    let (exit, to_sign, _) = cli(&w, &args);
    assert_eq!((exit, w.a().meta().unwrap().generation), (0, before));
    let asked = dsi_policy::decision::Request::from_value(&to_sign["request"]).unwrap();
    file(&w, "decision.json", &w.approve(&asked));
    let signed = [args.as_slice(), &["--decision", "decision.json"]].concat();
    assert_eq!((cli(&w, &signed).0, cli(&w, &store(&w, &["status"], &[])).0), (0, 0));
    // The effect may be somebody else's work: a withdrawn key puts it on the list.
    assert_eq!(cli(&w, &store(&w, &["revoke", "signing-key", "key-people"], &["--by", "op", "--reason", "stolen"])).0, 0);
    let (exit, rep, _) = cli(&w, &store(&w, &["status"], &[]));
    assert_eq!((exit, rep["doubtful"].as_array().unwrap().contains(&json!(key))), (1, true));
}

#[test]
fn check_policy_names_the_place_and_never_the_value() {
    let w = world();
    assert_eq!(cli(&w, &["check-policy", "policy.json"]).0, 0);
    file(&w, "p.json", &with(w.policy.clone(), json!({ "environment": "production" })));
    let (exit, v, _) = cli(&w, &["check-policy", "p.json"]);
    assert_eq!((exit, &v["ok"], v.to_string().contains("production")), (3, &json!(false), false));
    std::fs::write(w.path("p.json"), r#"{"password": "hunter2hunter2"#).unwrap();
    let (exit, _, err) = cli(&w, &["check-policy", "p.json"]);
    // The codes of the JavaScript version.
    assert_eq!((exit, err.contains("hunter2"), err.contains("file_is_not_json")), (2, false, true), "{err}");
    std::fs::write(w.path("p.json"), "[".repeat(2_000_000)).unwrap();
    assert_eq!(cli(&w, &["check-policy", "p.json"]).0, 2);
    assert_eq!(cli(&w, &["check-policy", "none"]).0, 6);
}

#[test]
fn a_mistake_in_the_command_line_is_refused_and_does_nothing() {
    let w = world();
    let before = w.a().meta().unwrap().generation;
    let s = |b: &[&'static str], a: &[&'static str]| store(&w, b, a).iter().map(|x| (*x).to_owned()).collect::<Vec<_>>();
    let cases = [
        vec![],
        s(&["approve"], &[]),
        s(&["status", "more"], &[]),
        s(&["status"], &["--polcy", "policy.json"]),
        s(&["status"], &["--policy", "policy.json"]),
        s(&["status"], &["--reason", "x"]),
        s(&["status"], &["--by"]),
        s(&["halt"], &["--by", "op", "--reason", "x"]),
        s(&["revoke", "actor", "model-writer"], &["--by", "Not A Name", "--reason", "x"]),
        s(&["revoke", "actor", "model-writer"], &["--by", "op"]),
        s(&["resolve", "x", "unknown"], &["--context", "context.json"]),
        s(&["resume"], &[]),
        s(&["resume"], &["--context", "policy.json"]),
        s(&["serve", "admin"], &["--tools", "tools.json"]),
        s(&["serve", "worker"], &[]),
        s(&["serve", "worker"], &["--tools", "policy.json"]),
    ];
    for c in cases {
        let argv: Vec<&str> = c.iter().map(String::as_str).collect();
        assert_eq!(cli(&w, &argv).0, 2, "{c:?}");
    }
    let (_, _, err) = cli(&w, &["status"]);
    assert!(err.contains("state_anchor_and_policy_required"), "{err}");
    assert_eq!(cli(&w, &store(&w, &["revoke", "weather", "x"], &["--by", "op", "--reason", "x"])).0, 3);
    assert_eq!((w.a().meta().unwrap().generation, w.a().stopping()), (before, false));
    assert_eq!((cli(&w, &["explain", "halted"]).0, cli(&w, &["explain", "hunter2"]).0), (0, 2));
    for action in ["check-policy", "status", "init", "halt", "revoke", "resume", "reset-clock", "resolve", "adopt-policy", "serve", "explain"] {
        assert!(SUMMARY.contains(action), "{action}");
    }
}

#[test]
fn an_operator_stops_everything_and_only_a_signature_starts_it_again() {
    let w = world();
    let s = reviewer(&w, "a");
    let (dir, anchor) = (w.dirs.dir.to_str().unwrap(), w.dirs.anchor.to_str().unwrap());
    let halt = ["halt", "--state", dir, "--anchor", anchor, "--by", "op", "--reason", "drill"];
    let (exit, v, _) = cli(&w, &halt);
    assert_eq!((exit, &v["halted"], v["audit_id"].is_string()), (0, &json!(true), true));
    assert_eq!(ask(&w, "worker", "authorize", json!({ "request": read_request(&w, &s) })), no("halted"));
    assert_eq!(cli(&w, &store(&w, &["status"], &[])).0, 1);
    let args = store(&w, &["resume"], &["--context", "context.json"]);
    let (_, to_sign, _) = cli(&w, &args);
    let asked = dsi_policy::decision::Request::from_value(&to_sign["request"]).unwrap();
    // A decision about something else, the decision of a model, and none that is signed at all.
    for bad in [w.approve(&request()), w.sign(&asked, By { id: "model-reviewer", role: REVIEWER, kind: "model", signer: "model", ..By::default() }), json!({})]
    {
        file(&w, "decision.json", &bad);
        assert_ne!(cli(&w, &[args.as_slice(), &["--decision", "decision.json"]].concat()).0, 0);
        assert!(w.a().meta().unwrap().halted);
    }
    file(&w, "decision.json", &w.approve(&asked));
    let signed = [args.as_slice(), &["--decision", "decision.json"]].concat();
    assert_eq!((cli(&w, &signed).0, cli(&w, &store(&w, &["status"], &[])).0), (0, 0));
    // It counts once, and the session of before the stop stays closed.
    assert_ne!(cli(&w, &signed).0, 0);
    assert!(ask(&w, "worker", "authorize", json!({ "request": read_request(&w, &s) })).is_err());
}

#[test]
fn a_halt_on_a_store_that_does_not_open_still_refuses_everything() {
    let mut w = world();
    let r = w.open();
    w.st.close();
    std::fs::write(w.dirs.dir.join("authority.sqlite"), "damaged").unwrap();
    let (dir, anchor) = (w.dirs.dir.to_str().unwrap().to_owned(), w.dirs.anchor.to_str().unwrap().to_owned());
    let (exit, v, err) = cli(&w, &["halt", "--state", &dir, "--anchor", &anchor, "--by", "op", "--reason", "x"]);
    assert_eq!((exit, v, err.contains("not recorded")), (6, Value::Null, true), "it does not claim to have worked: {err}");
    assert!(r.stopping(), "and a process that is still running is stopped");
    let (exit, _, err) = cli(&w, &["halt", "--state", &dir, "--anchor", "/nonexistent/dsi", "--by", "op", "--reason", "x"]);
    assert_eq!((exit, err.contains("NOT STOPPED")), (6, true));
}

#[test]
fn a_new_authority_starts_only_where_none_is_and_a_new_policy_needs_a_signature() {
    let w = world();
    assert_ne!(cli(&w, &store(&w, &["init"], &[])).0, 0, "one is there already");
    for d in ["s", "a"] {
        std::fs::create_dir(w.path(d)).unwrap();
    }
    let fresh = |action: &'static str| {
        ["--state", "s", "--anchor", "a", "--policy", "policy.json"].iter().fold(vec![action], |mut v, x| {
            v.push(x);
            v
        })
    };
    assert_eq!((cli(&w, &fresh("init")).0, cli(&w, &fresh("status")).0, cli(&w, &fresh("init")).0 == 0), (0, 0, false));
    // The next trust policy.
    let mut next = with(w.policy.clone(), json!({ "epoch": 2 }));
    next["principals"]["tool-security"]["status"] = json!("withdrawn");
    file(&w, "next.json", &next);
    let args = store(&w, &["adopt-policy", "next.json"], &["--context", "context.json"]);
    let (_, to_sign, err) = cli(&w, &args);
    assert_eq!(err, "");
    file(&w, "decision.json", &w.approve(&dsi_policy::decision::Request::from_value(&to_sign["request"]).unwrap()));
    assert_eq!(cli(&w, &[args.as_slice(), &["--decision", "decision.json"]].concat()).0, 0);
    assert_ne!(cli(&w, &store(&w, &["status"], &[])).0, 0, "the old file does not open it any more");
    let (exit, v, _) = cli(&w, &store(&w, &["status"], &[]).iter().map(|x| if *x == "policy.json" { "next.json" } else { x }).collect::<Vec<_>>());
    assert_eq!((exit, &v["trust_epoch"]), (0, &json!(2)));
}

// ------------------------------------------------------------------ service
#[test]
fn an_agent_gets_one_permission_for_one_use_through_the_service() {
    let w = world();
    let s = reviewer(&w, "a");
    let r = read_request(&w, &s);
    let given = ask(&w, "worker", "authorize", json!({ "request": r })).unwrap();
    assert_eq!((&given["grant"]["operation"], &given["decision"]["outcome"]), (&json!("repo_read"), &json!("allow")));
    let g = &given["grant"]["grant_id"];
    assert!(ask(&w, "worker", "check", json!({ "grant_id": g })).is_err(), "not redeemed yet");
    let other = with(r.clone(), json!({ "permission.max_bytes": 999 }));
    assert_eq!(ask(&w, "worker", "redeem", json!({ "grant_id": g, "request": other })), no("grant_mismatch"));
    assert_eq!(ask(&w, "worker", "redeem", json!({ "grant_id": g, "request": r })).unwrap()["operation"], "repo_read");
    assert_eq!(ask(&w, "worker", "redeem", json!({ "grant_id": g, "request": r })), no("grant_not_issued"));
    assert_eq!(ask(&w, "worker", "check", json!({ "grant_id": g })), Ok(json!({ "active": true })));
    assert!(ask(&w, "worker", "settle", json!({ "grant_id": g, "usage": usage(1, 10, 0, 5) })).is_ok());
    assert!(ask(&w, "worker", "check", json!({ "grant_id": g })).is_err());
    // A reviewer does not write, so it gets no lease.
    let lease = json!({ "session": s.session, "worktree_id": "wt-1", "base_sha": sha(), "ttl_ms": MINUTE });
    assert_eq!(ask(&w, "worker", "lease.acquire", lease), no("operation_not_allowed"));
}

#[test]
fn nobody_gets_a_session_or_an_operation_through_the_wrong_door() {
    let w = world();
    // Another key, no signature, and an unsigned wish for a session.
    for e in [session_request(&w, "model-reviewer", REVIEWER, "review", "tool", "a"), json!({}), Value::Null] {
        assert_eq!(ask(&w, "worker", "session.open", json!({ "envelope": e })), no("session_signature"));
    }
    let unsigned = json!({ "actor": "model-reviewer", "role": REVIEWER, "purpose": "review", "task_id": "task-1", "ttl_ms": MINUTE });
    assert_eq!(ask(&w, "worker", "session.open", unsigned), no("request_malformed"));
    for c in HOST_COMMANDS {
        assert_eq!(ask(&w, "worker", c, json!({})), no("unknown_command"), "{c}");
        assert_eq!(ask(&w, "host", c, json!({})), no("request_malformed"), "{c}");
    }
    // What only an operator does has no command at all.
    for c in ["halt", "resume", "revoke", "clock.reset", "trust.update", "operation.resolve", "session.open.unsigned", ""] {
        assert!(!WORKER_COMMANDS.contains(&c) && !HOST_COMMANDS.contains(&c), "{c}");
    }
    assert_eq!(ask(&w, "host", "resume", json!({})), no("unknown_command"));
    // One field too many refuses the message.
    for c in WORKER_COMMANDS {
        assert_eq!(ask(&w, "worker", c, json!({ "as": "owner-1" })), no("request_malformed"), "{c}");
    }
}

#[test]
fn a_service_performs_one_effect_for_one_signed_decision() {
    let w = world();
    let r = request();
    let e = w.approve(&r);
    let input = json!({ "request": r.to_value(), "envelope": e, "asks": false });
    let v = json!({ "request": r.to_value(), "envelope": e });
    assert_eq!(ask(&w, "host", "decision.verify", v.clone()).unwrap()["reviewer"], "owner-1");
    assert_eq!(ask(&w, "host", "operation.outcome", json!({ "request": r.to_value() })).unwrap()["state"], Value::Null);
    let b = ask(&w, "host", "operation.begin", input.clone()).unwrap();
    assert_eq!((&b["state"], &b["accepted"]["decision"]["decided_by"]["id"]), (&json!("started"), &json!("owner-1")));
    let t = &b["ticket"];
    let again = ask(&w, "host", "operation.begin", input.clone()).unwrap();
    assert_eq!((&again["state"], again.get("ticket")), (&json!("in_progress"), None), "no second ticket");
    assert_eq!(ask(&w, "host", "operation.check", json!({ "ticket": t })), Ok(json!({ "active": true })));
    let forged = with(t.clone(), json!({ "token": "0".repeat(64) }));
    assert!(ask(&w, "host", "operation.check", json!({ "ticket": forged })).is_err());
    let end = |t: &Value, state: &str| json!({ "ticket": t, "state": state, "result_digest": d("result"), "code": null });
    assert!(ask(&w, "host", "operation.finish", end(&forged, "done")).is_err());
    assert_eq!(ask(&w, "host", "operation.finish", end(t, "started")), no("request_malformed"));
    assert_eq!(ask(&w, "host", "operation.finish", end(t, "done")), Ok(json!({ "state": "done" })));
    assert_eq!(
        ask(&w, "host", "operation.begin", input).unwrap(),
        json!({ "state": "already_done", "op_key": r.operation_key(), "result_digest": d("result") })
    );
    assert_eq!(ask(&w, "host", "operation.standing", json!({ "request": r.to_value() })), Ok(json!({ "standing": true })));
    w.revoke("actor", "owner-1");
    assert_eq!(ask(&w, "host", "operation.standing", json!({ "request": r.to_value() })), no("reviewer_withdrawn"));
    assert!(ask(&w, "host", "decision.verify", v).is_err());
}

#[test]
fn only_a_reviewer_who_can_still_sign_is_chosen() {
    let w = world();
    let standing = |w: &W, id: &str| ask(w, "host", "reviewer.standing", json!({ "reviewer": id }));
    assert_eq!(standing(&w, "owner-1"), Ok(json!({ "reviewer": "owner-1", "active": true, "trust_epoch": 1 })));
    assert_eq!(standing(&w, "nobody-1"), no("reviewer_unknown"));
    assert_eq!(ask(&w, "host", "reviewer.standing", json!({ "reviewer": null })), no("request_malformed"));
    // The person is withdrawn, whichever of the accounts was named.
    w.revoke("actor", "owner-1b");
    assert_eq!(standing(&w, "owner-1"), no("reviewer_withdrawn"));
    assert!(standing(&w, "owner-2").is_ok());
    w.revoke("signing-key", "key-people");
    assert_eq!(standing(&w, "owner-2"), no("key_withdrawn"));
    // The key is over, and a stop.
    let w = world();
    w.clock.add(31 * 24 * 60 * MINUTE);
    assert_eq!(standing(&w, "owner-1"), no("key_withdrawn"));
    let w = world();
    w.a().announce_stop().unwrap();
    assert_eq!(standing(&w, "owner-1"), no("halted"));
}

#[test]
fn a_probe_after_a_crash_states_the_outcome_but_not_before_the_time_is_over() {
    let w = world();
    let r = request();
    let begin = json!({ "request": r.to_value(), "envelope": w.approve(&r), "asks": false });
    assert_eq!(ask(&w, "host", "operation.begin", begin).unwrap()["state"], "started");
    let found = |f: &str| json!({ "op_key": r.operation_key(), "found": f, "by": "host-1" });
    assert_eq!(ask(&w, "host", "operation.reconcile", found("not_done")).unwrap(), json!({ "state": null, "wait": true }));
    w.clock.add(MINUTE);
    assert_eq!(ask(&w, "host", "operation.reconcile", found("not_done")).unwrap(), json!({ "state": "not_done", "wait": false }));
    assert_eq!(ask(&w, "host", "operation.reconcile", found("started")), no("request_malformed"));
}

#[test]
fn a_stream_answers_in_order_and_ends_at_the_first_message_that_it_cannot_trust() {
    let w = world();
    let args = store(&w, &["serve", "worker"], &["--tools", "tools.json"]);
    let good = line("a", "status", &json!({})) + &line("b", "explain", &json!({ "code": "halted" })) + &line("c", "nothing", &json!({}));
    let (exit, out, _) = cli_with(&w, &args, good.as_bytes());
    let ids: Vec<Value> = out.lines().map(|l| serde_json::from_str::<Value>(l).unwrap()["id"].take()).collect();
    assert_eq!((exit, ids), (0, vec![json!("a"), json!("b"), json!("c")]));
    let changed = line("a", "status", &json!({})).replace("\"input\":{}", "\"input\":{\"x\":1}");
    for bad in
        [changed, "{}\n".into(), "secret=hunter2\n".into(), line("a", "status", &json!({})).trim_end().to_owned(), line("a", "status", &json!({})).repeat(2)]
    {
        let (exit, out, err) = cli_with(&w, &args, (bad.clone() + &line("z", "status", &json!({}))).as_bytes());
        assert_eq!((exit, out.contains("\"z\""), err.contains("hunter2")), (2, false, false), "{bad}");
    }
}

#[test]
fn the_program_works_as_a_process_of_its_own_and_an_older_policy_does_not_open_it() {
    let w = W::with(dsi_authority::store::system_clock()().unwrap(), |p| {
        for i in p["issuers"].as_object_mut().unwrap().values_mut() {
            i["keys"][0]["not_after"] = json!("2100-01-01T00:00:00Z");
        }
    });
    file(&w, "policy.json", &w.policy);
    file(&w, "tools.json", &json!({}));
    let path = Path::new(env!("CARGO_BIN_EXE_dsi-authority"));
    let one = |policy: &str| -> Result<Value, DsiError> {
        let mut args = store(&w, &["serve", "worker"], &["--tools", "tools.json"]);
        args.iter_mut().filter(|a| **a == "policy.json").for_each(|a| *a = policy);
        let args: Vec<OsString> = args.into_iter().map(OsString::from).collect();
        let m = Message { id: "one".into(), command: "status".into(), revision: None, input: json!({}), deadline_ms: 20_000 };
        call(&Program { path, args: &args, env: &[], dir: &w.path(".") }, &m)
    };
    assert_eq!(one("policy.json").unwrap()["halted"], false);
    file(&w, "other.json", &with(w.policy.clone(), json!({ "epoch": 2 })));
    assert!(one("other.json").is_err());
}

/// Whoever stole a key also has what it opened.
#[test]
fn a_session_ends_with_the_key_that_opened_it_also_in_the_middle_of_work() {
    type End = fn(&W);
    let adopt: End = |w| {
        let mut next = w.policy.clone();
        next["epoch"] = json!(2);
        next["issuers"]["issuer-model"]["keys"][0]["status"] = json!("withdrawn");
        let (next, c) = (dsi_policy::trust::Trust::from_value(&next).unwrap(), context("task.policy"));
        let e = w.approve(&dsi_authority::ledger::Ledger::policy_update(&next, &c));
        w.ledger().adopt_policy(next, &e, &c).unwrap();
    };
    let ends: [(End, &str); 3] = [
        (|w| w.revoke("signing-key", "key-model"), "session_key_revoked"),
        (|w| w.revoke("actor", "issuer-model"), "session_key_revoked"),
        (adopt, "trust_policy_changed"),
    ];
    for (end, why) in ends {
        let w = world();
        let l = w.ledger();
        let b = w.broker(&l);
        let opened = b.open_session_signed(&l, &session_request(&w, "model-reviewer", REVIEWER, "review", "model", "a")).value.unwrap();
        let s = Opened { session: opened.token, session_ref: opened.session_ref, task_id: "task-1".into() };
        let r = read_request(&w, &s);
        let grant = |n: &str| b.authorize(&with(r.clone(), json!({ "permission.id": n }))).0;
        let (running, waiting) = (grant("request.a").value.unwrap().grant_id, grant("request.b").value.unwrap().grant_id);
        assert_eq!(b.redeem(&running, &r).code, "allowed");
        // The key of somebody else changes nothing.
        w.revoke("signing-key", "key-security");
        assert_eq!(b.check(&running), None);
        end(&w);
        assert_eq!(b.check(&running), Some(why), "running work stops");
        assert_eq!((b.redeem(&waiting, &r).code, grant("request.c").code), (why, why));
        assert_eq!(b.acquire_lease(&s.session, "wt-1", &sha(), MINUTE).code, why);
        // What was spent stays spent.
        assert_eq!(b.settle(&running, &usage(1, 10, 0, 5)).code, "allowed");
        assert!(w.whole());
    }
}

#[test]
fn a_session_does_not_outlive_the_validity_of_its_key() {
    let w = W::with(T0, |p| p["issuers"]["issuer-model"]["keys"][0]["not_after"] = json!(utc(T0 + 30_000)));
    let l = w.ledger();
    let b = w.broker(&l);
    let opened = b.open_session_signed(&l, &session_request(&w, "model-reviewer", REVIEWER, "review", "model", "a")).value.unwrap();
    let s = Opened { session: opened.token, session_ref: opened.session_ref, task_id: "task-1".into() };
    let ask = || b.authorize(&read_request(&w, &s)).0.code;
    w.clock.add(29_999);
    assert_eq!(ask(), "allowed");
    w.clock.add(1);
    assert_eq!(ask(), "session_expired");
}
