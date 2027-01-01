//! The service for other programs. The stub stands in for the jail, see `in_jail.rs` for the real one.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::people::{REPO, new_key, with};
use common::{CANARY, FIX, Stub, World, actor, file, good, plan, prints};
use dsi_authority::broker::{Pin, Tools};
use dsi_authority::ledger::Ledger;
use dsi_contracts::canonical::digest;
use dsi_contracts::process::Request;
use dsi_policy::trust::Trust;
use dsi_review::command::run;
use dsi_review::service::{Service, Verifier};
use ed25519_dalek::pkcs8::EncodePrivateKey;
use serde_json::{Value, json};
use std::fs::{self, Permissions};
use std::os::unix::fs::{PermissionsExt, symlink};

fn tools(digest: &str) -> Tools {
    [("sandbox-runner".to_owned(), Pin { version: "1".into(), digest: digest.repeat(64) })].into()
}
fn verifier(w: &World, stub: Stub) -> Verifier<Stub> {
    Verifier { jail: stub, actor: actor("agent-b"), key: w.keys["agent-b"].clone(), plan: plan(), repo: w.repo.path() }
}
fn order(w: &World, content: &str) -> Value {
    let c = w.candidate(vec![file("src/clamp.sh", content)]);
    let who = w.who("agent-b");
    json!({ "session": who.session, "purpose": who.purpose, "task": w.task, "candidate": c.to_value(), "author": actor("agent-a"), "reviews": w.reviews(&c) })
}
fn draft(w: &World, order: &Value, found: &Value) -> Value {
    json!({
        "task": w.task, "candidate": order["candidate"], "envelope": found["envelope"], "risks": found["risks"], "title": "Respect the lower bound", "rationale": "clamp ignored lo.",
        "reproduction": "Run the tests.", "rollback": "Revert the commit.", "repo": REPO, "base_branch": "main",
    })
}
fn message(command: &str, input: Value) -> Request {
    Request { id: "one".into(), command: command.into(), revision: None, input, deadline_ms: 60_000 }
}
/// The answer, or the code of the refusal.
fn ask(s: &Service<Stub>, command: &str, input: Value) -> Result<Value, String> {
    s.answer(&message(command, input)).map_err(|e| e.code)
}
macro_rules! service {
    ($s:ident, $w:ident, $tools:expr, $verifier:expr) => {
        let l = $w.w.ledger();
        let now = || $w.now();
        let $s = Service::new(&l, $tools, &now, $verifier);
    };
}

#[test]
fn another_program_gets_a_signed_receipt_and_a_draft_for_exactly_its_bytes() {
    let w = World::new();
    service!(s, w, tools("7"), Some(verifier(&w, Stub::new(good))));
    let o = order(&w, FIX);
    let v = ask(&s, "verify", o.clone()).unwrap();
    assert_eq!((&v["result"], &v["findings"], &v["risks"]), (&json!("passed"), &json!({}), &json!([])));
    assert_eq!((&v["envelope"]["receipt"]["verifier"], &v["envelope"]["receipt"]["subject"]["digest"]), (&actor("agent-b"), &v["candidate_digest"]));
    // A second process, without a key, builds the draft.
    service!(office, w, Tools::new(), None);
    let d = draft(&w, &o, &v);
    let b = ask(&office, "bundle", d.clone()).unwrap();
    assert_eq!((&b["ready"], &b["blockers"], &b["content"]["draft"]), (&json!(true), &json!([]), &json!(true)));
    assert_eq!(b["digest"], digest(&b["content"]).unwrap());
    // One other byte, a hidden risk or a receipt that somebody touched is no longer ready.
    let other = with(d.clone(), json!({ "candidate": order(&w, &format!("{FIX}\n"))["candidate"] }));
    assert!(ask(&office, "bundle", other).unwrap()["blockers"].as_array().unwrap().contains(&json!("receipt_for_another_patch")));
    let risk = with(d.clone(), json!({ "risks": [{ "code": "new_network_use", "path": "src/clamp.sh" }] }));
    assert_eq!(ask(&office, "bundle", risk).unwrap()["blockers"], json!(["risks_do_not_match_receipt"]));
    let touched = with(d, json!({ "envelope.receipt.result": "incomplete" }));
    assert_eq!(ask(&office, "bundle", touched).unwrap()["ready"], false);
}

#[test]
fn a_failed_patch_gets_reasons_but_nothing_of_the_plan() {
    let w = World::new();
    service!(s, w, tools("7"), Some(verifier(&w, Stub::new(|case, base, n| if case == "low" { prints("-3\n-1\n") } else { good(case, base, n) }))));
    let v = ask(&s, "verify", order(&w, FIX)).unwrap();
    assert_eq!((&v["result"], &v["findings"]["case.low"][0]["code"]), (&json!("failed"), &json!("wrong_result")));
    let text = v.to_string();
    assert!(!text.contains(CANARY) && !text.contains("0\\n2\\n"), "{text}");
}

