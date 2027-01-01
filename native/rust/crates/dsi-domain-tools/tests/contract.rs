//! What a call has to state, and what is refused or gets no number.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
mod common;
use common::{ask, build, call, put, result, run};
use dsi_domain_tools::calculate::answer;
use dsi_domain_tools::catalog::{METHODS, to_value};
use dsi_replay::canonical::{canonical, digest};
use serde_json::{Value, json};

const SWAP: &str = "liquidity.constant_product";
/// Out of a pool of 1000 and 1000 with a fee of 0.3 percent: 100*997*1000/(1000*1000+100*997) = 90.66.
fn swap() -> Value {
    call(SWAP, json!({ "amount_in": "100", "reserve_in": "1000", "reserve_out": "1000" }))
}
fn code(v: &Value) -> &'static str {
    match ask(v) {
        Err(code) => code,
        Ok(a) => a.reason.unwrap_or(a.state),
    }
}
/// A call for a lending contract, which needs a chain and an observation.
fn accrue() -> Value {
    for line in include_str!("../../../../../migration/domain/finance/vectors/oracle.v1.jsonl").lines() {
        let v: Value = serde_json::from_str(line).unwrap();
        if v["case"]["family"] == "comet.accrue" && v["expected"]["status"] == "ok" {
            return call("lending.comet.accrue", v["case"]["input"].clone());
        }
    }
    panic!("no such case")
}

#[test]
fn a_good_call_gives_the_number_and_what_it_rests_on() {
    let v = swap();
    let a = ask(&v).unwrap();
    assert_eq!((a.state, &a.result["amount_out"]), ("calculated", &json!("90")));
    let r = &a.receipt;
    assert_eq!((&r["tool"]["digest"], &r["tool"]["name"]), (&json!("b".repeat(64)), &json!("domain-tools")));
    assert_eq!(
        (&r["call_digest"], &r["input_digest"], &r["result_digest"]),
        (&json!(digest(&v).unwrap()), &v["input_digest"], &json!(digest(&a.result).unwrap()))
    );
    assert_eq!((&r["as_of"], &r["evidence"], &r["basis"]), (&v["as_of"], &v["evidence"], &json!("observed")));
    assert!(!r["method"]["assumptions"].as_array().unwrap().is_empty() && !r["method"]["units"].as_str().unwrap().is_empty());
    assert_eq!(r["evidence_class"], "deterministic_calculation");
    assert_eq!(canonical(&ask(&v).unwrap().to_value().unwrap()), canonical(&a.to_value().unwrap()), "the same bytes each time");
    let mut other = build();
    other.digest = "d".repeat(64);
    assert_ne!(answer(&v, &other).unwrap().to_value().unwrap()["receipt_digest"], a.to_value().unwrap()["receipt_digest"]);
}

