//! Turns a refusal code into the next step. It never says how to get around a
//! refusal, and it repeats nothing from the request.
use serde_json::{Value, json};
use std::sync::OnceLock;

#[allow(clippy::expect_used)] // A constant. A test reads it.
fn table() -> &'static Value {
    static TABLE: OnceLock<Value> = OnceLock::new();
    TABLE.get_or_init(|| serde_json::from_str(include_str!("../data/denials.v1.json")).expect("the shipped table is checked by a test"))
}
fn steps() -> impl Iterator<Item = (&'static String, &'static Value)> {
    table()["next"].as_object().into_iter().flatten()
}
/// Every code of a refusal that the authority can give.
pub fn codes() -> Vec<&'static str> {
    steps().flat_map(|(_, x)| x["codes"].as_array().into_iter().flatten()).filter_map(Value::as_str).collect()
}
/// The same code, when the authority can give it.
pub fn known(code: &str) -> Option<&'static str> {
    codes().into_iter().find(|c| *c == code)
}
/// An unknown code is not echoed: it can come from anywhere.
pub fn explain(code: &str) -> Value {
    for (step, x) in steps() {
        if x["codes"].as_array().is_some_and(|l| l.iter().any(|c| c == code)) {
            return json!({ "code": code, "next": step, "meaning": x["meaning"], "retry_same": x["retry_same"] });
        }
    }
    json!({ "code": null, "next": "unknown_code", "meaning": "Not a code of the authority.", "retry_same": false })
}
