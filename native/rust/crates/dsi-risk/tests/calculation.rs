//! Translated from `test/integration/stack/calculation.test.mjs` and the last scenario of `flows.mjs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
use dsi_replay::canonical::digest;
use dsi_risk::calculation::{Method, SCHEMA, manifest_problems, replay};
use dsi_risk::{Error, Result, contagion};
use serde_json::{Value, json};
use std::sync::atomic::{AtomicUsize, Ordering};

fn inputs() -> Value {
    json!({"a": {"x": "1", "y": "3"}, "b": {"x": "1", "y": "0"}})
}
fn with(o: Value) -> Value {
    let mut m = json!({
        "schema": SCHEMA, "id": "ratio", "method": "division/1", "evidence_class": "deterministic_calculation", "as_of": "2026-01-01T00:00:00Z",
        "evidence": ["1".repeat(64)], "inputs_digest": digest(&inputs()).unwrap(), "metrics": {"ratio": {"unit": "ratio"}}, "assumptions": ["Synthetic input."],
    });
    o.as_object().unwrap().iter().for_each(|(k, v)| m[k] = v.clone());
    m
}
fn ratio(v: impl Into<Value>) -> Value {
    json!({"state": "calculated", "values": {"ratio": v.into()}})
}
fn nothing() -> Value {
    json!({"state": "abstained", "reason": "zero_denominator"})
}
fn divide(i: &Value) -> Result<Value> {
    let [x, y] = ["x", "y"].map(|k| i[k].as_str().unwrap());
    Ok(if y == "0" { nothing() } else { ratio(format!("{x}/{y}")) })
}
fn doubled(i: &Value) -> Result<Value> {
    let [x, y] = ["x", "y"].map(|k| i[k].as_str().unwrap().parse::<u64>().unwrap() * 2);
    Ok(if y == 0 { nothing() } else { ratio(format!("{x}/{y}")) })
}
const REFERENCE: Method = Method { name: "doubled", run: doubled };
fn go(run: fn(&Value) -> Result<Value>) -> Value {
    replay(&with(json!({})), &inputs(), Method { name: "run", run }, REFERENCE).unwrap()
}
fn blocked(run: fn(&Value) -> Result<Value>) -> Value {
    let r = go(run);
    assert_eq!(r["status"] == "blocked", r["blocked"] != json!([]));
    r["blocked"].clone()
}
fn boom(i: &Value) -> Result<Value> {
    if i["y"] == "0" { Err(Error::usage("canary_code").with("canary-7f3a")) } else { divide(i) }
}