#[test]
fn a_message_cannot_choose_the_plan_the_key_the_repository_or_the_verifier() {
    let w = World::new();
    let stub = || Some(verifier(&w, Stub::new(good)));
    // The authority knows who writes for this task.
    w.who("agent-a");
    service!(s, w, tools("7"), stub());
    let o = order(&w, FIX);
    for extra in ["plan", "key", "repo", "limits", "verifier", "tools"] {
        assert_eq!(ask(&s, "verify", with(o.clone(), json!({ extra: "x" }))).unwrap_err(), "request_malformed", "{extra}");
    }
    for (over, code) in [
        (json!({ "reviews": { "review.other": {} } }), "request_malformed"),
        (json!({ "reviews": [] }), "request_malformed"),
        (json!({ "author": "agent-a" }), "request_malformed"),
        (json!({ "session": 1 }), "request_malformed"),
        (json!({ "candidate": {} }), "candidate_malformed"),
        (json!({ "task.goal": 1 }), "invalid_task"),
        (json!({ "author": actor("agent-d") }), "author_is_not_the_writer"),
        (json!({ "author": actor("agent-b") }), "verifier_is_author"),
        (json!({ "author": with(actor("agent-a"), json!({ "kind": "human" })) }), "author_not_registered"),
        (json!({ "session": "s".repeat(43) }), "session"),
        // The session of somebody else does not make this service work for them.
        (json!({ "session": w.who("agent-c").session }), "session"),
    ] {
        let r = ask(&s, "verify", with(o.clone(), over.clone()));
        match code {
            "session" => assert!(r.is_err(), "{over}"),
            _ => assert_eq!(r.unwrap_err(), code, "{over}"),
        }
    }
    let m = Request { revision: Some("f".repeat(40)), ..message("verify", o.clone()) };
    assert_eq!(s.answer(&m).unwrap_err().code, "candidate_wrong_base");
    for command in ["submit", "approve", "sign", ""] {
        assert_eq!(ask(&s, command, json!({})).unwrap_err(), "unknown_command");
    }
    // Without a key there is no verification.
    service!(office, w, Tools::new(), None);
    assert_eq!(ask(&office, "verify", o.clone()).unwrap_err(), "unknown_command");
    // A runner that nobody registered, or another one, runs nothing.
    for t in [Tools::new(), tools("8")] {
        service!(s, w, t, stub());
        assert!(ask(&s, "verify", o.clone()).is_err());
    }
}

#[test]
fn a_stop_and_a_new_policy_end_a_service_that_is_already_running() {
    let mut w = World::new();
    let o = order(&w, FIX);
    {
        service!(s, w, tools("7"), Some(verifier(&w, Stub::new(good))));
        let v = ask(&s, "verify", o.clone()).unwrap();
        // Another process adopts a policy in which the key of the verifier no longer counts.
        let mut next = with(w.w.policy.clone(), json!({ "epoch": 2 }));
        next["issuers"]["issuer-agent-b"]["keys"][0]["status"] = json!("withdrawn");
        let next = Trust::from_value(&next).unwrap();
        let c = common::people::context("task.policy");
        let e = w.w.approve(&Ledger::policy_update(&next, &c));
        w.w.ledger().adopt_policy(next, &e, &c).unwrap();
        assert_eq!(ask(&s, "verify", o.clone()).unwrap_err(), "trust_policy_changed");
        assert_eq!(ask(&s, "bundle", draft(&w, &o, &v)).unwrap_err(), "trust_policy_changed");
    }
    w = World::new();
    let o = order(&w, FIX);
    service!(s, w, tools("7"), Some(verifier(&w, Stub::new(good))));
    w.w.halt();
    assert_eq!(ask(&s, "verify", o).unwrap_err(), "halted", "the reason of the authority arrives");
}

thread_local! {
    static ANCHOR: std::cell::RefCell<std::path::PathBuf> = const { std::cell::RefCell::new(std::path::PathBuf::new()) };
}
#[test]
fn a_receipt_does_not_leave_when_the_policy_changes_while_the_cases_run() {
    let w = World::new();
    ANCHOR.with(|a| a.replace(w.w.dirs.anchor.join("anchor.sqlite")));
    let changes = |case: &str, base: bool, n: usize| {
        let file = ANCHOR.with(|a| a.borrow().clone());
        rusqlite::Connection::open(file).unwrap().execute_batch("UPDATE trust SET epoch = 2").unwrap();
        good(case, base, n)
    };
    service!(s, w, tools("7"), Some(verifier(&w, Stub::new(changes))));
    assert_eq!(ask(&s, "verify", order(&w, FIX)).unwrap_err(), "trust_policy_changed");
}

