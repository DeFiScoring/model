//! The command line, from its arguments to its exit code.
#![allow(clippy::unwrap_used, clippy::panic)]
use std::fs;
use std::path::{Path, PathBuf};

use dsi_cli::args::parse;
use dsi_cli::{Context, Files, Io, Registry, check_files, compat, main, owner_of, ownership_map, similar};
use dsi_compat::{Map, build_lock, render_matrix, review_subject};
use dsi_contracts::state::Environment;
use dsi_contracts::time::utc_millis;
use dsi_contracts::{Value, canonical, digest, json::parse as json, pretty};
use dsi_git::Git;
use dsi_testkit::Repo;
use serde_json::json;

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..").canonicalize().unwrap()
}
fn context(dir: &Path) -> Context {
    Context {
        dir: dir.to_owned(),
        now: utc_millis("2026-01-02T00:00:00Z").unwrap(),
        website: None,
        programs: "/not/there".into(),
        state: Environment::default(),
        authority_host: None,
        path: std::env::var_os("PATH"),
    }
}
fn with_input(argv: &[&str], context: &Context, mut input: &[u8]) -> (u8, String, String) {
    let argv: Vec<String> = argv.iter().map(|a| (*a).to_owned()).collect();
    let (mut out, mut err) = (Vec::new(), Vec::new());
    let code = main(&argv, context, &mut Io { input: &mut input, out: &mut out, err: &mut err });
    (code, String::from_utf8(out).unwrap(), String::from_utf8(err).unwrap())
}
fn run(argv: &[&str]) -> (u8, String, String) {
    with_input(argv, &context(&root()), b"")
}
fn sample(contract: &str) -> Value {
    json(&fs::read(root().join("migration/contracts/vectors/contracts.v1.json")).unwrap()).unwrap()["samples"][contract].clone()
}

#[test]
fn lists_every_command_and_explains_each() {
    let (code, out, _) = run(&["help"]);
    assert_eq!((code, run(&["--help"]).0, run(&[]).0), (0, 0, 2));
    let registry = Registry::load().unwrap();
    assert_eq!(registry.commands().filter(|c| c.name != "serve").count(), 19);
    for c in registry.commands() {
        assert!(out.lines().any(|l| l.starts_with(&format!("  {} ", c.name))), "{}", c.name);
        for argv in [["help", &c.name], [&c.name, "--help"]] {
            let (code, text, err) = run(&argv);
            assert!(code == 0 && err.is_empty() && text.starts_with(&format!("dsi {}\n\n", c.name)), "{argv:?}");
        }
        if c.is_pending() {
            assert_eq!(run(&[&c.name]), (6, String::new(), format!("unavailable: command_not_ported: {} waits for issue #{}\n", c.name, c.issue)));
        }
    }
}

#[test]
fn a_mistyped_name_gets_a_hint() {
    for argv in [&["taks"][..], &["help", "taks"]] {
        let (code, out, err) = run(argv);
        assert_eq!((code, out.as_str()), (2, ""));
        assert!(err.starts_with("unknown command: taks\ndid you mean: tasks\n"), "{err}");
    }
    assert!(!run(&["zzzzzz"]).2.contains("did you mean"));
    assert_eq!(similar("rep", &["repair", "plan", "ask"]), ["repair"]);
    for name in ["a", "add", "", &"x".repeat(9000)] {
        assert!(similar(name, &["ask"]).is_empty());
    }
}

#[test]
fn a_key_in_the_wrong_place_is_not_printed_back() {
    let key = format!("ghp_{}", "a1".repeat(18));
    let (long, value, short) = (format!("--{key}"), format!("--rev-{key}=x"), format!("-{key}"));
    for argv in [
        &[key.as_str()][..],
        &["help", &key],
        &["compat", "verify", &long],
        &["compat", "verify", &value],
        &["compat", "verify", &short],
        &["compat", &key],
        &["compat", "gate", "--rev", "x", "--y", &key],
        &["compat", "gate", "--rev", &long],
        &["ownership", &key],
        &["contract", &key, "x"],
        &["contract", "task", &key],
        &["serve", &key],
    ] {
        let (code, out, err) = run(argv);
        assert_eq!(code, 2, "{err}");
        assert!(!format!("{out}{err}").contains("a1a1"), "{err}");
    }
    assert_eq!(run(&["compat", "verify", "--rpeo"]).2, "usage: unknown_option: --rpeo\n");
}

