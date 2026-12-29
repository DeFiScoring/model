//! The commands as an operator uses them, with the real clock.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::people::{By, W};
use common::{Around, code, ids};
use dsi_authority::command::{Surroundings, run as authority_run};
use dsi_authority::store::{Authority, Dirs, NORMAL, announce_stop, system_clock};
use dsi_policy::decision::Request;
use dsi_recovery::command::{COMMANDS, run};
use dsi_recovery::emergency::{Stop, Stopped, stop};
use dsi_recovery::evidence::put;
use dsi_recovery::first_run::{compare, first_run};
use serde_json::{Value, json};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

fn words(l: &[&str]) -> Vec<String> {
    l.iter().map(|w| (*w).to_owned()).collect()
}
/// Exit code and answer, or the code of the error.
fn ops(dir: &Path, l: &[&str]) -> (u8, Value) {
    run(&words(l), dir).unwrap_or_else(|e| (e.kind.exit(), json!({ "error": e.code, "detail": e.detail })))
}
fn authority(dir: &Path, l: &[&str]) -> (u8, Value) {
    let mut out = vec![];
    let r = authority_run(&words(l), Surroundings { dir, input: &mut std::io::empty(), out: &mut out, clock: None });
    r.map_or_else(|e| (e.kind.exit(), json!({ "error": e.code })), |c| (c, serde_json::from_slice(&out).unwrap()))
}
fn now() -> i64 {
    system_clock()().unwrap()
}
fn request(v: &Value, c: &dsi_authority::ledger::Context) -> Request {
    // The person reads the request. Here it is built again from its digest.
    let r = c.request("authority_resume", "authority", "permission", v["request"]["subject"]["digest"].as_str().unwrap());
    assert_eq!(r.to_value(), v["request"]);
    r
}

#[test]
fn init_revoke_back_up_lose_everything_restore_and_resume() {
    let mut w = W::with(now(), |_| {});
    let p = Around::of(&w);
    p.put("claim.kept", json!({}));
    p.put("claim.gone", json!({}));
    let root = p.root.clone();
    fs::write(root.join("policy.json"), w.policy.to_string()).unwrap();
    let revision = "a".repeat(40);
    let backup = [
        "backup",
        "--out",
        "backup",
        "--anchor",
        "anchor",
        "--revision",
        &revision,
        "--store",
        "authority:authority=authority",
        "--store",
        "knowledge:evidence=knowledge",
    ];
    let (exit, b) = ops(&root, &[&backup[..], &["--rebuild", "code-index"]].concat());
    assert_eq!(exit, 0, "{b}");
    let (exit, v) = ops(&root, &["verify", "--backup", "backup"]);
    assert_eq!((exit, &v["rebuild"], &v["digest"], &v["stores"]), (0, &json!(["code-index"]), &b["digest"], &json!(["authority", "knowledge"])));
    let store = ["--state", "authority", "--anchor", "anchor", "--policy", "policy.json"];
    assert_eq!(authority(&root, &[&["revoke", "record", "claim.gone"], &store[..], &["--by", "owner-1", "--reason", "withdrawn"]].concat()).0, 0);
    w.close();
    fs::remove_dir_all(root.join("authority")).unwrap();
    fs::remove_dir_all(root.join("knowledge")).unwrap();

    let restore = ["restore", "--backup", "backup", "--to", "restored", "--anchor", "anchor"];
    let (exit, r) = ops(&root, &restore);
    assert_eq!((exit, &r["withheld"]["knowledge"], &r["halted"]), (0, &json!(1), &json!(true)));
    assert_eq!(ids(&root.join("restored/knowledge")), ["claim.kept"]);
    assert_eq!(ops(&root, &restore).1["error"], "restore_target_exists");
    let (exit, o) = ops(&root, &["overview", "--state", "restored/authority", "--anchor", "anchor"]);
    assert_eq!((exit, &o["halted"], &o["audit"]["ok"]), (0, &json!(true), &json!(true)));

    w.dirs = p.restored();
    let c = w.resume_context.clone();
    let context =
        json!({ "purpose": c.purpose, "actor": c.actor, "task_id": c.task_id, "issue": c.issue, "repo": c.repo, "revision": c.revision, "authors": c.authors });
    fs::write(root.join("context.json"), context.to_string()).unwrap();
    let here = ["--state", "restored/authority", "--anchor", "anchor", "--policy", "policy.json", "--context", "context.json"];
    let ask = authority(&root, &[&["resume"], &here[..]].concat()).1;
    let epoch = ask["authority_epoch"].as_i64().unwrap();
    let resume = |e: i64| {
        let d = w.sign(&request(&ask, &c), By { epoch: Some(e), ..By::default() });
        fs::write(root.join("decision.json"), d.to_string()).unwrap();
        authority(&root, &[&["resume"], &here[..], &["--decision", "decision.json"]].concat())
    };
    // A signature for another epoch does not count, and DSI stays halted.
    assert_eq!(resume(epoch + 1).1["error"], "approval_mismatch");
    assert_eq!(ops(&root, &["overview", "--state", "restored/authority", "--anchor", "anchor"]).1["halted"], true);
    assert_eq!(resume(epoch).0, 0);
    assert_eq!(ops(&root, &["overview", "--state", "restored/authority", "--anchor", "anchor"]).1["halted"], false);
    assert_ne!(authority(&root, &[&["resume"], &here[..], &["--decision", "decision.json"]].concat()).0, 0, "a signature resumes once");
}

