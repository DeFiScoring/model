//! The process protocol, with peers that misbehave.
#![allow(clippy::unwrap_used, clippy::panic)]
use std::ffi::OsString;
use std::path::Path;
use std::time::{Duration, Instant};

use dsi_contracts::error::fail;
use dsi_contracts::process::{MAX_LINE, Program, Request, call, read_message, serve};
use dsi_contracts::{Kind, Value, canonical, digest};
use serde_json::json;

fn ask(id: &str, input: &Value) -> Value {
    json!({ "schema": "dsi.process-request.v1", "id": id, "command": "echo", "revision": null, "input": input, "input_digest": digest(input).unwrap(), "deadline_ms": 1000 })
}

fn shell(script: &str, input: Value, deadline_ms: u64) -> dsi_contracts::Result<Value> {
    let args = [OsString::from("-c"), script.into(), "peer".into()];
    let env = [(OsString::from("PATH"), OsString::from("/usr/bin:/bin"))];
    let request = Request { id: "request.one".into(), command: "echo".into(), revision: None, input, deadline_ms };
    call(&Program { path: Path::new("/bin/sh"), args: &args, env: &env, dir: Path::new("/") }, &request)
}

fn response(id: &str, input: &Value, output: &Value) -> String {
    canonical(&json!({ "schema": "dsi.process-response.v1", "id": id, "input_digest": digest(input).unwrap(), "output": output, "output_digest": digest(output).unwrap(), "error": null })).unwrap()
}

fn code(script: &str) -> (Kind, String) {
    let e = shell(script, json!(1), 10_000).unwrap_err();
    (e.kind, e.code)
}

#[test]
fn a_stream_of_requests() {
    let lines = format!("{}\n{}\n", canonical(&ask("a", &json!({"x": 1}))).unwrap(), canonical(&ask("b", &json!("no"))).unwrap());
    let mut out = Vec::new();
    serve(&mut lines.as_bytes(), &mut out, |r| if r.input == "no" { fail(Kind::Refused, "not_allowed") } else { Ok(r.input.clone()) }).unwrap();
    let mut rest = out.as_slice();
    assert_eq!(read_message(&mut rest, "process-response").unwrap().unwrap()["output"], json!({"x": 1}));
    assert_eq!(read_message(&mut rest, "process-response").unwrap().unwrap()["error"], json!({"kind": "refused", "code": "not_allowed"}));
    assert_eq!(read_message(&mut rest, "process-response").unwrap(), None);
}

#[test]
fn a_bad_line_ends_the_stream() {
    let good = canonical(&ask("a", &json!(1))).unwrap();
    for (lines, want) in [
        (format!("{good}\n{good}\n"), "request_repeated"),
        (good.clone(), "message_truncated"),
        (format!("{}\n", good.replace(":1,", ":2,")), "invalid_process_request"),
        ("\n".into(), "malformed_json"),
        (" ".repeat(MAX_LINE), "message_too_large"),
        (format!("{good}{good}\n"), "malformed_json"),
    ] {
        let e = serve(&mut lines.as_bytes(), &mut Vec::new(), |r| Ok(r.input.clone())).unwrap_err();
        assert_eq!((e.kind, e.code.as_str()), (Kind::Usage, want));
    }
}

#[test]
fn an_answer_that_is_too_large_becomes_an_error() {
    let lines = canonical(&ask("a", &json!(1))).unwrap() + "\n";
    let mut out = Vec::new();
    serve(&mut lines.as_bytes(), &mut out, |_| Ok(Value::from("x".repeat(MAX_LINE)))).unwrap();
    assert_eq!(read_message(&mut out.as_slice(), "process-response").unwrap().unwrap()["error"]["code"], "message_too_large");
}

#[test]
fn a_peer_that_answers() {
    let line = response("request.one", &json!(1), &json!([1, "\u{1f680}"]));
    assert_eq!(shell(&format!("cat >/dev/null; printf '%s\\n' '{line}'"), json!(1), 10_000).unwrap(), json!([1, "\u{1f680}"]));
}

#[test]
fn a_peer_that_does_not_answer_well() {
    let good = response("request.one", &json!(1), &json!(2));
    let say = |line: &str| format!("cat >/dev/null; printf '%s\\n' '{line}'");
    for (script, kind, want) in [
        ("exit 0".to_owned(), Kind::Unavailable, "peer_gave_no_answer"),
        ("exit 1".into(), Kind::Unavailable, "peer_gave_no_answer"),
        (say(&good) + "; exit 3", Kind::Unavailable, "peer_failed"),
        (say(&good) + "; kill -9 $$", Kind::Unavailable, "peer_failed"),
        (say(&good) + "; echo more", Kind::Usage, "answer_repeated"),
        (say("not json"), Kind::Usage, "malformed_json"),
        (say(&good.replace("v1", "v2")), Kind::Usage, "invalid_process_response"),
        (say(&good.replace("\"output\":2", "\"output\":3")), Kind::Usage, "invalid_process_response"),
        (say(&response("request.two", &json!(1), &json!(2))), Kind::Usage, "answer_for_another_request"),
        (say(&response("request.one", &json!(7), &json!(2))), Kind::Usage, "answer_for_another_request"),
        ("cat >/dev/null; yes".into(), Kind::Usage, "malformed_json"),
        ("cat >/dev/null; yes ' ' | tr -d '\\n'".into(), Kind::Usage, "message_too_large"),
    ] {
        assert_eq!(code(&script), (kind, want.to_owned()), "{script}");
    }
}

#[test]
fn a_deadline_stops_the_whole_process_group() {
    let dir = tempfile::tempdir().unwrap();
    let mark = dir.path().join("late");
    let started = Instant::now();
    // The child of the peer keeps the pipe open and would write a file later.
    let e = shell(&format!("(sleep 1; touch '{}') & sleep 30", mark.display()), json!(1), 200).unwrap_err();
    assert_eq!((e.kind, e.code.as_str()), (Kind::Unavailable, "deadline_exceeded"));
    assert!(started.elapsed() < Duration::from_secs(1), "{:?}", started.elapsed());
    std::thread::sleep(Duration::from_millis(1300));
    assert!(!mark.exists());
}

#[test]
fn a_peer_that_never_reads_cannot_hold_the_caller() {
    let e = shell("sleep 30", Value::from("x".repeat(4_000_000)), 200).unwrap_err();
    assert_eq!(e.code, "deadline_exceeded");
}

#[test]
fn nothing_of_the_caller_reaches_the_peer() {
    // Cargo sets this variable for every test. The peer must not see it.
    assert!(std::env::var_os("CARGO_MANIFEST_DIR").is_some());
    let line = response("request.one", &json!(1), &json!(2));
    let script = format!("cat >/dev/null; test -z \"$CARGO_MANIFEST_DIR\" && printf '%s\\n' '{line}'");
    assert_eq!(shell(&script, json!(1), 10_000).unwrap(), json!(2));
}

#[test]
fn a_request_that_does_not_fit_is_not_sent() {
    assert_eq!(shell("true", json!(1), 0).unwrap_err().code, "invalid_process_request");
    assert_eq!(shell("true", json!(1), 3_600_001).unwrap_err().code, "invalid_process_request");
    let program = Program { path: Path::new("/not/there"), args: &[], env: &[], dir: Path::new("/") };
    let request = Request { id: "a".into(), command: "echo".into(), revision: None, input: Value::Null, deadline_ms: 1000 };
    assert_eq!(call(&program, &request).unwrap_err().code, "peer_not_started");
}