#[test]
fn a_calculation_without_a_score_is_reproduced_and_an_abstention_counts_as_a_result() {
    let r = go(divide);
    assert_eq!([&r["status"], &r["cases"], &r["abstained"]], [&json!("reproduced"), &json!(2), &json!(1)]);
    assert_eq!(r["claims"], json!({"score": "none", "qualification": "none"}));
    // These three digests are from the old code.
    assert_eq!(r["digest"], "5e21ccf9fbfdcebb6bf437c6bc0e46ca3e0686e452eacea69bc13133c44d148c");
    assert_eq!(go(boom)["digest"], "fe91f3c59ae5c15e26bb44c79658f04941c1e5c4f9f9f70ed797198aab8126a4");
    let m = with(json!({"evidence": []}));
    let r = replay(&m, &inputs(), Method { name: "run", run: divide }, REFERENCE).unwrap();
    assert_eq!(r["digest"], "5c0d03d31f342459ba9b940b5719aa43a025c7562bf60428ef3d16b4254aad0d");
}
#[test]
fn a_metric_that_is_a_verdict_is_refused_however_it_is_written() {
    let problems = |k: &str| {
        let mut m = with(json!({}));
        m["metrics"] = json!({});
        m["metrics"][k] = json!({"unit": "x"});
        manifest_problems(&m)
    };
    for k in [
        "score",
        "credit_grade",
        "rating",
        "pd",
        "creditScore",
        "PDEstimate",
        "riskScore2",
        "probabilityOfDefault",
        "ABScore",
        "GRADE",
        "upGrade",
        "HTTPScore",
        "the.pd.x",
        "probability of default",
        "sCore",
        "pD",
        "PDs",
        "recommendations",
    ] {
        assert_eq!(problems(k), [format!("verdict_not_allowed:{k}")]);
    }
    for k in ["upgrade_cost", "underscored", "updates", "health_factor", "paymentPerDay"] {
        assert_eq!(problems(k), [""; 0], "{k}");
    }
}
#[test]
fn a_result_has_no_room_for_another_field() {
    let shape = json!(["result_invalid:a:result_shape", "result_invalid:b:result_shape"]);
    let extra: [fn(&Value) -> Result<Value>; 3] = [
        |i| divide(i).map(|mut r| (r["detail"] = json!({"grade": "A"}), r).1),
        |i| divide(i).map(|mut r| (r["riskScore"] = "900".into(), r).1),
        |i| divide(i).map(|mut r| (r["note"] = "grade A".into(), r).1),
    ];
    for run in extra {
        assert_eq!(blocked(run), shape);
    }
}
#[test]
fn wrong_invented_and_inexact_values_block_the_report() {
    assert_eq!(blocked(|_| Ok(ratio("0.3333333333333333"))), json!(["mismatch:a:ratio", "mismatch:b:state"]));
    let both = |why: &str| json!([format!("result_invalid:a:{why}"), format!("result_invalid:b:{why}")]);
    assert_eq!(blocked(|_| Ok(ratio(0.5))), both("value_not_exact"));
    assert_eq!(blocked(|_| Ok(ratio(1))), both("value_not_exact"));
    assert_eq!(blocked(|_| Ok(ratio("1/03"))), both("value_not_exact"));
    assert_eq!(blocked(|_| Ok(ratio("1e3"))), both("value_not_exact"));
    assert_eq!(blocked(|_| Ok(json!({"state": "calculated", "values": {}}))), both("metrics_differ_from_manifest"));
    assert_eq!(blocked(|_| Ok(json!({"state": "calculated", "values": {"ratio": "1", "more": "1"}}))), both("metrics_differ_from_manifest"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained"}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "Grade A"}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "a".repeat(81)}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": ""}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "1a"}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "_a"}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "aB"}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "a b"}))), both("abstention_without_reason"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "a_1"}))), json!(["mismatch:a:state", "mismatch:b:reason"]));
    assert_eq!(blocked(|_| Ok(json!({"state": "scored"}))), both("state"));
    assert_eq!(blocked(|_| Ok(json!("1/3"))), both("state"));
    assert_eq!(blocked(|_| Ok(json!({"state": "abstained", "reason": "a".repeat(80)}))), json!(["mismatch:a:state", "mismatch:b:reason"]));
}
#[test]
fn a_run_that_changes_its_answer_is_found() {
    static CALLS: AtomicUsize = AtomicUsize::new(1);
    let r = blocked(|_| Ok(ratio(CALLS.fetch_add(1, Ordering::Relaxed).to_string())));
    assert_eq!(r, json!(["mismatch:a:ratio", "mismatch:b:state", "not_deterministic:a", "not_deterministic:b"]));
}
#[test]
fn a_calculation_is_not_its_own_reference() {
    let run = |a: Method, b: Method| replay(&with(json!({})), &inputs(), a, b).unwrap()["blocked"].clone();
    assert_eq!(run(REFERENCE, Method { name: "other", ..REFERENCE }), json!(["reference_not_separate"]));
    assert_eq!(run(Method { name: "doubled", run: divide }, REFERENCE), json!(["reference_not_separate"]));
}
#[test]
fn changed_or_absent_inputs_are_refused() {
    let run = |m: &Value, i: &Value| replay(m, i, Method { name: "run", run: divide }, REFERENCE).unwrap()["blocked"].clone();
    assert_eq!(run(&with(json!({})), &json!({"a": inputs()["a"]})), json!(["inputs_changed"]));
    let none = json!({});
    assert_eq!(run(&with(json!({"inputs_digest": digest(&none).unwrap()})), &none), json!(["no_cases"]));
}
#[test]
fn a_failure_is_recorded_by_its_case_and_without_its_message() {
    let r = go(boom);
    assert_eq!([&r["status"], &r["blocked"], &r["abstained"]], [&json!("blocked"), &json!(["run_failed:b"]), &json!(0)]);
    assert!(!r.to_string().contains("canary"));
    let r = replay(&with(json!({})), &inputs(), REFERENCE, Method { name: "boom", run: boom }).unwrap();
    assert_eq!(r["blocked"], json!(["reference_failed:b"]));
    let r = replay(&with(json!({})), &inputs(), REFERENCE, Method { name: "wrong", run: |_| Ok(json!({})) }).unwrap();
    assert_eq!(r["blocked"], json!(["result_invalid:a:reference_invalid", "result_invalid:b:reference_invalid"]));
}
#[test]
fn a_manifest_that_leaves_something_open_is_refused() {
    let problems = |o: Value| manifest_problems(&with(o));
    assert_eq!(problems(json!({})), [""; 0]);
    assert_eq!(
        problems(json!({"metrics": {"ratio": {}}, "evidence": [], "evidence_class": "proven"})),
        ["evidence_class", "evidence_not_pinned", "unit_undeclared:ratio"]
    );
    assert_eq!(problems(json!({"evidence": [["1".repeat(64)]], "inputs_digest": ["1".repeat(64)]})), ["evidence_not_pinned", "inputs_not_pinned"]);
    for c in ["statistical_estimate", "simulation"] {
        assert_eq!(problems(json!({"evidence_class": c})), ["evidence_class"]);
    }
    for (o, why) in [
        (json!({"id": ""}), "method_not_named"),
        (json!({"method": null}), "method_not_named"),
        (json!({"as_of": "2026-01-01"}), "as_of"),
        (json!({"evidence": ["A".repeat(64)]}), "evidence_not_pinned"),
        (json!({"evidence": ["1".repeat(63)]}), "evidence_not_pinned"),
        (json!({"assumptions": []}), "assumptions_undeclared"),
        (json!({"assumptions": [""]}), "assumptions_undeclared"),
        (json!({"metrics": {}}), "no_metrics"),
        (json!({"score": 1}), "manifest_shape"),
        (json!({"schema": "dsi.calculation-replay/2"}), "manifest_shape"),
    ] {
        assert_eq!(problems(o), [why]);
    }
    let mut short = with(json!({}));
    short.as_object_mut().unwrap().remove("assumptions");
    assert_eq!([manifest_problems(&short), manifest_problems(&Value::Null)], [["manifest_shape"]; 2]);
}

