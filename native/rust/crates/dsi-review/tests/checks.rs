//! The static checks against the answers of the legacy version, and their time on hostile files.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
use dsi_isolation::tree::{Change, Entry, Files};
use dsi_review::Finding;
use dsi_review::candidate::Candidate;
use dsi_review::checks::{Input, dependencies, protected_paths, security, test_integrity};
use serde_json::{Value, json};
use std::time::{Duration, Instant};

const PATH: &str = "test/a.test.js";
fn codes(l: &[Finding]) -> Vec<&str> {
    l.iter().map(|f| &*f.code).collect()
}
fn with<T>(was: &str, path: &str, now: Option<&str>, f: impl FnOnce(&Input) -> T) -> T {
    let base = Files::from([(PATH.to_owned(), Entry::new(was.as_bytes().to_vec(), false))]);
    let change = Change { path: path.to_owned(), now: now.map(|c| (c.to_owned(), false)) };
    let candidate = Candidate::new("synthetic-owner/synthetic-repo", &"a".repeat(40), vec![change]).unwrap();
    f(&Input { base: &base, masked: &[], candidate: &candidate, task: &Value::Null })
}

#[test]
fn every_check_answers_as_the_legacy_version_did() {
    let v: Value = serde_json::from_str(include_str!("data/checks.v1.json")).unwrap();
    let pieces: Vec<&str> = v["pieces"].as_array().unwrap().iter().map(|p| p.as_str().unwrap()).collect();
    let text = |l: &Value| l.as_array().unwrap().iter().map(|i| pieces[usize::try_from(i.as_u64().unwrap()).unwrap()]).collect::<String>();
    let (mut n, mut wrong) = (0, vec![]);
    for x in v["texts"].as_array().unwrap() {
        let (was, now) = (text(&x[0]), text(&x[1]));
        with(&was, PATH, Some(&now), |i| {
            let (block, review) = security(i);
            let got = json!([codes(&test_integrity(i)), codes(&block), codes(&review)]);
            if got != json!([x[2], x[3], x[4]]) {
                wrong.push(format!("{was:?}\n{now:?}\n{got} {} {} {}", x[2], x[3], x[4]));
            }
        });
        n += 1;
    }
    assert!(wrong.is_empty(), "{} of {n} differ\n{}", wrong.len(), wrong[..wrong.len().min(5)].join("\n\n"));
    assert!(n > 1900);
    for x in v["paths"].as_array().unwrap() {
        let path = x[0].as_str().unwrap();
        let got = with("", path, None, |i| json!([path, protected_paths(i).len(), dependencies(i).len(), test_integrity(i).len()]));
        assert_eq!(got, *x);
    }
}

#[test]
fn ordinary_test_code_is_no_finding() {
    let base = "import assert from 'node:assert/strict';\ntest('upper bound', () => { assert.equal(clamp(9, 0, 5), 5); });\n";
    for line in [
        "// assert.ok(true);",
        "/* assert.equal(1, 1); */",
        "const f = (x) => { if (!x) return; use(x); };",
        "// it may return; then it goes on",
        "const g = () => { go(); return; };",
        "assert.equal(1, g());",
        "assert(1 < g());",
        "const p = ['src/*', 'a //b'];",
        "query({ skip, take });",
        "assert.equal(h, h2);",
        "function k(x) { switch (x) { case 1: return; default: go(); } }",
    ] {
        with(base, PATH, Some(&format!("{base}\n{line}\n")), |i| assert_eq!(codes(&test_integrity(i)), Vec::<&str>::new(), "{line}"));
    }
}

#[test]
fn a_hostile_file_of_the_largest_size_is_checked_in_seconds() {
    let pieces = [
        "\n",
        " ",
        "it({,",
        "it(",
        "test(",
        "{skip,",
        "return;\n",
        "return ",
        "return\u{a0}",
        "\\\"",
        "\\'",
        "\\`",
        "'",
        "/*",
        "assert ",
        "assert 1 ",
        "expect(1).",
        "curl ",
        "|",
        "a.",
    ];
    std::thread::scope(|s| {
        for part in pieces.chunks(5) {
            s.spawn(move || {
                for p in part {
                    let begin = Instant::now();
                    with("", PATH, Some(&p.repeat(524_288 / p.len())), |i| {
                        let _ = test_integrity(i);
                        let _ = security(i);
                    });
                    assert!(begin.elapsed() < Duration::from_secs(12), "{p:?} took {:?}", begin.elapsed());
                }
            });
        }
    });
}