#[test]
fn wrong_commands_use_the_shared_exit_codes_and_keep_paths_out() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let state = ["--state", "s", "--anchor", "a"];
    for (l, exit, want) in [
        (vec![], 2, "unknown_command"),
        (vec!["nonsense"], 2, "unknown_command"),
        (vec!["toString"], 2, "unknown_command"),
        (vec!["overview"], 2, "option_required"),
        (vec!["overview", "--unknown", "x"], 2, "unknown_option"),
        (vec!["overview", "--state"], 2, "option_without_value"),
        (vec!["overview", "--state", ""], 2, "option_without_value"),
        (vec!["overview", "--state", "a", "--state", "b", "--anchor", "a"], 2, "option_repeated"),
        (vec!["overview", state[0], state[1], state[2], state[3]], 6, "authority_missing"),
        (vec!["restore", "--backup", "x", "--to", "y", "--anchor", "z"], 6, "anchor_missing"),
        (vec!["backup", "--out", "b", "--anchor", "a", "--revision", "x", "--store", "authority"], 2, "store_malformed"),
        (vec!["backup", "--out", "b", "--anchor", "a", "--revision", "x", "--store", "a:other=d"], 2, "store_malformed"),
        (vec!["sweep", "--runner", "nowhere"], 6, "state_dir_unexpected"),
    ] {
        let (got, v) = ops(root, &l);
        assert_eq!((got, v["error"].as_str().unwrap_or("none")), (exit, want), "{l:?}");
        assert!(!v.to_string().contains(root.to_str().unwrap()));
    }
}

fn stop_with(dirs: &Dirs, switches: &[PathBuf], runner: &Path) -> Stopped {
    stop(Stop { dirs, clock: system_clock(), by: "owner-1", reason: "drill", switches, runner: Some(runner) })
}

#[test]
fn a_stop_throws_the_switches_of_services_and_reports_one_that_stays_on() {
    let mut w = W::with(now(), |_| {});
    w.close();
    let at = |n: &str| w.path(n);
    fs::write(at("gateway"), "enabled\n").unwrap();
    let s = stop_with(&w.dirs, &[at("gateway"), at("missing")], &at("none"));
    assert_eq!((s.ok(), s.switches_thrown), (true, 2), "{s:?}");
    assert_eq!(fs::read_to_string(at("gateway")).unwrap(), "stopped\n");
    assert!(!at("missing").exists());
    fs::create_dir(at("odd")).unwrap();
    let s = stop_with(&w.dirs, &[at("odd")], &at("none"));
    assert_eq!((s.ok(), s.halted, s.still_enabled), (false, true, 1));
}

#[test]
fn a_stop_refuses_a_switch_link_and_keeps_its_target_unchanged() {
    let w = W::with(now(), |_| {});
    let switch = w.path("switch");
    let other = w.path("other");
    fs::write(&other, "enabled\n").unwrap();
    std::os::unix::fs::symlink(&other, &switch).unwrap();
    let got = stop_with(&w.dirs, &[switch], &w.path("none"));
    assert!(got.halted);
    assert_eq!(got.still_enabled, 1);
    assert_eq!(fs::read_to_string(other).unwrap(), "enabled\n");
}

