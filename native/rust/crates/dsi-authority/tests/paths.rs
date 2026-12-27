//! `migration/security/authority/paths.v1.json` lists every native place that acts on somebody's decision.
//!
//! The search uses patterns, as the legacy test did, so it can miss a new style.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
use dsi_policy::trust::rule;
use regex::Regex;
use serde_json::Value;
use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};

const LIST: &str = "migration/security/authority/paths.v1.json";
/// How each language opens, asks for or acts on a decision.
const ACTS: [(&str, &str); 4] = [
    (
        "go",
        r"\bbridge\.(Decisions|DecisionRequest)\b|\bAskAuthority\(|\bAuthenticate\b|\bDecisionAllows\(|\borchestration\.Open\(|\boperations\.(Connect|OpenLedger)\(|\bSubjectKind:",
    ),
    ("py", r"\bauthenticate\b|\bdecision_(from|allows)\(|\bAuthorityService\(|\.standing\("),
    (
        "rs",
        r"\bLedger::open\(|\bledger\.(run|begin|verify|check)\(|\bApprovals::[A-Z]|\b(receipt|review|approval)_problem\(|\bcheck_decision\(|\bsubmit_bundle\(",
    ),
    ("ts", r"\bauthenticate\b|\bdecisionAllows\("),
];
/// A command of the authority as text. Only a border may name one.
const COMMAND: &str = r#"["'`](decision\.(verify|objection)|operation\.(begin|confirm|check|finish|outcome|standing|reconcile))["'`]"#;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../..")
}
fn list() -> Value {
    serde_json::from_str(&fs::read_to_string(root().join(LIST)).unwrap()).unwrap()
}
/// Tests, examples and stand-ins act on made-up decisions.
fn is_test(name: &str) -> bool {
    ["tests", "test", "testdata", "examples", "authoritytest", "servicetest", "target", "node_modules"].contains(&name)
        || name.starts_with('.')
        || name.ends_with("_test.go")
        || name.ends_with("_tests.rs")
}
fn sources(dir: &Path, out: &mut BTreeSet<String>) {
    for e in fs::read_dir(dir).unwrap().map(Result::unwrap) {
        let name = e.file_name().into_string().unwrap();
        if is_test(&name) {
            continue;
        }
        if e.file_type().unwrap().is_dir() {
            sources(&e.path(), out);
        } else {
            out.insert(e.path().strip_prefix(root()).unwrap().to_str().unwrap().to_owned());
        }
    }
}
fn acts(file: &str, text: &str) -> bool {
    let end = file.rsplit('.').next().unwrap();
    ACTS.iter().find(|a| a.0 == end).is_some_and(|a| Regex::new(&format!("{}|{COMMAND}", a.1)).unwrap().is_match(text))
}

#[test]
fn every_native_place_that_acts_on_a_decision_is_listed_with_what_it_needs() {
    let v = list();
    let defines: Vec<&str> = v["definitions"].as_array().unwrap().iter().map(|d| d["path"].as_str().unwrap()).collect();
    let paths = v["paths"].as_array().unwrap();
    let listed: BTreeSet<String> = paths.iter().map(|p| p["file"].as_str().unwrap().to_owned()).collect();
    assert_eq!(listed.len(), paths.len(), "each file once");
    let mut all = BTreeSet::new();
    sources(&root().join("native"), &mut all);
    for d in &defines {
        assert!(all.iter().any(|f| f.starts_with(d)), "{d} is gone");
    }
    let found: BTreeSet<String> =
        all.into_iter().filter(|f| !defines.iter().any(|d| f.starts_with(d)) && fs::read_to_string(root().join(f)).is_ok_and(|t| acts(f, &t))).collect();
    assert_eq!(found.difference(&listed).collect::<Vec<_>>(), Vec::<&String>::new(), "add the file to {LIST}, or ask the owner of #114");
    assert_eq!(listed.difference(&found).collect::<Vec<_>>(), Vec::<&String>::new(), "gone, or no longer acts on a decision");
    for p in paths {
        let (file, open) = (&p["file"], p["open"].as_str());
        assert!(p["owner"].is_u64() && (open.is_some_and(|o| !o.is_empty()) || p["open"].is_null()), "{file}");
        let needs = p["needs"].as_str().unwrap();
        assert!(["signed", "simulated", "policy", "git", "report", "stop"].contains(&needs), "{file}");
        let without = p["without"].as_str().unwrap();
        assert!(["refused", "pending", "accepted", "accepted_and_marked", "accepted_stub_only"].contains(&without), "{file}");
        for o in p["operations"].as_array().unwrap() {
            assert!(needs == "signed" && rule(o.as_str().unwrap()).is_some(), "{file}: {o}");
        }
        // Whatever takes a decision that nobody checked says why. Only a stop may just do it.
        assert!(["refused", "pending"].contains(&without) || needs == "stop" || open.is_some(), "{file}");
        assert!(without != "accepted" || needs == "stop", "{file}");
    }
}

#[test]
fn the_search_finds_each_way_to_act_on_a_decision() {
    for (file, text) in [
        ("a.go", "d.Begin(ctx, bridge.DecisionRequest{}, e)"),
        ("a.go", "orchestration.Open(ctx, f, o)"),
        ("a.go", r#"c.Call(ctx, "operation.begin", in, &out)"#),
        ("a.py", "ok, why = decision_allows(d, kind=k)"),
        ("a.py", "ask('operation.finish', x)"),
        ("a.rs", "ledger.run(e, r, act)"),
        ("a.ts", "await call(`decision.verify`, x)"),
    ] {
        assert!(acts(file, text), "{text}");
    }
    for (file, text) in [("a.go", "x := decision.Outcome"), ("a.py", "log('operation started')"), ("a.md", "decision_allows(")] {
        assert!(!acts(file, text), "{text}");
    }
}