/// The clearing engine, with its record cut down to exact values.
fn clearing(i: &Value) -> Result<Value> {
    let r = contagion::clear(i)?;
    if r["state"] != "cleared" {
        return Ok(json!({"state": "abstained", "reason": r["reason"]}));
    }
    let values: serde_json::Map<_, _> = r["payments"].as_object().unwrap().iter().map(|(n, v)| (format!("payment_{n}"), v.clone())).collect();
    Ok(json!({"state": "calculated", "values": values}))
}
/// In a chain a pays the smaller of what it owes and has. b also has what it received.
fn chain(i: &Value) -> Result<Value> {
    let n = |v: &Value| v.as_str().unwrap().parse::<u64>().unwrap();
    let a = n(&i["owes"][0]["amount"]).min(n(&i["assets"]["a"]));
    let b = n(&i["owes"][1]["amount"]).min(n(&i["assets"]["b"]) + a);
    Ok(json!({"state": "calculated", "values": {"payment_a": a.to_string(), "payment_b": b.to_string(), "payment_c": "0"}}))
}
#[test]
fn research_without_a_score_is_validated_without_inventing_one() {
    let net = |assets: Value, x: &str, y: &str| json!({"nodes": ["a", "b", "c"], "assets": assets, "owes": [{"id": "1", "from": "a", "to": "b", "amount": x}, {"id": "2", "from": "b", "to": "c", "amount": y}]});
    let inputs = json!({"contagion": net(json!({"a": "5", "b": "2", "c": "0"}), "10", "9"), "solvent": net(json!({"a": "12", "b": "0", "c": "1"}), "10", "4")});
    let m = with(json!({
        "id": "clearing.chain", "method": "clearing/1", "evidence_class": contagion::clear(&inputs["contagion"]).unwrap()["evidence_class"], "inputs_digest": digest(&inputs).unwrap(),
        "metrics": {"payment_a": {"unit": "USD"}, "payment_b": {"unit": "USD"}, "payment_c": {"unit": "USD"}}, "assumptions": ["Synthetic obligations.", "No default costs."],
    }));
    let reference = Method { name: "chain", run: chain };
    let r = replay(&m, &inputs, Method { name: "clearing", run: clearing }, reference).unwrap();
    assert_eq!([&r["status"], &r["blocked"]], [&json!("reproduced"), &json!([])]);
    assert_eq!(r["results"]["contagion"]["values"], json!({"payment_a": "5", "payment_b": "7", "payment_c": "0"}));
    let wrong = Method { name: "wrong", run: |i| clearing(i).map(|mut r| (r["values"]["payment_b"] = "8".into(), r).1) };
    assert_eq!(replay(&m, &inputs, wrong, reference).unwrap()["blocked"], json!(["mismatch:contagion:payment_b", "mismatch:solvent:payment_b"]));
}
