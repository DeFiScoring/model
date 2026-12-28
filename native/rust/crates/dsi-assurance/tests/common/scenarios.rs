//! Named situations for the projection. The example writes them as vectors, and the tests judge each by hand.
use super::*;
use dsi_assurance::completeness::Withdrawal;

pub const CHAIN: &str = "eip155:1";
/// Records, the chain of the question, the day in force, the day of knowledge and withdrawn sources with their day.
pub struct Case {
    pub name: &'static str,
    pub records: Vec<Value>,
    pub chain: &'static str,
    pub when: i64,
    pub known: i64,
    pub withdrawn: Vec<(&'static str, i64)>,
}
impl Case {
    pub fn withdrawals(&self) -> Vec<Withdrawal> {
        self.withdrawn.iter().map(|(s, n)| Withdrawal { source: (*s).into(), known_at: day(*n) }).collect()
    }
    pub fn project(&self) -> dsi_assurance::completeness::Projection {
        dsi_assurance::project(&register(&self.records), "audit", self.chain, &day(self.when), &day(self.known), &self.withdrawals()).unwrap()
    }
}
/// A contract with everything recorded.
pub fn whole(o: Value) -> Value {
    dep(with(json!({"chain_id": CHAIN, "source_revision": "synthetic-rev", "compiler": compiler(json!({}))}), o))
}
/// The usual three records, all complete, and more.
pub fn full(more: &[Value]) -> Vec<Value> {
    [&[whole(json!({})), oracle(), claim(json!({}))], more].concat()
}
/// An upgrade that says everything about its code.
pub fn upgrade(id: &str, code: &str, n: i64) -> Value {
    at(change(json!({"id": id, "new_code_hash": h(code), "new_source_revision": "synthetic-rev", "new_compiler": compiler(json!({}))})), n)
}
pub fn all() -> Vec<Case> {
    let case = |name, records| Case { name, records, chain: CHAIN, when: 20, known: 20, withdrawn: vec![] };
    let again = |n: i64, day_known: i64, o: Value| claim(with(json!({"revision": n, "known_at": day(day_known)}), o));
    let finding = |s: &str| json!({"findings": [{"id": "F1", "status": s}]});
    let from = |source: &str, x: Value| with(x, json!({"evidence": [source]}));
    let reopened = vec![again(2, 8, finding("open")), again(3, 12, finding("fixed_reviewed")), again(4, 16, finding("open"))];
    let vyper = json!({"version": "vyper:0.3.10", "optimizer_runs": null});
    vec![
        case("complete", full(&[])),
        case("no_source_or_compiler", vec![whole(json!({"source_revision": null, "compiler": null})), oracle(), claim(json!({}))]),
        case("no_chain", vec![whole(json!({"chain_id": null})), oracle(), claim(json!({}))]),
        Case { chain: "eip155:10", ..case("other_chain", full(&[])) },
        case("no_code", vec![whole(json!({"code_hash": null, "proxy": "unknown", "component": null})), oracle(), claim(json!({}))]),
        case("no_deployment", vec![oracle(), claim(json!({}))]),
        case("other_source", vec![whole(json!({"source_revision": "other-rev"})), oracle(), claim(json!({}))]),
        case("upgraded", full(&[upgrade("up", "b", 10)])),
        Case { when: 9, ..case("before_the_upgrade", full(&[upgrade("up", "b", 10)])) },
        Case { known: 11, ..case("upgrade_not_known_yet", full(&[with(upgrade("up", "b", 10), json!({"known_at": day(12)}))])) },
        case("rolled_back", full(&[upgrade("up", "b", 10), upgrade("back", "a", 15)])),
        case("same_code_without_source", full(&[change(json!({"new_code_hash": h("a")}))])),
        case("disputed_finding", full(&[again(2, 8, finding("disputed"))])),
        case("closed_finding", full(&reopened[..2])),
        case("reopened_finding", full(&reopened)),
        Case { when: 300, known: 300, ..case("expired", full(&[])) },
        case("no_period", full(&[again(2, 8, json!({"valid_until": null}))])),
        case("report_withdrawn", full(&[again(2, 8, json!({"report_status": "withdrawn"}))])),
        case("internal_review", full(&[again(2, 8, json!({"claim_type": "internal_review"}))])),
        case("proof_of_unknown_origin", full(&[again(2, 8, json!({"claim_type": "formal_verification"}))])),
        case(
            "compiler_without_optimizer",
            vec![whole(json!({"compiler": compiler(vyper.clone())})), oracle(), scoped(json!({}), json!({"compiler": compiler(vyper)}))],
        ),
        case("unrecorded_dependency", vec![whole(json!({"depends_on": ["oracle", "bridge"]})), oracle(), claim(json!({}))]),
        Case {
            withdrawn: vec![("synthetic:report", 18)],
            ..case("source_withdrawn", vec![whole(json!({})), oracle(), from("synthetic:report", claim(json!({})))])
        },
        Case {
            withdrawn: vec![("synthetic:report", 21)],
            ..case("source_withdrawn_later", vec![whole(json!({})), oracle(), from("synthetic:report", claim(json!({})))])
        },
        Case {
            withdrawn: vec![("synthetic:feed", 18)],
            ..case("source_of_a_dependency_withdrawn", vec![whole(json!({})), from("synthetic:feed", oracle()), claim(json!({}))])
        },
        Case {
            withdrawn: vec![("synthetic:wrong", 18)],
            ..case("source_of_a_retracted_change_withdrawn", full(&[from("synthetic:wrong", with(upgrade("up", "b", 10), json!({"confidence": "retracted"})))]))
        },
        case("unknown_claim", vec![whole(json!({})), oracle()]),
    ]
}