#[test]
fn a_call_that_is_wrong_in_itself_is_refused() {
    let evidence = swap()["evidence"][0].clone();
    let many = vec![evidence.clone(); 257];
    let cases: &[(&str, Value, &str)] = &[
        ("schema", json!("dsi.domain-call/3"), "call_schema_unknown"),
        ("method", json!("liquidity.best_guess"), "method_unknown"),
        ("method", json!("../../bin/sh"), "method_unknown"),
        ("method", json!("https://example.invalid/run"), "method_unknown"),
        ("method_version", json!("2"), "method_version_unknown"),
        ("revision", json!("main"), "revision_malformed"),
        ("as_of", json!("2026-01-01"), "as_of_malformed"),
        ("chain_id", json!("eip155:1"), "chain_not_used"),
        ("numeraire", json!("USD"), "numeraire_not_used"),
        ("input_digest", json!("0".repeat(64)), "input_digest_mismatch"),
        ("input.amount_in", json!("101"), "input_digest_mismatch"),
        ("input.amount_in", json!(0.5), "number_not_exact"),
        ("input.amount_in", json!(9_007_199_254_740_993_u64), "number_not_exact"),
        ("input.amount_in", json!([1, [0.5]]), "number_not_exact"),
        ("evidence", json!([]), "evidence_required"),
        ("evidence", json!(many), "too_much_evidence"),
        ("evidence", json!([evidence, evidence]), "evidence_listed_twice"),
        ("evidence.0.digest", json!("C".repeat(64)), "evidence_malformed"),
        ("evidence.0.id", json!("a\nb"), "evidence_malformed"),
        ("evidence.0.observed_at", json!("yesterday"), "evidence_malformed"),
        ("evidence.0.known_at", json!("2026-01-01T00:00:01Z"), "evidence_after_as_of"),
        ("evidence.0.known_at", json!("2025-12-31T23:58:59Z"), "evidence_observed_after_known"),
        ("evidence.0.chain_id", json!("eip155:999999"), "chain_unsupported"),
        ("evidence.0.chain_id", Value::Null, "block_without_chain"),
        ("evidence.0.finality", Value::Null, "finality_required"),
        ("evidence.0.finality", json!("probably"), "call_malformed"),
        ("evidence.0.block.position", json!(-1), "evidence_malformed"),
        ("evidence.0.basis", json!("assumed"), "assumption_has_no_block"),
        ("max_age_seconds", json!(-1), "call_malformed"),
        ("url", json!("https://example.invalid"), "call_malformed"),
        ("evidence.0.url", json!("https://example.invalid"), "call_malformed"),
    ];
    for (path, x, want) in cases {
        assert_eq!(code(&put(swap(), path, x.clone())), *want, "{path}");
    }
    for k in ["schema", "method", "method_version", "as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest", "input"] {
        let mut v = swap();
        v.as_object_mut().unwrap().remove(k);
        assert_eq!(code(&v), "call_malformed", "{k}: null has to be stated too");
    }
    for v in [json!(null), json!([]), json!("x"), json!({})] {
        assert_eq!(code(&v), "call_malformed");
    }
    let large = json!({ "amount_in": "1".repeat(1_100_000), "reserve_in": "1", "reserve_out": "1" });
    assert_eq!(run(SWAP, large).unwrap_err(), "input_too_large");
    let more = json!({ "amount_in": "1", "reserve_in": "1", "reserve_out": "1", "fee": "0" });
    assert_eq!(run(SWAP, more).unwrap_err(), "input_malformed", "a field that nobody reads");
}

#[test]
fn a_bound_call_requires_the_matching_deployment_evidence_units_and_build() {
    let original = swap();
    let e = &original["evidence"][0];
    let b = build();
    let units = ask(&original).unwrap().receipt["method"]["units"].clone();
    let deployment = json!({"id":"synthetic.pool", "chain_id":e["chain_id"], "block":e["block"], "evidence_digest":e["digest"]});
    let mut v = original;
    v["binding"] = json!({"units":units, "engine":{"digest":b.digest,"version":b.version}, "deployment":deployment});
    assert_eq!(code(&v), "call_malformed", "a v1 call cannot carry a v2 binding");
    v["schema"] = json!("dsi.domain-call/2");
    assert_eq!(code(&v), "deployment_evidence_mismatch", "a block alone does not identify a deployment");
    v["evidence"][0]["deployment_id"] = json!("synthetic.pool");
    let a = ask(&v).unwrap();
    assert_eq!(a.receipt["schema"], "dsi.domain-receipt/2");
    assert_eq!(a.receipt["binding"], v["binding"]);
    assert_eq!(a.result["amount_out"], "90");
    assert_eq!(code(&put(v.clone(), "binding", Value::Null)), "call_malformed");
    for (field, replacement, expected) in [
        ("binding.units", json!("USD"), "tool_units_changed"),
        ("binding.engine.digest", json!("a".repeat(64)), "tool_mismatch"),
        ("binding.engine.version", json!("0.0.0"), "tool_mismatch"),
        ("binding.deployment.evidence_digest", json!("a".repeat(64)), "deployment_evidence_mismatch"),
        ("binding.deployment.chain_id", json!("eip155:137"), "deployment_evidence_mismatch"),
        ("binding.deployment.block.hash", json!("other"), "deployment_evidence_mismatch"),
        ("binding.deployment.id", json!("synthetic.other"), "deployment_evidence_mismatch"),
        ("evidence.0.deployment_id", json!("synthetic.other"), "deployment_evidence_mismatch"),
    ] {
        assert_eq!(code(&put(v.clone(), field, replacement)), expected);
    }
    let stale = put(v.clone(), "evidence.0.observed_at", json!("2025-01-01T00:00:00Z"));
    assert_eq!(code(&stale), "evidence_stale");
    assert_ne!(ask(&stale).unwrap().receipt["call_digest"], a.receipt["call_digest"]);
}

