//! The lists in `migration/security/recovery/` name only tests that exist, and leave no legacy test out.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
use serde_json::Value;
use std::collections::BTreeSet;
use std::path::PathBuf;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../..")
}
fn list(name: &str, key: &str) -> Vec<Value> {
    let text = std::fs::read_to_string(root().join("migration/security/recovery").join(name)).unwrap();
    serde_json::from_str::<Value>(&text).unwrap()[key].as_array().unwrap().clone()
}
/// Every function that directly follows `#[test]` in this crate.
fn tests() -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for dir in ["dsi-recovery/tests", "dsi-recovery/src"] {
        for f in std::fs::read_dir(root().join("native/rust/crates").join(dir)).unwrap() {
            let path = f.unwrap().path();
            if path.extension().is_none_or(|e| e != "rs") {
                continue;
            }
            let text = std::fs::read_to_string(path).unwrap();
            for part in text.split("#[test]\nfn ").skip(1) {
                assert!(out.insert(part.split('(').next().unwrap().to_owned()), "one name for one test");
            }
        }
    }
    out
}
fn all_exist(names: &Value) -> bool {
    let known = tests();
    let l = names.as_array().unwrap();
    for n in l {
        assert!(known.contains(n.as_str().unwrap()), "{n}");
    }
    !l.is_empty()
}

#[test]
fn every_threat_and_every_ported_test_names_a_real_test() {
    let threats = list("threats.v1.json", "threats");
    assert_eq!(threats.iter().map(|t| t["id"].as_str().unwrap()).collect::<BTreeSet<_>>().len(), threats.len());
    for t in &threats {
        assert!(["threat", "control", "residual"].iter().all(|k| t[k].as_str().is_some_and(|s| !s.is_empty())), "{}", t["id"]);
        assert_eq!(t["status"], if all_exist(&t["tests"]) { "tested" } else { "unqualified" }, "{}", t["id"]);
    }
    let ported = list("tests.v1.json", "tests");
    assert_eq!(ported.iter().map(|t| t["legacy"].as_str().unwrap()).collect::<BTreeSet<_>>().len(), ported.len());
    for t in &ported {
        // Either a native test, or the place that it moves to.
        assert_ne!(t.get("native").is_some_and(all_exist), t["moves"].is_string(), "{}", t["legacy"]);
    }
    // While the JavaScript is there, a new test in it cannot go unnoticed.
    for dir in ["test/ops"] {
        let Ok(files) = std::fs::read_dir(root().join(dir)) else { continue };
        for f in files.map(|f| f.unwrap()) {
            let name = f.file_name().into_string().unwrap();
            if !name.ends_with(".test.mjs") {
                continue;
            }
            for line in std::fs::read_to_string(f.path()).unwrap().lines() {
                if let Some(title) = line.strip_prefix("test('").and_then(|l| l.split("',").next()) {
                    let id = format!("{dir}/{name}#{title}");
                    assert!(ported.iter().any(|t| t["legacy"] == id.as_str()), "{id}");
                }
            }
        }
    }
    // The drills are lists beside the runbooks.
    for file in ["drills", "authority-drills", "load-drills"] {
        let Ok(text) = std::fs::read_to_string(root().join(format!("ops/runbooks/{file}.mjs"))) else { continue };
        let drills: Vec<_> = text.lines().filter_map(|l| l.strip_prefix("  async '")?.split('\'').next()).collect();
        assert!(!drills.is_empty(), "{file}");
        for d in drills {
            let id = format!("test/ops/drills.test.mjs#drill: {d}");
            assert!(ported.iter().any(|t| t["legacy"] == id.as_str()), "{id}");
        }
    }
}