#[test]
fn options_and_words() {
    let of = |argv: &[&str]| parse(&argv.iter().map(|a| (*a).to_owned()).collect::<Vec<_>>(), &["rev"]);
    let p = of(&["a", "--rev", "1", "--rev=2=3", "-", "--", "--rev"]).unwrap();
    assert_eq!((p.get("rev"), p.count("rev"), p.words.clone()), (Some("2=3"), 2, vec!["a".into(), "-".into(), "--rev".into()]));
    for bad in [&["--rev"][..], &["--rev", "--x"], &["-r"], &["--Rev", "1"], &["---rev", "1"], &["--rev1"]] {
        assert!(of(bad).is_err(), "{bad:?}");
    }
}

#[test]
fn contract_separates_a_malformed_file_from_a_problem() {
    let dir = tempfile_dir();
    let file = dir.path().join("t.json");
    fs::write(&file, canonical(&sample("task")).unwrap()).unwrap();
    let at = context(dir.path());
    assert_eq!(with_input(&["contract", "task", "t.json"], &at, b""), (0, "valid\n".into(), String::new()));
    let (code, out, _) = with_input(&["contract", "receipt", "t.json"], &at, b"");
    assert!(code == 1 && out.contains("schema:/:required\n"));
    fs::write(&file, r#"{"a":1,"a":2}"#).unwrap();
    assert_eq!(with_input(&["contract", "task", "t.json"], &at, b""), (2, String::new(), "usage: unreadable_json: duplicate_name\n".into()));
    for argv in [&["contract"][..], &["contract", "task"], &["contract", "nope", "t.json"], &["contract", "task", "t.json", "x"], &["contract", "task", "none"]]
    {
        assert_eq!(with_input(argv, &at, b"").0, 2, "{argv:?}");
    }
    // The commands that need the repository say so.
    assert!(with_input(&["ownership"], &at, b"").2.starts_with("usage: repository_not_found"));
}

fn tempfile_dir() -> Repo {
    Repo::new()
}

#[test]
fn the_import_gate_refuses_while_no_approval_is_recorded() {
    let (code, out, _) = run(&["compat", "gate", "tools/intel/contracts/interfaces.v1.json"]);
    assert!(code == 3 && out.contains("\"reason\": \"review_missing\"") && out.contains("\"compared_commit\": null"));
    assert_eq!(run(&["compat", "verify"]).2, "usage: website_clone_required: pass --website DIR or set DSI_WEBSITE_REPO\n");
    for (argv, code) in [(&["compat"][..], "unknown_action"), (&["compat", "gate"], "path_required"), (&["compat", "drift", "--website", "x"], "rev_required")]
    {
        let (exit, _, err) = run(argv);
        assert!(exit == 2 && err.contains(code), "{err}");
    }
}

#[test]
fn the_lock_from_build_to_gate() {
    const C: &str = "tools/intel/contracts/a.v1.json";
    let r = Repo::new();
    let base = r.commit(&[(C, r#"{"status":"accepted"}"#), ("m.mjs", "// m\n"), ("test/a.mjs", "// t\n")]);
    let map = json!({
        "schema": "dsi.compat-map.v1", "product": { "repo": "example/product", "baseline": base }, "pull_requests": [], "related": [],
        "licence": { "disposition": "unreviewed" },
        "capabilities": [{ "id": "INT-001", "website_issue": 1, "title": "One", "title_source": "synthetic", "artifacts": [C, "m.mjs", "test/a.mjs"], "consumers": [2] }],
    });
    let lock = build_lock(&Git::new(r.path()), &Map::new(&map, 1).unwrap()).unwrap();
    let dir = Repo::new();
    let at = |n: &str| dir.path().join(n);
    let files = Files { map: at("map"), lock: at("lock"), reviews: at("reviews"), matrix: at("matrix"), count: 1 };
    let sha256 = lock["artifacts"][C]["sha256"].clone();
    let mut decision = sample("decision");
    decision["subject"] = json!({ "kind": "contract", "digest": digest(&review_subject(C, sha256.as_str().unwrap(), "cleared")).unwrap() });
    fs::write(&files.map, pretty(&map).unwrap()).unwrap();
    let reviews = json!({ "schema": "dsi.compat-reviews.v1", "reviews": [{ "path": C, "sha256": sha256, "licence": "cleared", "decision": decision }] });
    fs::write(&files.reviews, pretty(&reviews).unwrap()).unwrap();
    let mut context = context(dir.path());
    context.website = Some(r.path().to_owned());
    let dsi = |argv: &[&str]| {
        let argv: Vec<String> = argv.iter().map(|a| (*a).to_owned()).collect();
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let result = compat(&argv, &context, &mut Io { input: &mut &b""[..], out: &mut out, err: &mut err }, Some(&files));
        (result.map_err(|e| e.code), String::from_utf8(out).unwrap())
    };
    let id = digest(&lock).unwrap();
    assert_eq!(dsi(&["lock"]), (Ok(0), format!("lock {id}\n")));
    assert_eq!(fs::read_to_string(&files.lock).unwrap(), pretty(&lock).unwrap());
    assert_eq!(dsi(&["verify"]), (Ok(0), format!("reproduced {id}\n")));
    fs::write(&files.matrix, render_matrix(&lock) + " ").unwrap();
    assert_eq!(dsi(&["verify"]), (Ok(4), format!("differs {id}\n")));
    let reason = |(code, out): (Result<u8, String>, String)| (code, json(out.as_bytes()).unwrap()[0]["reason"].clone());
    assert_eq!(reason(dsi(&["gate", C])), (Ok(3), json!("drift_not_checked")));
    assert_eq!(reason(dsi(&["gate", C, "--rev", &base])), (Ok(0), json!("approved")));
    assert_eq!(dsi(&["gate", C, "--rev", &base, "--rev", &base]).0, Err("one_revision_only".into()));
    assert_eq!(dsi(&["drift", "--rev", &base]).0, Ok(0));
    let next = r.commit(&[(C, r#"{"status":"accepted" }"#)]);
    assert_eq!(dsi(&["drift", "--rev", &next]).0, Ok(4));
    assert_eq!(reason(dsi(&["gate", C, "--rev", &next])), (Ok(3), json!("upstream_drift")));
    assert_eq!(dsi(&["drift", "--rev", "nope"]).0, Err("unknown_revision".into()));
    for action in ["lock", "verify"] {
        assert_eq!(dsi(&[action, "--rev", &next]), (Err("revision_not_supported".into()), String::new()));
    }
    assert_eq!(fs::read_to_string(&files.lock).unwrap(), pretty(&lock).unwrap());
    let mut incompatible = reviews;
    incompatible["schema"] = "dsi.compat-reviews.v2".into();
    fs::write(&files.reviews, pretty(&incompatible).unwrap()).unwrap();
    assert_eq!(dsi(&["gate", C, "--rev", &base]), (Err("bad_reviews".into()), String::new()));
}

#[test]
fn finds_private_locators_credentials_links_and_private_paths() {
    let owners = ownership_map(&json(&fs::read(root().join("contracts/ownership.v1.json")).unwrap()).unwrap()).unwrap();
    let of = |path: &str, mode: &str, text: &str| -> Vec<&'static str> {
        check_files(&owners, [(path, mode, text.as_bytes())]).unwrap().into_iter().map(|f| f.1).collect()
    };
    // Canaries are put together here, so that this file passes the check itself.
    for (problem, text) in [
        ("private_drive_locator", format!("https://drive.google{}/drive/folders/{}", ".com", "A1b2".repeat(5))),
        ("private_key", format!("-----BEGIN {}-----", "PRIVATE KEY")),
        ("private_key", format!("-----BEGIN OPENSSH {}-----", "PRIVATE KEY")),
        ("github_token", format!("ghp_{}", "a".repeat(36))),
        ("aws_access_key", format!("x AKIA{} ", "A".repeat(16))),
        ("api_key", format!("sk-{}", "x".repeat(40))),
    ] {
        assert_eq!(of("docs/a.md", "100644", &text), [problem], "{problem}");
        assert_eq!(of("docs/a.md", "100644", &format!("\u{e9}{text}")), [problem], "{problem}");
    }
    assert_eq!(of("docs/a", "120000", "target"), ["symlink_or_submodule"]);
    assert_eq!(of("docs/a", "160000", ""), ["symlink_or_submodule"]);
    for p in ["docs/private/a.md", "docs/a.private.json", "docs/.env", "docs/holdout/x"] {
        assert_eq!(of(p, "100644", ""), ["private_path"], "{p}");
    }
    assert_eq!(of("docs/a.md", "100644", "See https://drive.google.com for access."), [""; 0]);
    assert!(of("src/lib/Node_Modules/a/index.js", "100644", "").contains(&"installed_package"));
    assert!(of("docs/my-node_modules/a.md", "100644", "").is_empty());
    assert_eq!(owner_of(&owners, "native/rust/crates/dsi-git/src/lib.rs"), Some(109));
    assert_eq!(owner_of(&owners, "README.md.bak"), None);
    let map = |rows: Value| ownership_map(&json!({ "schema": "dsi.ownership.v1", "paths": rows })).unwrap_err().code;
    assert_eq!(map(json!([{ "prefix": "a/", "issue": 1 }, { "prefix": "a/", "issue": 2 }])), "duplicate_prefix");
    assert_eq!(map(json!([{ "prefix": "../a", "issue": 1 }])), "bad_prefix");
    assert_eq!(map(json!([{ "prefix": "a" }])), "bad_ownership");
}

#[test]
fn ownership_reads_the_index_and_the_changes_of_a_branch() {
    let r = Repo::new();
    let map = r#"{"schema":"dsi.ownership.v1","paths":[{"prefix":"contracts/","issue":2},{"prefix":"src/","issue":9}]}"#;
    let base = r.commit(&[("contracts/ownership.v1.json", map), ("src/a", "a")]);
    let at = context(&r.path().join("src"));
    assert_eq!(with_input(&["ownership"], &at, b""), (0, "2 files, 0 problems\n".into(), String::new()));
    r.commit(&[("src/b", "b"), ("src/c", "c"), ("other", "x")]);
    let (code, out, _) = with_input(&["ownership", "--base", &base], &at, b"");
    assert_eq!((code, out.as_str()), (1, "no_owner\tother\n#null\t1 files\n#9\t2 files\n5 files, 1 problems\n"));
}

#[test]
fn another_program_can_ask_for_a_verdict() {
    let ask = |id: &str, command: &str, input: Value| {
        canonical(&json!({ "schema": "dsi.process-request.v1", "id": id, "command": command, "revision": null, "input_digest": digest(&input).unwrap(), "input": input, "deadline_ms": 1000 })).unwrap() + "\n"
    };
    let lines = [
        ask("a", "contract.problems", json!({ "contract": "task", "value": sample("task") })),
        ask("b", "contract.problems", json!({ "contract": "task", "value": null })),
        ask("c", "contract.problems", json!({ "contract": "cli-call", "value": null })),
        ask("d", "canonical.digest", json!({ "text": "{\"b\":1.0,\"a\":2}" })),
        ask("e", "other", Value::Null),
    ];
    let (code, out, err) = with_input(&["serve"], &context(&root()), lines.concat().as_bytes());
    assert_eq!((code, err.as_str()), (0, ""));
    let answers: Vec<_> = out.lines().map(|l| json(l.as_bytes()).unwrap()).map(|a| (a["output"].clone(), a["error"]["code"].clone())).collect();
    assert_eq!(answers[0], (json!([]), Value::Null));
    assert_eq!(answers[1], (json!(["schema:/:type"]), Value::Null));
    assert_eq!(answers[2].1, "expected_contract_and_value");
    assert_eq!(answers[3].0["canonical"], "{\"a\":2,\"b\":1}");
    assert_eq!(answers[4].1, "unknown_command");
    assert_eq!(with_input(&["serve"], &context(&root()), b"x\n").0, 2);
}

mod other_programs {
    use super::*;

    /// A program in another language, here a shell script, and the command that belongs to it.
    fn call(answer: &str) -> (u8, String, String) {
        call_as("index", "dsi-engineering", answer)
    }

    fn call_as(name: &str, program: &str, answer: &str) -> (u8, String, String) {
        let dir = Repo::new();
        let program = dir.path().join(program);
        // Another process writes the script. If this one did, a child that another test starts at the same moment could
        // still hold the file open for writing, and Linux refuses to start such a file.
        let write = "printf '%s' \"$2\" >\"$1\" && chmod 755 \"$1\"";
        let done = std::process::Command::new("/bin/sh").args(["-c", write, "sh"]).arg(&program).arg(format!("#!/bin/sh\n{answer}\n")).status();
        assert!(done.unwrap().success());
        let mut at = context(dir.path());
        at.programs = dir.path().to_owned();
        at.authority_host = Some("/host.json".into());
        let command = Registry::load().unwrap().get(name).unwrap().as_native();
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let result = dsi_cli::pass_on(&command, &["build".into(), "--x".into()], &at, &mut Io { input: &mut &b""[..], out: &mut out, err: &mut err });
        let code = result.unwrap_or_else(|e| {
            err.extend(e.code.bytes());
            e.kind.exit()
        });
        (code, String::from_utf8(out).unwrap(), String::from_utf8(err).unwrap())
    }

    fn answer(output: &Value) -> String {
        let input = json!({ "schema": "dsi.cli-call.v1", "command": "index", "argv": ["build", "--x"] });
        let line = canonical(&json!({ "schema": "dsi.process-response.v1", "id": "cli.one", "input_digest": digest(&input).unwrap(), "output": output, "output_digest": digest(output).unwrap(), "error": null })).unwrap();
        format!("test \"$1\" = serve || exit 9\ncat >/dev/null\nprintf '%s\\n' '{line}'")
    }

    #[test]
    fn its_texts_and_exit_code_are_passed_on() {
        let result = json!({ "schema": "dsi.cli-result.v1", "exit": 4, "stdout": "changed\n", "stderr": "note\n" });
        assert_eq!(call(&answer(&result)), (4, "changed\n".into(), "note\n".into()));
    }

    #[test]
    fn only_the_program_of_repair_learns_where_the_authority_is() {
        let tell = |file| {
            let result = json!({ "schema": "dsi.cli-result.v1", "exit": 0, "stdout": file, "stderr": "" });
            call(&format!("test \"$DSI_AUTHORITY_HOST\" = /host.json || exit 9\n{}", answer(&result)))
        };
        assert_eq!(tell("yes"), (0, "yes".into(), String::new()));
        assert_eq!(call_as("authority", "dsi-authority", "echo \"<$DSI_AUTHORITY_HOST>\""), (0, "<>\n".into(), String::new()));
    }

    #[test]
    fn a_program_that_is_started_directly_gets_the_arguments_and_no_input() {
        let run = |script| call_as("authority", "dsi-authority", script);
        assert_eq!(run("cat; echo \"$# $1 $2\"; echo note >&2; exit 3"), (3, "2 build --x\n".into(), "note\n".into()));
        assert_eq!(run("env | grep -v -e ^PWD= -e ^SHLVL= -e ^_= -e ^PATH= -e ^OLDPWD=; exit 0"), (0, String::new(), String::new()));
        assert_eq!(run("kill -9 $$"), (70, String::new(), String::new()));
        assert_eq!(run("printf '\\377'"), (70, String::new(), "program_text_not_utf8".into()));
        // A program for several commands also gets the name.
        assert_eq!(call_as("operations", "dsi-exercise", "echo \"$# $1 $2\""), (0, "3 operations build\n".into(), String::new()));
    }

    #[test]
    fn a_wrong_or_missing_program_is_a_failure() {
        let result = json!({ "schema": "dsi.cli-result.v1", "exit": 99, "stdout": "", "stderr": "" });
        assert_eq!(call(&answer(&result)), (2, String::new(), "invalid_cli_result".into()));
        assert_eq!(call("exit 0"), (6, String::new(), "peer_gave_no_answer".into()));
        let command = Registry::load().unwrap().get("index").unwrap().as_native();
        let e = dsi_cli::pass_on(&command, &[], &context(&root()), &mut Io { input: &mut &b""[..], out: &mut Vec::new(), err: &mut Vec::new() }).unwrap_err();
        assert_eq!(e.code, "program_not_installed");
    }
}
