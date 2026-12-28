//! Runs one recorded job: records to add, then questions.
#![allow(dead_code, clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
use dsi_assurance::records::Register;
use dsi_assurance::{checklist, evaluate as ev};
use serde_json::{Value, json};
use std::collections::BTreeMap;

pub mod scenarios;

pub fn out(x: &impl serde::Serialize) -> Value {
    serde_json::to_value(x).unwrap()
}
pub fn code<T>(r: Result<T, dsi_assurance::Error>) -> &'static str {
    r.err().map_or("accepted", |e| e.code)
}
/// `add` holds records and `ask` holds questions. The answer has a digest or a refusal for each record.
pub fn run(job: &Value) -> Value {
    let mut r = Register::new();
    let list = |k: &str| job[k].as_array().map_or(&[][..], Vec::as_slice);
    let added: Vec<Value> = list("add").iter().map(|x| r.add(x).map_or_else(|e| json!(format!("!{}", e.code)), |d| json!(d))).collect();
    let answer = |q: &Value| -> dsi_assurance::Result<Value> {
        let s = |i: usize| q[i].as_str().unwrap_or_default();
        Ok(match s(0) {
            "evaluate" => out(&ev::evaluate(&r, s(1), s(2), s(3))?),
            "timeline" => out(&ev::timeline(&r.view(s(2))?, s(1))),
            "notices" => out(&ev::invalidations(&r, s(1), s(2), &serde_json::from_value::<BTreeMap<_, _>>(q[3].clone()).unwrap())?),
            "gaps" => out(&checklist::gap_report(
                s(1),
                &serde_json::from_value(q[2].clone()).unwrap(),
                s(3),
                q[4].as_u64().and_then(|x| u32::try_from(x).ok()).unwrap_or(0),
            )?),
            "times" => out(&r.known_times()),
            other => panic!("{other}"),
        })
    };
    let answers: Vec<Value> = list("ask").iter().map(|q| answer(q).unwrap_or_else(|e| json!(format!("!{}", e.code)))).collect();
    json!({"added": added, "answers": answers})
}

/// Midnight of a day in January 2026. Later days run on into the next months.
pub fn day(n: i64) -> String {
    let start = dsi_replay::evidence::instant("2026-01-01T00:00:00Z").unwrap();
    dsi_replay::evidence::to_text(start + (n - 1) * 86_400_000).replace(".000", "")
}
pub fn h(c: &str) -> String {
    c.repeat(64)
}
/// `base` with the fields of `o` in place of its own.
pub fn with(mut base: Value, o: Value) -> Value {
    for (k, v) in o.as_object().unwrap() {
        base[k] = v.clone();
    }
    base
}
pub fn without(mut base: Value, k: &str) -> Value {
    base.as_object_mut().unwrap().remove(k);
    base
}
/// `when` sets both times.
pub fn at(base: Value, when: i64) -> Value {
    with(base, json!({"effective_at": day(when), "known_at": day(when)}))
}
pub fn dep(o: Value) -> Value {
    with(
        json!({"kind": "deployment", "id": "pool", "revision": 1, "effective_at": day(1), "known_at": day(1), "evidence": ["synthetic:doc"], "proxy": "direct", "component": "Pool", "code_hash": h("a"), "depends_on": ["oracle"]}),
        o,
    )
}
pub fn oracle() -> Value {
    dep(json!({"id": "oracle", "depends_on": []}))
}
pub fn compiler(o: Value) -> Value {
    with(json!({"version": "0.8.0", "optimizer_runs": 200, "evm_version": "synthetic", "settings_digest": h("0")}), o)
}
pub fn scoped(o: Value, scope: Value) -> Value {
    let base = json!({"kind": "claim", "id": "audit", "revision": 1, "effective_at": day(5), "known_at": day(5), "evidence": ["synthetic:doc"], "claim_type": "audit", "report_status": "published", "deployment_id": "pool", "valid_until": day(300),
        "findings": [{"id": "F1", "status": "fixed_reviewed"}], "assumes": [{"subject_id": "oracle", "surface": "oracle"}],
        "scope": with(json!({"source_revision": "synthetic-rev", "code_hash": h("a"), "compiler": compiler(json!({})), "components": ["Pool"]}), scope)});
    with(base, o)
}
pub fn claim(o: Value) -> Value {
    scoped(o, json!({}))
}
pub fn change(o: Value) -> Value {
    with(
        json!({"kind": "change", "id": "chg", "revision": 1, "effective_at": day(10), "known_at": day(10), "evidence": ["synthetic:doc"], "subject_id": "pool", "surface": "implementation", "stage": "executed", "confidence": "confirmed", "new_code_hash": h("b")}),
        o,
    )
}
/// A change that no hash can judge.
pub fn setting(id: &str, stage: &str, when: i64) -> Value {
    at(change(json!({"id": id, "stage": stage, "surface": "parameter"})), when)
}
pub fn of_oracle(o: Value) -> Value {
    with(change(json!({"subject_id": "oracle", "surface": "oracle"})), o)
}
pub fn incident(o: Value) -> Value {
    with(
        json!({"kind": "incident", "id": "inc", "revision": 1, "effective_at": day(8), "known_at": day(12), "evidence": ["synthetic:doc"], "confidence": "confirmed", "subject_ids": ["pool"]}),
        o,
    )
}
pub fn register(records: &[Value]) -> Register {
    let mut r = Register::new();
    for x in records {
        r.add(x).unwrap_or_else(|e| panic!("{e} {x}"));
    }
    r
}
/// The usual three records and more.
pub fn reg(more: &[Value]) -> Register {
    register(&[&[dep(json!({})), oracle(), claim(json!({}))], more].concat())
}
pub fn ask(r: &Register, when: i64, known: i64) -> ev::Answer {
    ev::evaluate(r, "audit", &day(when), &day(known)).unwrap()
}
/// The state and the causes on day 20.
pub fn now(r: &Register) -> (&'static str, Vec<&'static str>) {
    let a = ask(r, 20, 20);
    (a.state, causes(&a))
}
pub fn causes(a: &ev::Answer) -> Vec<&'static str> {
    a.reasons.iter().map(|x| x.cause.name()).collect()
}
/// One line of the vectors.
pub fn vector(c: &scenarios::Case) -> Value {
    let withdrawn: Vec<_> = c.withdrawals().iter().map(|w| json!({"source": w.source, "known_at": w.known_at})).collect();
    json!({"name": c.name, "records": c.records, "ask": {"claim_id": "audit", "chain_id": c.chain, "effective_at": day(c.when), "known_at": day(c.known), "withdrawn": withdrawn}, "want": out(&c.project())})
}
