//! `dsi-domain-tools serve` as another program uses it, with a real authority.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
mod common;
#[path = "../../dsi-authority/tests/common/mod.rs"]
mod people;
use common::{call, put};
use dsi_authority::broker::{Opening, tools_from};
use dsi_contracts::process::{Program, Request, call as send, read_message};
use dsi_contracts::{canonical, digest};
use dsi_domain_tools::calculate::Build;
use dsi_domain_tools::service::Service;
use people::{MINUTE, W, with};
use serde_json::{Value, json};
use std::ffi::OsString;
use std::io::{BufReader, Write};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const PROGRAM: &str = env!("CARGO_BIN_EXE_dsi-domain-tools");
const ROLE: &str = "quant-researcher";

struct World {
    w: W,
    session: String,
    session_ref: String,
}
fn pin() -> Value {
    let out = Command::new(PROGRAM).arg("pin").output().unwrap();
    assert!(out.status.success());
    serde_json::from_slice(&out.stdout).unwrap()
}
impl World {
    fn new() -> Self {
        Self::registered(&pin())
    }
    fn registered(tools: &Value) -> Self {
        let now = dsi_authority::store::system_clock()().unwrap();
        let w = W::with(now, |p| {
            p["principals"]["model-quant"] = json!({ "identity": "model-q", "kind": "model", "roles": [ROLE, "python-ml-engineer"], "status": "active" })
        });
        std::fs::write(w.path("policy.json"), w.policy.to_string()).unwrap();
        std::fs::write(w.path("tools.json"), tools.to_string()).unwrap();
        let l = w.ledger();
        let s =
            w.broker(&l).open_session(Opening { actor: "model-quant", role: ROLE, purpose: "study", task_id: "task-1", ttl_ms: 60 * MINUTE }).value.unwrap();
        drop(l);
        Self { w, session: s.token, session_ref: s.session_ref }
    }
    fn args() -> Vec<OsString> {
        ["serve", "--state", "authority", "--anchor", "anchor", "--policy", "policy.json", "--tools", "tools.json"].map(OsString::from).to_vec()
    }
    fn input(&self, calls: &[Value]) -> Value {
        json!({ "session": self.session, "actor": { "id": "model-quant", "role": ROLE, "kind": "model" }, "task_id": "task-1", "purpose": "study", "classification": "public", "calls": calls })
    }
    fn send(&self, command: &str, revision: Option<String>, input: Value, deadline_ms: u64) -> Result<Value, String> {
        let m = Request { id: "one".into(), command: command.into(), revision, input, deadline_ms };
        send(&Program { path: PROGRAM.as_ref(), args: &Self::args(), env: &[], dir: &self.w.path(".") }, &m).map_err(|e| e.code.to_string())
    }
    fn ask(&self, input: Value) -> Result<Value, String> {
        self.send("calculate", None, input, 60_000)
    }
    /// The program reads the real clock, so the one of this test must not stay behind.
    fn turn(&self) {
        self.w.clock.set(dsi_authority::store::system_clock()().unwrap());
    }
    fn used(&self) -> Value {
        serde_json::from_str(&self.w.text("SELECT used FROM sessions")).unwrap()
    }
}
fn swap() -> Value {
    call("liquidity.constant_product", json!({ "amount_in": "100", "reserve_in": "1000", "reserve_out": "1000" }))
}
/// Banks that owe each other in one ring with fractions that never cancel. It takes many seconds.
fn slow() -> Value {
    let n = 90;
    let name = |i: usize| format!("n{i}");
    let nodes: Vec<String> = (0..n).map(name).collect();
    let assets: serde_json::Map<String, Value> = (0..n).map(|i| (name(i), json!(format!("{}/{}", 1, 101 + 2 * i)))).collect();
    let owes: Vec<Value> = (0..n)
        .flat_map(|i| (1..n).map(move |k| (i, (i + k) % n)))
        .map(|(i, j)| json!({ "id": format!("o{i}-{j}"), "from": name(i), "to": name(j), "amount": format!("{}/{}", 1 + i * j % 7, 3 + (i * 31 + j * 17) % 97) }))
        .collect();
    call("stress.clearing", json!({ "nodes": nodes, "assets": assets, "owes": owes }))
}
fn line(id: &str, input: &Value, deadline_ms: u64) -> String {
    let m = json!({ "schema": "dsi.process-request.v1", "id": id, "command": "calculate", "revision": null, "input": input, "input_digest": digest(input).unwrap(), "deadline_ms": deadline_ms });
    canonical(&m).unwrap() + "\n"
}