#[test]
fn a_stop_works_on_running_processes_also_when_the_authority_cannot_be_opened() {
    let w = W::with(now(), |_| {});
    let a = w.a();
    let mode = |m| fs::set_permissions(&w.dirs.dir, fs::Permissions::from_mode(m)).unwrap();
    mode(0o750);
    let s = stop_with(&w.dirs, &[], &w.path("none"));
    assert_eq!((s.ok(), s.halted, s.announced, s.authority.as_deref()), (false, false, true, Some("authority_permissions")));
    assert!(a.stopping(), "a process that was already open refuses from now on");
    assert_eq!(a.tx(NORMAL, |_, _| Ok(())).unwrap_err().code(), "halted");
    mode(0o700);
    let root = w.root.path();
    // A bad name does not keep anybody from stopping.
    let (exit, v) = ops(root, &["stop", "--state", "authority", "--anchor", "anchor", "--by", "no name!", "--reason", "drill", "--runner", "none"]);
    assert_eq!((exit, &v["halted"], a.stopping(), a.meta().unwrap().halted), (0, &json!(true), false, true));
}

#[test]
fn an_unfinished_stop_and_a_lost_state_are_visible() {
    let w = W::with(now(), |_| {});
    announce_stop(&w.dirs.anchor).unwrap();
    assert_eq!(ops(w.root.path(), &["overview", "--state", "authority", "--anchor", "anchor"]).1["stopping"], true);
    w.edit("UPDATE audit SET body = '{}' WHERE seq = 1");
    let (exit, v) = ops(w.root.path(), &["overview", "--state", "authority", "--anchor", "anchor"]);
    assert_eq!((exit, &v["audit"]["ok"]), (4, &json!(false)));
}

#[test]
fn migrate_and_compare_through_the_command() {
    let w = W::with(now(), |_| {});
    let root = w.root.path();
    fs::write(root.join("policy.json"), w.policy.to_string()).unwrap();
    let from = ["--state", "authority", "--anchor", "anchor", "--to-state", "new", "--to-anchor", "new-anchor"];
    let go = |name: &str, more: &[&str]| ops(root, &[&[name], &from[..], more].concat());
    assert_eq!(go("migrate", &["--policy", "policy.json"]), (3, json!({ "error": "original_not_halted", "detail": "" })));
    w.halt();
    let (exit, r) = go("migrate", &["--policy", "policy.json"]);
    assert_eq!((exit, &r["halted"]), (0, &json!(true)));
    assert_eq!(go("compare", &[]).1["safe_to_go_back"], true);
    Authority::open(&Dirs::new(root.join("new"), root.join("new-anchor")), system_clock()).unwrap().tx(NORMAL, |_, _| Ok(())).unwrap();
    w.revoke("record", "claim.x");
    let (exit, v) = go("compare", &[]);
    assert_eq!((exit, &v["only_in_original"]["anchor.revoked"]), (3, &json!(1)));
}

#[test]
fn the_first_run_gives_the_published_answer_and_denial() {
    let dir = tempfile::tempdir().unwrap();
    let r = first_run(dir.path(), None).unwrap();
    let same = compare(&r).unwrap();
    assert_eq!((&same["answer"], &same["denial"], &r["patch"]), (&json!(true), &json!(true), &json!("not_run")), "{r}");
    assert!(r["reasons"].as_array().unwrap().contains(&json!("vm_disposability_unattested")));
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0, "nothing is left");
}

#[test]
fn a_record_that_breaks_the_contract_is_not_saved_and_a_moved_file_is_noticed() {
    let dir = tempfile::tempdir().unwrap();
    let at = dir.path().join("k");
    assert_ne!(code(put(&at, &json!({ "id": "x" }))), "none");
    put(&at, &common::evidence("claim.one", json!({}))).unwrap();
    let f = fs::read_dir(&at).unwrap().next().unwrap().unwrap().path();
    fs::rename(f, at.join("other.json")).unwrap();
    assert_eq!(code(dsi_recovery::evidence::read(&at)), "evidence_corrupt");
}

/// Every command in the runbooks exists, with exactly these options.
#[test]
fn the_runbooks_name_only_commands_and_options_that_exist() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../../migration/security/recovery");
    let text = ["RUNBOOK.md", "INCIDENT.md", "MIGRATION.md"].map(|f| fs::read_to_string(root.join(f)).unwrap()).concat();
    let mut seen = std::collections::BTreeSet::new();
    for line in text.lines().filter_map(|l| l.trim().trim_start_matches("sudo ").strip_prefix("dsi-recovery ")) {
        let mut l = line.split_whitespace();
        let name = l.next().unwrap();
        let form = COMMANDS.iter().find(|c| c.0 == name).unwrap_or_else(|| panic!("{name}")).1;
        for o in l.filter(|w| w.starts_with("--")) {
            assert!(form.split(['[', ']', ' ']).any(|x| x == o), "{name} {o}");
        }
        seen.insert(name);
    }
    assert_eq!(seen.len(), COMMANDS.len());
}
