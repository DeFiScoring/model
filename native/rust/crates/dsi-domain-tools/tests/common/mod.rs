//! Calls with synthetic evidence.
#![allow(dead_code)]
use dsi_domain_tools::calculate::{Build, Calculated, answer};
use dsi_domain_tools::catalog::{Scope, find};
use dsi_replay::canonical::digest;
use serde_json::{Value, json};

pub const NOW: &str = "2026-01-01T00:00:00Z";

pub fn build() -> Build {
    Build { version: "0.1.0".into(), digest: "b".repeat(64) }
}
/// A good call with one fresh, final observation.
pub fn call(method: &str, input: Value) -> Value {
    let m = find(method).unwrap();
    let chain = (m.scope != Scope::AnyChain).then_some("eip155:1");
    json!({
        "schema": "dsi.domain-call/1", "method": method, "method_version": m.version, "as_of": NOW, "chain_id": chain, "revision": "a".repeat(40),
        "numeraire": m.numeraire.then_some("SYNTH-USD"), "max_age_seconds": 3600,
        "evidence": [{
            "id": "synthetic.one", "digest": "c".repeat(64), "basis": "observed", "chain_id": "eip155:1", "block": { "position": 100, "hash": "0xh100" },
            "finality": "final", "observed_at": "2025-12-31T23:59:00Z", "known_at": "2025-12-31T23:59:30Z",
        }],
        "input_digest": digest(&input).unwrap(), "input": input,
    })
}
pub fn ask(v: &Value) -> Result<Calculated, &'static str> {
    answer(v, &build()).map_err(|e| e.code)
}
pub fn run(method: &str, input: Value) -> Result<Calculated, &'static str> {
    ask(&call(method, input))
}
/// The result of a call that has to be whole.
pub fn result(method: &str, input: Value) -> Value {
    let a = run(method, input).unwrap();
    assert_eq!((a.state, a.reason), ("calculated", None), "{method}: {}", a.result);
    a.result
}
/// Puts `x` at a path with dots.
pub fn put(mut v: Value, path: &str, x: Value) -> Value {
    let mut at = &mut v;
    for k in path.split('.') {
        at = match k.parse::<usize>() {
            Ok(i) => &mut at[i],
            Err(_) => &mut at[k],
        };
    }
    *at = x;
    v
}