#[test]
fn a_question_about_a_contract_names_the_right_chain() {
    let v = accrue();
    assert_eq!(code(&v), "calculated");
    let to = |id: &str| put(put(v.clone(), "chain_id", json!(id)), "evidence.0.chain_id", json!(id));
    assert_eq!(code(&put(v.clone(), "chain_id", Value::Null)), "chain_required");
    assert_eq!(code(&to("eip155:999999")), "chain_unsupported");
    assert_eq!(code(&to("solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp")), "wrong_chain_for_method");
    assert_eq!(code(&put(v.clone(), "evidence.0.chain_id", json!("eip155:137"))), "evidence_of_another_chain");
    let assumed = put(put(put(v, "evidence.0.block", Value::Null), "evidence.0.finality", Value::Null), "evidence.0.basis", json!("assumed"));
    assert_eq!(code(&assumed), "observation_required", "the state of a contract is no what-if");
}

#[test]
fn evidence_that_is_not_good_enough_gives_no_number() {
    let no_number = |v: &Value, why: &str| {
        let a = ask(v).unwrap();
        assert_eq!((a.state, a.reason, &a.result), ("abstained", Some(why), &Value::Null));
        assert_eq!((&a.receipt["state"], &a.receipt["reason"]), (&json!("abstained"), &json!(why)));
    };
    // The limit is an hour, and an hour exactly is still in it.
    let at = |t: &str| put(swap(), "evidence.0.observed_at", json!(t));
    assert_eq!(code(&at("2025-12-31T23:00:00Z")), "calculated");
    no_number(&at("2025-12-31T22:59:59.999Z"), "evidence_stale");
    // What is seen or known at the very moment of the question belongs to it, and a millisecond later does not.
    let both = |t: &str| put(at(t), "evidence.0.known_at", json!(t));
    assert_eq!(code(&both("2026-01-01T00:00:00Z")), "calculated");
    assert_eq!(code(&both("2026-01-01T00:00:00.001Z")), "evidence_after_as_of");
    // An assumption is not observed before it is known, but neither time may be after the question.
    let mut later = put(put(at("2026-01-01T00:00:01Z"), "evidence.0.block", Value::Null), "evidence.0.finality", Value::Null);
    later = put(later, "evidence.0.basis", json!("assumed"));
    assert_eq!(code(&later), "evidence_after_as_of");
    for f in ["not_final", "unknown"] {
        no_number(&put(swap(), "evidence.0.finality", json!(f)), "evidence_not_final");
    }
    let with = |over: &[(&str, Value)]| {
        let v = swap();
        let second = over.iter().fold(v["evidence"][0].clone(), |e, (k, x)| put(e, k, x.clone()));
        put(v.clone(), "evidence", json!([v["evidence"][0], second]))
    };
    no_number(&with(&[("digest", json!("d".repeat(64)))]), "evidence_conflict");
    no_number(&with(&[("id", json!("synthetic.two")), ("block.hash", json!("0xother"))]), "evidence_conflict");
    assert_eq!(code(&with(&[("id", json!("synthetic.two"))])), "calculated", "two that agree");
    // A contradiction is the first thing to say, also when the evidence is old.
    no_number(&with(&[("digest", json!("d".repeat(64))), ("observed_at", json!("2025-01-01T00:00:00Z"))]), "evidence_conflict");
}

#[test]
fn a_what_if_is_called_a_scenario() {
    for one in ["evidence.0.block", "evidence.0.finality"] {
        let half = put(put(swap(), one, Value::Null), "evidence.0.basis", json!("assumed"));
        assert_eq!(code(&half), "assumption_has_no_block");
    }
    let v = put(put(put(swap(), "evidence.0.block", Value::Null), "evidence.0.finality", Value::Null), "evidence.0.basis", json!("assumed"));
    assert_eq!(ask(&v).unwrap().receipt["basis"], "scenario");
    let old = put(v, "evidence.0.observed_at", json!("2020-01-01T00:00:00Z"));
    assert_eq!(code(&old), "calculated", "an assumption does not grow old");
}

#[test]
fn a_number_that_does_not_fit_is_an_abstention_and_no_smaller_number() {
    let max = "115792089237316195423570985008687907853269984665640564039457584007913129639935";
    let a = run(SWAP, json!({ "amount_in": max, "reserve_in": max, "reserve_out": max })).unwrap();
    assert_eq!((a.state, a.reason), ("abstained", Some("u256_overflow")));
    let above = format!("{}6", &max[..max.len() - 1]);
    for bad in [above.as_str(), "-1", "01", "1.0", "1e3", "", " 1", "0x10"] {
        assert!(run(SWAP, json!({ "amount_in": bad, "reserve_in": "1", "reserve_out": "1" })).is_err(), "{bad}");
    }
}

