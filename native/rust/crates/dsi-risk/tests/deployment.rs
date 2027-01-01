//! A protocol release must be supported by evidence at the requested block and cutoff.
#![allow(clippy::unwrap_used)] // Test inputs are small synthetic fixtures.
use dsi_risk::mechanics::deployment::identify;
use serde_json::{Value, json};
use std::collections::BTreeMap;

fn view() -> Value {
    json!({
        "schema": "dsi.dossier-view.v1",
        "protocol_id": "aave-v3",
        "network": "eip155:1",
        "market": "core",
        "block": 5,
        "known_at": "2026-01-20T00:00:00Z",
        "synthetic": true,
        "entities": [
            {"id": "pool", "network": "eip155:1", "address": {"synthetic": "synthetic.pool"}},
            {"id": "implementation", "network": "eip155:1"},
            {"id": "replacement", "network": "eip155:1"}
        ],
        "claims": [
            {"id": "rollout", "subject": "pool", "predicate": "implemented_by", "object": {"entity": "implementation"},
             "effective": {"from_block": 2, "to_block": 9}, "weakest_class": "observation",
             "known_at": "2026-01-10T00:00:00Z", "review_expires_at": "2026-02-01T00:00:00Z"},
            {"id": "version", "subject": "implementation", "predicate": "release", "object": {"value": "aave-v3.7"},
             "effective": {"from_block": 4, "to_block": 8}, "weakest_class": "observation",
             "known_at": "2026-01-10T00:00:00Z", "review_expires_at": "2026-02-01T00:00:00Z"}
        ],
        "scheduled": []
    })
}

fn resolve(view: &Value) -> Value {
    let methods = BTreeMap::from([("aave-v3@aave-v3.7".to_owned(), "aave-seizure/2".to_owned())]);
    serde_json::to_value(identify(view, "pool", &methods).unwrap()).unwrap()
}

#[test]
fn expired_future_and_withdrawn_evidence_cannot_select_a_calculation() {
    for (field, value) in [
        ("effective", json!({"from_block": 6, "to_block": 8})),
        ("effective", json!({"from_block": 1, "to_block": 5})),
        ("known_at", json!("2026-01-20T00:00:00.001Z")),
        ("review_expires_at", json!("2026-01-20T00:00:00Z")),
        ("withdraws", json!(true)),
    ] {
        let mut v = view();
        v["claims"][1][field] = value;
        assert_eq!(resolve(&v)["reason"], "release_outside_view", "{field}");
    }
    let mut v = view();
    v["claims"][1]["known_at"] = json!("invalid");
    assert_eq!(resolve(&v)["reason"], "release_outside_view");
    v = view();
    v["entities"][1]["network"] = json!("eip155:8453");
    assert_eq!(resolve(&v)["reason"], "implementation_other_network");

    v = view();
    v["claims"][1]["object"]["entity"] = json!("replacement");
    assert_eq!(resolve(&v)["reason"], "release_malformed");

    v = view();
    v["synthetic"] = false.into();
    v["claims"][0].as_object_mut().unwrap().remove("known_at");
    assert_eq!(resolve(&v)["reason"], "implemented_by_outside_view");
}

#[test]
fn compatible_claims_intersect_and_conflicting_claims_fail_in_either_order() {
    let mut v = view();
    let mut second = v["claims"][1].clone();
    second["id"] = json!("version-again");
    second["effective"] = json!({"from_block": 5, "to_block": 7});
    v["claims"].as_array_mut().unwrap().push(second);
    let result = resolve(&v);
    assert_eq!(result["calculation"], "aave-seizure/2");
    assert_eq!(result["valid"], json!({"from_block": 5, "to_block": 7}));
    assert_eq!(result["claim_ids"], json!(["rollout", "version", "version-again"]));
    v["claims"][2]["object"]["value"] = json!("aave-v3.6");
    assert_eq!(resolve(&v)["reason"], "release_disputed");
    v["claims"].as_array_mut().unwrap().reverse();
    assert_eq!(resolve(&v)["reason"], "release_disputed");
}
