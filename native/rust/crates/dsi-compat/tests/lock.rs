//! The lock, the drift report and the import gate on a synthetic website.
#![allow(clippy::unwrap_used, clippy::panic)]
use dsi_compat::{CAPABILITY_COUNT, Map, build_lock, drift, import_gate, render_matrix, review_subject};
use dsi_contracts::json::parse;
use dsi_contracts::{Result, Value, digest, pretty};
use dsi_git::Git;
use dsi_testkit::Change::{Delete, Link, Put};
use dsi_testkit::Repo;
use serde_json::json;

const C: &str = "tools/intel/contracts/a.v1.json";
const M: &str = "tools/intel/lib/a.mjs";
const GONE: &str = "tools/intel/lib/gone.mjs";

struct Fixture {
    r: Repo,
    map: Value,
}

impl Fixture {
    fn new() -> Self {
        let r = Repo::new();
        let base = r.commit(&[
            (C, r#"{"status":"accepted"}"#),
            (M, "// a\n"),
            ("test/a.mjs", "// t\n"),
            ("tools/intel/lib/b.mjs", "// b1\n"),
            ("test/b.mjs", "// t\n"),
        ]);
        r.git(&["checkout", "-q", "-b", "pending"]);
        let head = r.commit(&[("tools/intel/lib/c.mjs", "// c\n"), ("tools/intel/lib/b.mjs", "// b2\n")]);
        r.git(&["checkout", "-q", "main"]);
        let cap = |n: u64, artifacts: &[&str]| json!({ "id": format!("INT-00{n}"), "website_issue": 1000 + n, "title": format!("Capability {n}"), "title_source": "synthetic", "artifacts": artifacts, "consumers": [n + 1], "known_gaps": [] });
        let map = json!({
            "schema": "dsi.compat-map.v1", "product": { "repo": "example/product", "baseline": base }, "pull_requests": [{ "number": 7, "head": head }],
            "licence": { "disposition": "unreviewed", "note": "synthetic" }, "related": [{ "path": "README.md", "consumers": [9] }],
            "capabilities": [cap(1, &[C, M, "test/a.mjs"]), cap(2, &["tools/intel/lib/b.mjs", "test/b.mjs"]), cap(3, &["tools/intel/lib/c.mjs"]), cap(4, &[GONE])],
        });
        Self { r, map }
    }
    fn git(&self) -> Git {
        Git::new(self.r.path())
    }
    fn try_build(&self) -> Result<Value> {
        build_lock(&self.git(), &Map::new(&self.map, 4)?)
    }
    fn build(&self) -> Value {
        self.try_build().unwrap()
    }
    fn at(&mut self, commit: String) -> Value {
        self.map["product"]["baseline"] = commit.into();
        self.build()
    }
}

fn each(lock: &Value, key: &str) -> Value {
    lock["capabilities"].as_array().unwrap().iter().map(|c| c[key].clone()).collect()
}

#[test]
fn classifies_implemented_provisional_unmerged_and_missing() {
    let lock = Fixture::new().build();
    assert_eq!(each(&lock, "state"), json!(["implemented", "provisional", "unmerged", "missing"]));
    assert_eq!(each(&lock, "pending_prs"), json!([[], [7], [7], []]));
    assert_eq!(lock["capabilities"][3]["gaps"][0], format!("missing: {GONE}"));
    assert!(render_matrix(&lock).lines().any(|l| l.starts_with("| INT-004 ") && l.contains("| missing |")));
}

#[test]
fn the_lock_does_not_depend_on_map_order_the_work_tree_or_the_branch() {
    let mut f = Fixture::new();
    let first = pretty(&f.build()).unwrap();
    let capabilities = f.map["capabilities"].as_array_mut().unwrap();
    capabilities.reverse();
    capabilities.iter_mut().for_each(|c| c["artifacts"].as_array_mut().unwrap().reverse());
    f.r.put(M, b"dirty");
    f.r.git(&["checkout", "-q", "-f", "pending"]);
    assert_eq!(pretty(&f.build()).unwrap(), first);
}

#[test]
fn a_missing_file_or_a_contract_that_is_not_accepted_is_not_implemented() {
    let mut f = Fixture::new();
    f.map["capabilities"][0]["artifacts"].as_array_mut().unwrap().push("docs/intel/none.md".into());
    assert_eq!(f.build()["capabilities"][0]["state"], "provisional");
    f.map["capabilities"][0]["artifacts"].as_array_mut().unwrap().pop();
    for (text, status) in [
        (r#"{"status":"final"}"#, "final"),
        (r#"{"status":"provisional"}"#, "provisional"),
        ("{}", "undeclared"),
        ("[]", "undeclared"),
        ("{", "unreadable"),
        ("null", "unreadable"),
        (r#"{"status":7}"#, "unreadable"),
        (r#"{"status":"a","status":"accepted"}"#, "accepted"),
        ("{\"status\":\"accepted\n\"}", "unreadable"),
    ] {
        let commit = f.r.commit(&[(C, text)]);
        let row = f.at(commit)["capabilities"][0].clone();
        assert_eq!(row["declared_statuses"], json!([status]), "{text}");
        assert_eq!(row["state"] == "implemented", ["final", "accepted"].contains(&status), "{text}");
    }
}

#[test]
fn text_of_an_upstream_file_never_reaches_a_result() {
    let mut f = Fixture::new();
    let (marker, before) = ("SYNTHETIC-SECRET-MARKER do not copy", f.build());
    let text = json!({ "status": marker, "note": marker }).to_string();
    let commit = f.r.commit(&[(C, &text), (M, marker), (GONE, marker)]);
    let lock = f.at(commit.clone());
    let all = pretty(&lock).unwrap() + &render_matrix(&lock) + &pretty(&drift(&f.git(), &before, &commit).unwrap()).unwrap();
    assert!(!all.contains("SECRET-MARKER"));
    assert_eq!(lock["capabilities"][0]["declared_statuses"], json!(["unreadable"]));
}

#[test]
fn a_merged_pull_request_leaves_the_list_and_an_unrelated_one_is_refused() {
    let mut f = Fixture::new();
    f.r.git(&["merge", "-q", "--no-edit", "pending"]);
    let head = f.r.git(&["rev-parse", "HEAD"]);
    let lock = f.at(head);
    assert_eq!((&lock["pull_requests"][0]["merged"], &lock["capabilities"][2]["state"]), (&json!(true), &json!("provisional")));
    assert_eq!(lock["capabilities"][2]["pending_prs"], json!([]));
    f.r.git(&["checkout", "-q", "--orphan", "alone"]);
    f.map["pull_requests"][0]["head"] = f.r.commit(&[("x.txt", "x")]).into();
    assert_eq!(f.try_build().unwrap_err().code, "unrelated_pull_request");
}

#[test]
fn a_link_is_never_a_file_and_a_deletion_provides_nothing() {
    let mut f = Fixture::new();
    let commit = f.r.change(&[(GONE, Link("b.mjs"))]);
    let lock = f.at(commit);
    assert_eq!((&lock["artifacts"][GONE]["presence"], &lock["capabilities"][3]["state"]), (&json!("unsupported"), &json!("missing")));
    f.r.git(&["checkout", "-q", "-B", "pending"]);
    f.map["pull_requests"][0]["head"] = f.r.change(&[(GONE, Delete)]).into();
    let lock = f.build();
    assert_eq!((&lock["artifacts"][GONE]["presence"], &lock["artifacts"][GONE]["pending_prs"]), (&json!("unsupported"), &json!([7])));
}

#[test]
fn refuses_duplicate_absent_and_surplus_identifiers() {
    let map = Fixture::new().map;
    let code = |change: &dyn Fn(&mut Value)| {
        let mut m = map.clone();
        change(&mut m);
        Map::new(&m, 4).unwrap_err().code
    };
    assert_eq!(code(&|m| m["capabilities"][1]["id"] = "INT-001".into()), "duplicate_identifier");
    assert_eq!(code(&|m| m["capabilities"][1]["id"] = "INT-1".into()), "bad_capability_id");
    assert_eq!(code(&|m| m["capabilities"][1]["website_issue"] = 1001.into()), "duplicate_issue");
    assert_eq!(code(&|m| m["capabilities"][1]["website_issue"] = Value::Null), "bad_website_issue");
    assert_eq!(code(&|m| m["capabilities"][0]["artifacts"][1] = C.into()), "bad_artifacts");
    assert_eq!(code(&|m| drop(m["capabilities"].as_array_mut().unwrap().pop())), "missing_identifier");
    let more = |m: &mut Value| {
        let mut c = m["capabilities"][0].clone();
        (c["id"], c["website_issue"]) = ("INT-005".into(), 1.into());
        m["capabilities"].as_array_mut().unwrap().push(c);
    };
    assert_eq!(code(&more), "unexpected_identifier");
    assert_eq!(code(&|m| m["licence"] = Value::Null), "bad_licence");
    assert_eq!(code(&|m| m["related"] = json!([{ "path": "a", "consumers": [] }, { "path": "a", "consumers": [] }])), "duplicate_related_path");
    assert_eq!(code(&|m| m["extra_interfaces"] = json!([{ "implemented_by": ["INT-999"] }])), "unknown_identifier");
    assert_eq!(code(&|m| m["pull_requests"] = json!([{ "number": 1, "head": "a" }, { "number": 1, "head": "b" }])), "duplicate_pull_request");
    assert_eq!(code(&|m| m["product"]["baseline"] = "HEAD".into()), "bad_baseline");
    assert_eq!(code(&|m| m["schema"] = "dsi.compat-map.v2".into()), "bad_map_schema");
    assert_eq!(code(&|m| m["capabilities"][0]["title"] = 1.into()), "bad_map");
}

#[test]
fn a_changed_file_drifts_only_the_capability_that_uses_it() {
    let f = Fixture::new();
    let lock = f.build();
    let next = f.r.commit(&[(C, r#"{"status":"accepted" }"#), ("unrelated.txt", "x")]);
    let d = drift(&f.git(), &lock, &next).unwrap();
    assert_eq!((&d["changes"], &d["capabilities"], &d["consumers"]), (&json!([{ "path": C, "change": "modified" }]), &json!(["INT-001"]), &json!([2])));
    let later = f.r.change(&[(M, Delete), (GONE, Put(b"x")), ("README.md", Put(b"x"))]);
    let d = drift(&f.git(), &lock, &later).unwrap();
    let want = json!([{ "path": "README.md", "change": "added" }, { "path": C, "change": "modified" }, { "path": M, "change": "removed" }, { "path": GONE, "change": "added" }]);
    assert_eq!((&d["changes"], &d["capabilities"], &d["consumers"]), (&want, &json!(["INT-001", "INT-004"]), &json!([2, 5, 9])));
    assert_eq!(drift(&f.git(), &json!({}), &later).unwrap_err().code, "bad_lock");
}

#[test]
fn an_import_needs_a_current_approval_of_the_same_bytes() {
    let lock = Fixture::new().build();
    let vectors = std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/contracts/vectors/contracts.v1.json")).unwrap();
    let sample = parse(&vectors).unwrap()["samples"]["decision"].clone();
    let entry = |path: &str, licence: &str| {
        let sha256 = lock["artifacts"][path]["sha256"].as_str().unwrap();
        let mut decision = sample.clone();
        decision["subject"] = json!({ "kind": "contract", "digest": digest(&review_subject(path, sha256, licence)).unwrap() });
        json!({ "path": path, "sha256": sha256, "licence": licence, "decision": decision })
    };
    let gate = |rows: &[Value], path: &str, at: &str, drifted: Option<&[&str]>| {
        let v = import_gate(&lock, &json!({ "schema": "dsi.compat-reviews.v1", "reviews": rows }), path, at, drifted).unwrap();
        assert_eq!(v["allowed"] == true, v["reason"] == "approved");
        v["reason"].as_str().unwrap().to_owned()
    };
    let (now, none) = ("2026-01-02T00:00:00Z", Some(&[][..]));
    assert_eq!(gate(&[entry(C, "cleared")], C, now, none), "approved");
    assert_eq!(gate(&[entry(C, "unreviewed"), entry(C, "cleared")], C, now, none), "approved");
    assert_eq!(gate(&[], C, now, none), "review_missing");
    assert_eq!(gate(&[entry(C, "cleared")], C, now, Some(&[C])), "upstream_drift");
    assert_eq!(gate(&[entry(C, "cleared")], C, now, Some(&[M])), "approved");
    assert_eq!(gate(&[entry(C, "cleared")], C, now, None), "drift_not_checked");
    assert_eq!(gate(&[entry(C, "unreviewed")], C, now, none), "licence_not_cleared");
    let mut other = entry(C, "cleared");
    other["sha256"] = "0".repeat(64).into();
    assert_eq!(gate(&[other], C, now, none), "review_is_for_other_bytes");
    let mut other = entry(M, "cleared");
    (other["path"], other["sha256"]) = (C.into(), lock["artifacts"][C]["sha256"].clone());
    assert_eq!(gate(&[other], C, now, none), "subject_changed");
    assert_eq!(gate(&[entry(C, "cleared")], C, "2027-01-01T00:00:00Z", none), "decision_expired");
    assert_eq!(gate(&[], "tools/intel/lib/c.mjs", now, none), "artifact_unmerged");
    assert_eq!(gate(&[], GONE, now, none), "artifact_missing");
    assert_eq!(gate(&[], "constructor", now, none), "not_in_lock");
    assert_eq!(gate(&[entry(C, "cleared")], "../tools/intel/contracts/a.v1.json", now, none), "not_in_lock");
}

#[test]
fn a_missing_blob_cannot_validate_a_locked_revision() {
    let f = Fixture::new();
    let lock = f.build();
    let base = lock["product"]["commit"].as_str().unwrap();
    let blob = lock["artifacts"][C]["blob"].as_str().unwrap();
    let (fanout, name) = blob.split_at(2);
    std::fs::remove_file(f.r.path().join(".git/objects").join(fanout).join(name)).unwrap();
    let err = drift(&f.git(), &lock, base).unwrap_err();
    assert_eq!((err.kind, err.code.as_str()), (dsi_contracts::Kind::Drift, "object_missing"));
}

#[test]
fn a_non_utf8_path_cannot_alias_a_locked_utf8_path() {
    use std::ffi::OsStr;
    use std::os::unix::ffi::OsStrExt as _;

    let mut f = Fixture::new();
    let path = "tools/intel/lib/\u{ff}.txt";
    f.map["capabilities"][0]["artifacts"].as_array_mut().unwrap().push(path.into());
    let base = f.r.commit(&[(path, "approved bytes")]);
    let lock = f.at(base);
    let alias = f.r.path().join(OsStr::from_bytes(b"tools/intel/lib/\xff.txt"));
    std::fs::rename(f.r.path().join(path), alias).unwrap();
    let current = f.r.commit(&[]);
    assert_eq!(drift(&f.git(), &lock, &current).unwrap()["changes"], json!([{ "path": path, "change": "removed" }]));
}

#[test]
fn the_committed_map_lock_and_matrix_agree() {
    let read = |p: &str| std::fs::read(format!("{}/../../../../{p}", env!("CARGO_MANIFEST_DIR"))).unwrap();
    let map = Map::new(&parse(&read("compat/int-map.v1.json")).unwrap(), CAPABILITY_COUNT).unwrap();
    let lock = parse(&read("compat/website.lock.json")).unwrap();
    assert_eq!(pretty(&lock).unwrap().into_bytes(), read("compat/website.lock.json"));
    assert_eq!(render_matrix(&lock).into_bytes(), read("docs/architecture/compatibility-matrix.md"));
    assert_eq!(lock["product"]["commit"], map.baseline.as_str());
    assert_eq!(lock["capabilities"].as_array().unwrap().len(), CAPABILITY_COUNT);
}