#[test]
fn another_program_gets_numbers_with_their_receipts() {
    let w = World::new();
    let wrong = put(swap(), "method", json!("liquidity.guess"));
    let old = put(swap(), "evidence.0.observed_at", json!("2025-01-01T00:00:00Z"));
    let calls = [swap(), wrong, old];
    let v = w.send("calculate", Some("a".repeat(40)), w.input(&calls), 60_000).unwrap();
    let a = v["answers"].as_array().unwrap();
    assert_eq!((&a[0]["state"], &a[0]["result"]["amount_out"]), (&json!("calculated"), &json!("90")));
    // The receipt names the program that the authority has registered, and the exact call.
    let pinned = pin();
    assert_eq!(a[0]["receipt"]["tool"]["digest"], pinned["domain-tools"]["digest"]);
    assert_eq!((&a[0]["receipt"]["call_digest"], &a[0]["receipt_digest"]), (&json!(digest(&calls[0]).unwrap()), &json!(digest(&a[0]["receipt"]).unwrap())));
    // One wrong call does not take the others away.
    assert_eq!(a[1], json!({ "error": { "kind": "usage", "code": "method_unknown" } }));
    assert_eq!((&a[2]["state"], &a[2]["reason"], &a[2]["result"]), (&json!("abstained"), &json!("evidence_stale"), &Value::Null));
    assert_eq!(v["authority"]["decision"]["outcome"], "allow", "{}", v["authority"]);
    // The same question gives the same receipt, although the permission is a new one.
    let again = w.ask(w.input(&calls)).unwrap();
    assert_eq!(again["answers"], v["answers"]);
    assert_ne!(again["authority"]["decision"], v["authority"]["decision"]);
    // What went in and what came out is charged, to the byte.
    let bytes = |v: &Value| canonical(v).unwrap().len();
    let one = calls.iter().map(bytes).sum::<usize>() + bytes(&v["answers"]);
    assert_eq!(w.used()["bytes"], json!(2 * one));
    assert_eq!((&w.used()["calls"], w.w.number("SELECT count(*) FROM grants WHERE state = 'settled'")), (&json!(2), 2));
}

#[test]
fn the_operator_can_read_the_catalogue_and_the_pin_without_an_authority() {
    let run = |args: &[&str]| Command::new(PROGRAM).args(args).output().unwrap();
    let out = run(&["methods"]);
    assert!(out.status.success());
    assert_eq!(serde_json::from_slice::<Value>(&out.stdout).unwrap(), dsi_domain_tools::catalog::to_value().unwrap());
    // The pin is the digest of the file itself, as any other program calculates it.
    let file = dsi_contracts::sha256(&std::fs::read(PROGRAM).unwrap());
    assert_eq!(pin(), json!({ "domain-tools": { "version": env!("CARGO_PKG_VERSION"), "digest": file } }));
    let out = run(&["serve?"]);
    assert_eq!((out.status.code(), out.stdout.len()), (Some(2), 0));
    assert!(String::from_utf8(out.stderr).unwrap().contains("command_usage"));
    // Only its own name starts the service, also when everything after it is right.
    let w = World::new();
    let started = |name: &str| {
        let mut args = World::args();
        args[0] = name.into();
        Command::new(PROGRAM).args(args).current_dir(w.w.path(".")).stdin(std::process::Stdio::null()).output().unwrap().status.code()
    };
    assert_eq!((started("serve"), started("server")), (Some(0), Some(2)));
}

/// Many holders of one wrapper. Each name comes back for each of the assets in it.
fn wide(assets: usize) -> Value {
    let holdings: Vec<Value> = (0..100).map(|i| json!({ "holder": format!("{i:0>97}"), "asset": "w", "value": "1", "backs": null })).collect();
    let backing: Vec<Value> = (0..assets).map(|i| json!({ "underlying": format!("u{i}"), "share": "1/1000" })).collect();
    call("exposure.look_through", json!({ "holdings": holdings, "wraps": { "w": backing } }))
}
#[test]
fn a_large_answer_comes_back_whole_or_not_at_all() {
    let w = World::new();
    let size = |v: &Value| canonical(v).unwrap().len();
    // 100 names of 100 bytes for each of 150 assets are 1.5 MB, from a question of some 20 KB.
    let one = w.ask(w.input(&[wide(150)])).unwrap();
    assert!((1_400_000..1_700_000).contains(&size(&one["answers"])), "{}", size(&one["answers"]));
    assert_eq!(w.ask(w.input(&vec![wide(150); 5])).unwrap_err(), "answer_too_large");
    // One question alone that could get there is not even calculated: 6 MiB are 629.1 assets.
    assert_eq!(w.ask(w.input(&[wide(629)])).unwrap_err(), "answer_too_large");
    assert_eq!(w.ask(w.input(&[wide(630)])).unwrap()["answers"][0]["error"]["code"], "too_many_combinations");
}