#[test]
fn one_step_around_every_rounding() {
    // floor(x*997*1000 / (1000*1000 + x*997)), worked out apart from the engine. An input of one unit buys nothing.
    let out = |x: &str| result(SWAP, json!({ "amount_in": x, "reserve_in": "1000", "reserve_out": "1000" }))["amount_out"].clone();
    assert_eq!([out("100"), out("101")], ["90", "91"].map(Value::from));
    assert_eq!([out("1"), out("2")], ["0", "1"].map(Value::from));
    assert_eq!(run(SWAP, json!({ "amount_in": "0", "reserve_in": "1000", "reserve_out": "1000" })).unwrap_err(), "positive_amount_required");
}

#[test]
fn the_catalog_names_its_sources_and_what_it_does_not_cover() {
    let c = to_value().unwrap();
    assert_eq!(c["methods"].as_array().unwrap().len(), METHODS.len());
    assert!(METHODS.windows(2).all(|m| m[0].id < m[1].id));
    assert!(c["unsupported"].as_object().is_some_and(|l| l.len() >= 8));
    for m in c["methods"].as_array().unwrap() {
        let id = &m["id"];
        assert!(!m["sources"].as_array().unwrap().is_empty(), "{id}");
        assert!(["measures", "units", "rounding", "version"].iter().all(|k| m[*k].as_str().is_some_and(|s| !s.is_empty())), "{id}");
        assert!(!m["assumptions"].as_array().unwrap().is_empty(), "{id}");
    }
    let text = c.to_string();
    assert!(!text.contains("probability of default") && !text.contains("docs.google") && !text.contains("/home/"));
}

/// No method may give an answer to rubbish, and none may end the program.
#[test]
fn rubbish_ends_in_a_refusal_for_every_method() {
    for m in &METHODS {
        for input in [json!(null), json!([]), json!({}), json!("x"), json!({ "a": 1 }), json!([[[]]])] {
            assert!(run(m.id, input).is_err(), "{}", m.id);
        }
    }
}

/// Every receipt quotes these texts, so a change of one has to be visible in a review. After an intended change, write the output
/// of `dsi-domain-tools methods` to the file, and raise the version of a method whose result changed.
#[test]
fn the_catalogue_is_the_reviewed_one() {
    let reviewed: Value = serde_json::from_str(include_str!("data/methods.v1.json")).unwrap();
    let now = to_value().unwrap();
    for (now, reviewed) in now["methods"].as_array().unwrap().iter().zip(reviewed["methods"].as_array().unwrap()) {
        assert_eq!(now, reviewed);
        for text in ["measures", "units", "rounding"] {
            assert!(!now[text].as_str().unwrap().is_empty(), "{}: {text}", now["id"]);
        }
        assert!(!now["sources"].as_array().unwrap().is_empty(), "{}", now["id"]);
    }
    assert_eq!(now, reviewed);
}

#[test]
fn a_receipt_names_the_sources_of_its_method_and_only_of_its_chain() {
    let listed = |id: &str| {
        let all = to_value().unwrap();
        all["methods"].as_array().unwrap().iter().find(|m| m["id"] == id).unwrap()["sources"].clone()
    };
    let r = ask(&accrue()).unwrap().receipt;
    assert_eq!(r["method"]["sources"], listed("lending.comet.accrue"), "a contract runs the same rule on every chain");
    let finality = |chain: &str| {
        // No number is needed: what an abstention rests on is stated as well.
        let v = put(put(call("chain.finality", json!({})), "chain_id", json!(chain)), "evidence.0.chain_id", json!(chain));
        let v = put(v, "evidence.0.observed_at", json!("2025-01-01T00:00:00Z"));
        let a = ask(&put(v, "evidence.0.known_at", json!("2025-01-01T00:00:00Z"))).unwrap();
        assert_eq!((a.state, a.reason), ("abstained", Some("evidence_stale")));
        a.receipt["method"]["sources"].as_array().unwrap().clone()
    };
    let (one, other) = (finality("eip155:1"), finality("eip155:10"));
    assert!(!one.is_empty() && one.iter().all(|s| s["network"] == "eip155:1"), "{one:?}");
    assert!(!other.is_empty() && other.iter().all(|s| s["network"] == "eip155:10"), "{other:?}");
}