/// Exit code and code of the error.
fn start(w: &World, argv: &[&str], input: &str) -> (u8, String, String) {
    let argv: Vec<String> = argv.iter().map(|x| (*x).to_owned()).collect();
    let mut out = vec![];
    let r = run(&argv, &w.w.path("."), &mut input.as_bytes(), &mut out);
    let out = String::from_utf8(out).unwrap();
    r.map_or_else(|e| (e.kind.exit(), e.code, out.clone()), |()| (0, String::new(), out.clone()))
}

#[test]
fn the_program_refuses_a_key_or_plan_that_others_can_read_and_a_key_of_somebody_else() {
    let now = dsi_isolation::runner::system_clock()();
    let w = World::at(now);
    let at = |n: &str| w.w.path(n);
    fs::write(at("policy.json"), w.w.policy.to_string()).unwrap();
    fs::write(at("tools.json"), "{}").unwrap();
    let secret = |name: &str, text: &str| {
        fs::write(at(name), text).unwrap();
        fs::set_permissions(at(name), Permissions::from_mode(0o600)).unwrap();
    };
    let pem = |k: &dsi_policy::signing::SigningKey| k.to_pkcs8_pem(Default::default()).unwrap().to_string();
    secret("key.pem", &pem(&w.keys["agent-b"]));
    secret("other.pem", &pem(&new_key()));
    secret("bad.pem", "hunter2");
    secret("plan.json", &plan().to_string());
    secret("bad-plan.json", &with(plan(), json!({ "repeats": 1 })).to_string());
    fs::copy(at("key.pem"), at("open.pem")).unwrap();
    fs::set_permissions(at("open.pem"), Permissions::from_mode(0o640)).unwrap();
    fs::copy(at("plan.json"), at("open.json")).unwrap();
    fs::set_permissions(at("open.json"), Permissions::from_mode(0o644)).unwrap();
    symlink(at("key.pem"), at("link.pem")).unwrap();
    let store = ["--state", "authority", "--anchor", "anchor", "--policy", "policy.json"];
    let with_key = |key: &str, plan: &str, who: &str| {
        let more = ["--tools", "tools.json", "--key", key, "--verifier", who, "--plan", plan, "--repo", "repo", "--runner", "runner", "--disposable-vm", ""];
        let mut argv = [&["serve", "verify"], &store[..], &more].concat();
        *argv.last_mut().unwrap() = "synthetic-test-operator";
        start(&w, &argv, "")
    };
    for (key, plan, who, exit, code) in [
        ("open.pem", "plan.json", "agent-b", 3, "file_not_private"),
        ("link.pem", "plan.json", "agent-b", 6, "file_unreadable"),
        ("none.pem", "plan.json", "agent-b", 6, "file_unreadable"),
        (".", "plan.json", "agent-b", 3, "file_not_private"),
        ("bad.pem", "plan.json", "agent-b", 2, "key_malformed"),
        ("other.pem", "plan.json", "agent-b", 3, "verifier_not_registered"),
        ("key.pem", "plan.json", "agent-c", 3, "verifier_not_registered"),
        ("key.pem", "plan.json", "nobody", 3, "verifier_not_registered"),
        ("key.pem", "open.json", "agent-b", 3, "file_not_private"),
        ("key.pem", "bad-plan.json", "agent-b", 3, "verification_plan_invalid"),
        ("key.pem", "bad.pem", "agent-b", 2, "file_is_not_json"),
    ] {
        let (e, c, out) = with_key(key, plan, who);
        assert_eq!((e, c.as_str(), out.as_str()), (exit, code, ""), "{key} {plan} {who}");
    }
    // Another file for the shell is refused before a runner exists.
    let own =
        [&["serve", "verify"], &store[..], &["--tools", "tools.json", "--key", "key.pem", "--verifier", "agent-b", "--plan", "plan.json", "--repo", "repo"]]
            .concat();
    let own = [&own[..], &["--runner", "runner", "--disposable-vm", "x", "--program", "/bin/sh=/usr/bin/sort"]].concat();
    assert_eq!(start(&w, &own, "").1, "image_program_invalid");
    assert!(!at("runner").exists(), "nothing was prepared");
    let bundle = [&["serve", "bundle"], &store[..]].concat();
    for bad in [
        vec![],
        vec!["serve"],
        vec!["submit"],
        bundle[..6].to_vec(),
        [&bundle[..], &["--key", "key.pem"]].concat(),
        [&bundle[..], &store[..2]].concat(),
        [&bundle[..], &["--program", "/usr/bin/sort"]].concat(),
    ] {
        assert_eq!(start(&w, &bad, "").0, 2, "{bad:?}");
    }
    assert_eq!(start(&w, &bundle, ""), (0, String::new(), String::new()));
    assert_eq!(start(&w, &bundle, "secret=hunter2\n").0, 2);
}