#[test]
fn only_the_session_of_the_task_gets_a_number() {
    let w = World::new();
    let ok = w.input(&[swap()]);
    let writer = json!({ "actor.role": "python-ml-engineer", "purpose": "implement" });
    let cases = [
        (json!({ "session": "0".repeat(64) }), "session_unknown"),
        (json!({ "actor.id": "model-reviewer" }), "session_mismatch"),
        (writer, "session_mismatch"),
        (json!({ "task_id": "task-2" }), "session_mismatch"),
        (json!({ "purpose": "deliver" }), "session_mismatch"),
        (json!({ "classification": "restricted" }), "data_class_exceeds_clearance"),
        (json!({ "calls": [] }), "request_malformed"),
        (json!({ "calls": vec![swap(); 65] }), "request_malformed"),
        (json!({ "command": "/bin/sh" }), "request_malformed"),
        (json!({ "url": "https://example.invalid" }), "request_malformed"),
        (json!({ "actor.more": 1 }), "request_malformed"),
    ];
    for (over, code) in cases {
        assert_eq!(w.ask(with(ok.clone(), over.clone())).unwrap_err(), code, "{over}");
    }
    assert_eq!(w.send("calculate", Some("b".repeat(40)), ok.clone(), 60_000).unwrap_err(), "revision_differs");
    assert_eq!(w.send("run", None, ok.clone(), 60_000).unwrap_err(), "unknown_command");
    assert_eq!(w.send("methods", None, json!({ "path": "/etc" }), 60_000).unwrap_err(), "request_malformed");
    assert!(w.send("methods", None, json!({}), 60_000).unwrap()["methods"].as_array().unwrap().len() > 30);
    assert_eq!(w.w.number("SELECT count(*) FROM grants"), 0, "none of them was allowed");
    // A role that writes code has no calculations.
    w.turn();
    let l = w.w.ledger();
    let s =
        w.w.broker(&l)
            .open_session(Opening { actor: "model-quant", role: "python-ml-engineer", purpose: "implement", task_id: "task-1", ttl_ms: MINUTE })
            .value
            .unwrap();
    drop(l);
    let v = with(ok, json!({ "session": s.token, "actor.role": "python-ml-engineer", "purpose": "implement" }));
    assert_eq!(w.ask(v).unwrap_err(), "operation_not_allowed");
}

#[test]
fn a_program_that_is_not_the_registered_one_calculates_nothing() {
    for (k, v) in [("digest", json!("0".repeat(64))), ("version", json!("9.9.9"))] {
        let mut tools = pin();
        tools["domain-tools"][k] = v;
        let w = World::registered(&tools);
        assert_eq!(w.ask(w.input(&[swap()])).unwrap_err(), "tool_mismatch");
    }
    let w = World::registered(&json!({}));
    assert_eq!(w.ask(w.input(&[swap()])).unwrap_err(), "tool_unpinned");
}

#[test]
fn a_stop_or_a_withdrawal_ends_every_calculation() {
    let w = World::new();
    assert!(w.ask(w.input(&[swap()])).is_ok());
    w.turn();
    let l = w.w.ledger();
    w.w.broker(&l).revoke_session(&w.session_ref, "owner-1").unwrap();
    drop(l);
    assert_eq!(w.ask(w.input(&[swap()])).unwrap_err(), "session_revoked");
    let w = World::new();
    w.turn();
    let l = w.w.ledger();
    w.w.broker(&l).halt("owner-1", "drill").unwrap();
    drop(l);
    assert_eq!(w.ask(w.input(&[swap()])).unwrap_err(), "halted");
}

#[test]
fn a_caller_already_gone_does_not_consume_a_grant() {
    let pins = pin();
    let w = World::registered(&pins);
    let ledger = w.w.ledger();
    let now = || dsi_authority::store::system_clock()().unwrap();
    let build: Build = serde_json::from_value(pins["domain-tools"].clone()).unwrap();
    let service = Service::new(&ledger, tools_from(&pins).unwrap(), build, &now, &|| true);
    let request = Request { id: "one".into(), command: "calculate".into(), revision: None, input: w.input(&[swap()]), deadline_ms: 60_000 };
    assert_eq!(service.answer(&request).unwrap_err().code, "caller_gone");
    assert_eq!(w.w.number("SELECT count(*) FROM grants"), 0);
}

#[test]
fn a_calculation_ends_with_its_deadline() {
    let w = World::new();
    let start = Instant::now();
    assert!(["deadline_exceeded", "peer_timeout"].contains(&w.send("calculate", None, w.input(&[slow()]), 1_500).unwrap_err().as_str()));
    assert!(start.elapsed() < Duration::from_secs(10));
    // In one process: the late one, and the next message, which must not wait behind it.
    let mut c = Command::new(PROGRAM).args(World::args()).current_dir(w.w.path(".")).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
    let mut stdin = c.stdin.take().unwrap();
    stdin.write_all((line("a", &w.input(&[slow()]), 1_000) + &line("b", &w.input(&[swap()]), 60_000)).as_bytes()).unwrap();
    let mut out = BufReader::new(c.stdout.take().unwrap());
    let mut next = || read_message(&mut out, "process-response").unwrap().unwrap()["error"]["code"].clone();
    assert_eq!((next(), next()), (json!("deadline_exceeded"), json!("earlier_calculation_still_runs")));
    c.kill().unwrap();
    c.wait().unwrap();
}

#[test]
fn a_running_calculation_stops_when_it_is_withdrawn_or_nobody_waits() {
    let w = World::new();
    let start = |w: &World| {
        let mut c = Command::new(PROGRAM).args(World::args()).current_dir(w.w.path(".")).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        let mut stdin = c.stdin.take().unwrap();
        stdin.write_all(line("a", &w.input(&[slow()]), 100_000).as_bytes()).unwrap();
        let until = Instant::now() + Duration::from_secs(20);
        while w.w.number("SELECT count(*) FROM grants WHERE state = 'redeemed'") == 0 {
            assert!(Instant::now() < until);
            std::thread::sleep(Duration::from_millis(10));
        }
        (c, stdin, Instant::now())
    };
    let (mut c, stdin, at) = start(&w);
    w.turn();
    let l = w.w.ledger();
    w.w.broker(&l).revoke_session(&w.session_ref, "owner-1").unwrap();
    drop(l);
    let mut out = BufReader::new(c.stdout.take().unwrap());
    let v = read_message(&mut out, "process-response").unwrap().unwrap();
    assert_eq!((&v["error"]["kind"], &v["output"]), (&json!("refused"), &Value::Null), "{v}");
    assert!(at.elapsed() < Duration::from_secs(5));
    drop(stdin);
    assert!(c.wait().unwrap().success());

    let w = World::new();
    let (mut c, stdin, at) = start(&w);
    drop((stdin, c.stdout.take()));
    assert!(!c.wait().unwrap().success());
    assert!(at.elapsed() < Duration::from_secs(5));
    assert_eq!(w.w.number("SELECT count(*) FROM grants WHERE state = 'settled'"), 1, "what it used is charged");
}

#[test]
fn a_damaged_message_or_a_missing_file_ends_in_an_error() {
    let w = World::new();
    let run = |args: &[&str], input: &str| {
        let mut c =
            Command::new(PROGRAM).args(args).current_dir(w.w.path(".")).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().unwrap();
        let _ = c.stdin.take().unwrap().write_all(input.as_bytes());
        let o = c.wait_with_output().unwrap();
        (o.status.code().unwrap(), String::from_utf8(o.stdout).unwrap(), String::from_utf8(o.stderr).unwrap())
    };
    let serve = ["serve", "--state", "authority", "--anchor", "anchor", "--policy", "policy.json", "--tools", "tools.json"];
    let good = line("a", &w.input(&[swap()]), 60_000);
    let changed = good.replace("\"100\"", "\"200\"");
    assert_ne!(good, changed);
    let (_, out, _) = run(&serve, &changed);
    assert!(!out.contains("amount_out"), "{out}");
    for args in [&["serve"][..], &[], &["shell"], &["serve", "--state", "a", "--state", "b"]] {
        let (code, out, err) = run(args, "");
        assert!(code != 0 && out.is_empty() && !err.contains("panicked"), "{args:?} {err}");
    }
    std::fs::write(w.w.path("tools.json"), "{").unwrap();
    assert_ne!(run(&serve, &good).0, 0);
}
