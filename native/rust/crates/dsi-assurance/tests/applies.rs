//! Translated from `test/domain/assurance/assurance.test.mjs`: whether a claim
//! still applies, and why not.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::*;
use dsi_assurance::evaluate::{Answer, Cause, State, dependency_closure, evaluate, invalidations, timeline};
use dsi_assurance::records::{Register, Stage};
use dsi_replay::prng::{Prng, for_all};
use serde_json::{Value, json};
use std::collections::BTreeMap;

const FINE: (&str, Vec<&str>) = ("applies", vec![]);
fn only(cause: &'static str) -> (&'static str, Vec<&'static str>) {
    let c = Cause::ALL.iter().find(|c| c.name() == cause).unwrap_or_else(|| panic!("{cause}"));
    (c.state().name(), vec![cause])
}
fn has(a: &Answer, cause: &str) -> bool {
    causes(a).contains(&cause)
}
fn pause(a: &Answer) -> &'static str {
    a.known.as_ref().unwrap().pause_state
}
fn pending(a: &Answer) -> Vec<&str> {
    a.known.as_ref().unwrap().pending_changes.iter().map(|p| p.record_id.as_str()).collect()
}
fn not_compared(a: &Answer) -> &[&'static str] {
    &a.known.as_ref().unwrap().not_compared
}

#[test]
fn an_unchanged_claim_applies_with_its_limitation() {
    let r = reg(&[]);
    let a = ask(&r, 20, 20);
    assert_eq!((a.state, a.may_show_as_verified), ("applies", true));
    assert!(a.known.unwrap().limitation.contains("not a statement that the protocol is safe"));
    assert_eq!(
        [ask(&r, 4, 6).state, ask(&r, 1, 6).state, ask(&r, 5, 5).state, ask(&r, 4, 4).state],
        ["not_yet_effective", "not_yet_effective", "applies", "unknown_claim"]
    );
    let r = reg(&[incident(json!({"id": "zz", "subject_ids": ["elsewhere"]}))]);
    let other = evaluate(&r, "zz", &day(20), &day(20)).unwrap();
    assert_eq!((other.state, other.may_show_as_verified), ("unknown_claim", false), "a record of another kind");
    assert_eq!(code(evaluate(&r, "audit", "today", &day(20))), "bad_time");
}
#[test]
fn an_executed_upgrade_invalidates_and_leaves_the_earlier_answer_alone() {
    let mut r = reg(&[]);
    let before = ask(&r, 9, 9);
    r.add(&change(json!({}))).unwrap();
    let a = ask(&r, 10, 10);
    assert_eq!((a.state, causes(&a), a.reasons[0].record_id.as_str()), ("invalidated", vec!["implementation_changed"], "chg"));
    assert_eq!(ask(&r, 9, 9), before);
    assert_eq!([ask(&r, 9, 30).state, ask(&r, 20, 9).state], ["applies", "applies"], "not in force yet, and not known yet");
}
#[test]
fn a_proposal_changes_nothing_and_is_listed() {
    let step = |id: &str, stage: &str, n| at(change(json!({"id": id, "stage": stage, "proposal_id": "P1"})), n);
    let mut r = reg(&[step("p", "proposed", 7), step("q", "queued", 9)]);
    let a = ask(&r, 20, 20);
    assert_eq!((a.state, pending(&a)), ("applies", vec!["p", "q"]));
    assert_eq!([Stage::Proposed, Stage::Queued].to_vec(), a.known.unwrap().pending_changes.iter().map(|p| p.stage).collect::<Vec<_>>());
    assert_eq!(pending(&ask(&r, 7, 20)), ["p"], "from the moment itself");
    r.add(&step("x", "executed", 21)).unwrap();
    let a = ask(&r, 21, 21);
    assert_eq!((a.state, pending(&a).len()), ("invalidated", 0));
    let t = |n| out(&timeline(&r.view(&day(n)).unwrap(), "P1"));
    assert_eq!(t(30), json!({"proposed_at": day(7), "queued_at": day(9), "executed_at": day(21), "cancelled_at": null}));
    assert_eq!(t(20)["executed_at"], Value::Null);
    let q = with(setting("b", "proposed", 7), json!({"proposal_id": "P2"}));
    let gone = with(setting("c", "queued", 8), json!({"proposal_id": "P3", "confidence": "retracted"}));
    let r = reg(&[q, gone, setting("d", "proposed", 6)]);
    let t = |p: &str| out(&timeline(&r.view(&day(20)).unwrap(), p));
    assert_eq!((&t("P2")["proposed_at"], &t("P3")["queued_at"]), (&json!(day(7)), &Value::Null), "a retracted step is left out");
    assert_eq!(
        pending(&ask(&reg(&[change(json!({"id": "p", "stage": "proposed"})), change(json!({"id": "x", "surface": "parameter"}))]), 20, 20)),
        ["p"],
        "an unrelated change does not hide it"
    );
    assert_eq!(
        pending(&ask(&reg(&[setting("b", "proposed", 7), with(setting("a", "proposed", 7), json!({"subject_id": "oracle"}))]), 20, 20)),
        ["a", "b"],
        "in the order of the records"
    );
}
#[test]
fn a_cancellation_is_judged_for_each_proposal_and_by_date() {
    let c = |n| with(setting("c", "cancelled", n), json!({"proposal_id": "P"}));
    let x = |n, o| with(with(setting("x", "executed", n), json!({"proposal_id": "P"})), o);
    let hit = |a: Value, b: Value| has(&ask(&reg(&[a, b]), 20, 40), "execution_after_cancellation");
    let none = json!({});
    assert!(hit(c(8), x(10, none.clone())) && hit(c(8), x(8, none.clone())) && hit(c(20), x(20, none.clone())));
    assert!(!hit(c(8), x(10, json!({"proposal_id": "Q"}))), "another proposal");
    assert!(!hit(c(8), x(7, none.clone())), "executed before");
    assert!(!hit(c(8), x(10, json!({"stage": "queued"}))) && !hit(c(8), x(25, none.clone())) && !hit(c(25), x(26, none.clone())));
    assert!(!hit(setting("c", "cancelled", 8), setting("x", "executed", 10)), "no name, no link");
    assert!(!hit(with(c(8), json!({"confidence": "retracted"})), x(10, none)));
    let p = |id: &str, stage: &str, n| at(change(json!({"id": id, "stage": stage, "proposal_id": "P", "new_code_hash": h("a")})), n);
    assert!(pending(&ask(&reg(&[p("p", "proposed", 7), p("c", "cancelled", 8)]), 20, 20)).is_empty());
    assert_eq!(ask(&reg(&[p("p", "proposed", 7), p("c", "cancelled", 8), p("x", "executed", 10)]), 20, 20).state, "disputed");
}

#[test]
fn proposal_ids_do_not_link_different_deployments_or_surfaces() {
    let proposal = |id, stage, when, subject, surface| with(setting(id, stage, when), json!({"proposal_id": "P", "subject_id": subject, "surface": surface}));
    let planned = proposal("planned", "proposed", 7, "pool", "parameter");
    let oracle_cancel = proposal("oracle-cancel", "cancelled", 8, "oracle", "parameter");
    let admin_cancel = proposal("admin-cancel", "cancelled", 9, "pool", "admin");
    let r = reg(&[planned.clone(), oracle_cancel.clone(), admin_cancel.clone()]);
    assert_eq!(pending(&ask(&r, 20, 20)), ["planned"]);
    let executed = proposal("executed", "executed", 10, "pool", "parameter");
    let r = reg(&[planned, oracle_cancel, admin_cancel, executed]);
    assert!(!has(&ask(&r, 20, 20), "execution_after_cancellation"));
}

fn own(d: Value, scope: Value, more: &[Value]) -> Answer {
    ask(&register(&[&[dep(d), oracle(), scoped(json!({}), scope)], more].concat()), 20, 20)
}
fn fields(a: &Answer) -> Vec<(&'static str, Option<&'static str>)> {
    a.reasons.iter().map(|x| (x.cause.name(), x.field)).collect()
}
#[test]
fn an_unidentified_deployment_is_never_verified() {
    let none = json!({});
    let one = |d: &Value, c: Value, scope: Value| ask(&register(&[dep(d.clone()), oracle(), scoped(c, scope)]), 20, 20);
    let cases = [
        (one(&none, none.clone(), json!({"code_hash": h("c")})), "scope_mismatch"),
        (one(&none, none.clone(), json!({"code_hash": null})), "scope_code_unknown"),
        (one(&json!({"code_hash": null}), none.clone(), none.clone()), "code_hash_unknown"),
        (one(&json!({"proxy": "unknown"}), none.clone(), none.clone()), "proxy_unresolved"),
        (one(&none, none.clone(), json!({"compiler": null})), "compiler_settings_unknown"),
        (one(&none, none.clone(), json!({"compiler": compiler(json!({"evm_version": null}))})), "compiler_settings_unknown"),
        (one(&none, none.clone(), json!({"source_revision": null})), "source_revision_unknown"),
        (one(&none, json!({"deployment_id": "absent"}), none.clone()), "deployment_unknown"),
        (one(&none, json!({"valid_until": null}), none.clone()), "expiry_unknown"),
        (one(&json!({"component": null}), none.clone(), none), "component_unknown"),
    ];
    for (a, cause) in &cases {
        assert_eq!((a.state, causes(a), a.may_show_as_verified), ("unverified", vec![*cause], false));
    }
    let r = register(&[dep(json!({"effective_at": day(12)})), oracle(), claim(json!({}))]);
    assert!(has(&ask(&r, 11, 20), "deployment_unknown") && !has(&ask(&r, 12, 20), "deployment_unknown"));
}
#[test]
fn a_report_on_one_component_does_not_cover_another_with_the_same_code() {
    let a = own(json!({}), json!({"components": ["Rewards"]}), &[]);
    assert_eq!((a.state, fields(&a)), ("unverified", vec![("scope_mismatch", Some("component"))]));
    let k = a.known.unwrap();
    assert_eq!((k.covers, k.deployed_component.as_deref()), (vec!["Rewards".to_string()], Some("Pool")));
    assert_eq!(own(json!({}), json!({"components": ["Rewards", "Pool"]}), &[]).state, "applies");
    assert_eq!(own(json!({}), json!({"components": ["pool"]}), &[]).state, "unverified", "names are compared exactly");
    let r = register(&[without(dep(json!({})), "component"), oracle(), claim(json!({}))]);
    assert_eq!(now(&r), only("component_unknown"));
}
#[test]
fn another_source_or_compiler_is_a_mismatch_and_what_is_not_recorded_is_listed() {
    let none = || json!({});
    let recorded = |o: Value| with(json!({"source_revision": "synthetic-rev", "compiler": compiler(json!({}))}), o);
    assert_eq!(not_compared(&own(none(), none(), &[])), ["source_revision", "compiler"]);
    let same = own(recorded(none()), none(), &[]);
    assert_eq!((same.state, not_compared(&same).len()), ("applies", 0));
    let both = own(json!({"source_revision": "r2", "compiler": compiler(json!({"version": "0.7.0"}))}), none(), &[]);
    assert_eq!(fields(&both), [("scope_mismatch", Some("compiler")), ("scope_mismatch", Some("source_revision"))]);
    for o in [json!({"version": "0.8.1"}), json!({"optimizer_runs": 1}), json!({"evm_version": "other"}), json!({"settings_digest": h("1")})] {
        assert_eq!(fields(&own(recorded(json!({"compiler": compiler(o.clone())})), none(), &[])), [("scope_mismatch", Some("compiler"))], "{o}");
    }
    let part = own(recorded(json!({"compiler": compiler(json!({"optimizer_runs": null}))})), none(), &[]);
    assert_eq!((part.state, not_compared(&part)), ("applies", &["compiler"][..]));
    let again = |o| own(recorded(none()), none(), &[change(with(json!({"new_code_hash": h("a")}), o))]);
    assert_eq!(
        fields(&again(json!({"new_source_revision": "r2"}))),
        [("scope_mismatch", Some("source_revision"))],
        "the same bytes from another stated source"
    );
    assert_eq!(not_compared(&again(none())), ["source_revision", "compiler"], "earlier values say nothing about the new code");
    assert!(not_compared(&again(json!({"new_source_revision": "synthetic-rev", "new_compiler": compiler(json!({}))}))).is_empty());
    let after = own(none(), none(), &[change(json!({"new_source_revision": "r2", "new_compiler": compiler(json!({"version": "0.9.0"}))}))]);
    assert_eq!((causes(&after), not_compared(&after).len()), (vec!["implementation_changed"], 0), "the changed code is the reason, not its source");
}
#[test]
fn a_report_stops_with_its_withdrawal_its_period_and_its_findings() {
    let r = reg(&[claim(json!({"revision": 2, "report_status": "withdrawn", "known_at": day(30)}))]);
    assert_eq!([ask(&r, 29, 29).state, ask(&r, 30, 30).state, ask(&r, 10, 29).state], ["applies", "withdrawn", "applies"]);
    let r = reg(&[claim(json!({"revision": 2, "known_at": day(6), "valid_until": day(15)}))]);
    assert_eq!([ask(&r, 14, 14).state, ask(&r, 15, 15).state], ["applies", "invalidated"]);
    assert_eq!(ask(&r, 15, 15).reasons[0].effective_at, day(15), "the end of the period");
    for (status, state) in [
        ("open", "review_required"),
        ("acknowledged", "review_required"),
        ("fixed_unreviewed", "review_required"),
        ("fixed_reviewed", "applies"),
        ("disputed", "disputed"),
    ] {
        let r = register(&[dep(json!({})), oracle(), claim(json!({"findings": [{"id": "F", "status": status}]}))]);
        assert_eq!(ask(&r, 20, 20).state, state, "{status}");
    }
    assert_eq!(now(&reg(&[claim(json!({"revision": 2, "known_at": day(6), "claim_type": "internal_review"}))])), only("not_independent"));
}
#[test]
fn a_changed_dependency_counts_by_what_the_claim_assumed() {
    assert_eq!(now(&reg(&[of_oracle(json!({}))])), only("assumption_changed"));
    assert_eq!(now(&reg(&[at(of_oracle(json!({})), 5)])), only("assumption_changed"), "in the moment of the review");
    assert_eq!(now(&reg(&[at(of_oracle(json!({})), 3)])), FINE, "the reviewer could know");
    assert_eq!(now(&reg(&[of_oracle(json!({"effective_at": day(3)}))])), only("change_disclosed_after_review"));
    assert_eq!(now(&reg(&[of_oracle(json!({"effective_at": day(3), "known_at": day(5)}))])), FINE, "learned in the moment of the review");
    assert_eq!(now(&reg(&[of_oracle(json!({"effective_at": day(3), "known_at": day(5).replace('Z', ".001Z")}))])), only("change_disclosed_after_review"));
    assert_eq!(now(&reg(&[change(json!({"subject_id": "elsewhere"}))])), FINE);
    assert_eq!(now(&reg(&[change(json!({"confidence": "disputed", "surface": "parameter"}))])), only("change_disputed"));
    let deep = [
        dep(json!({"revision": 2, "known_at": day(2), "depends_on": ["oracle", "bridge"]})),
        dep(json!({"id": "bridge", "depends_on": ["signer"]})),
        dep(json!({"id": "signer", "depends_on": ["pool"]})),
    ];
    let r = reg(&deep);
    let view = r.view(&day(20)).unwrap();
    assert_eq!(dependency_closure(&view, "pool", &[]), ["oracle", "bridge", "signer"], "a circle ends the walk");
    assert_eq!(dependency_closure(&view, "bridge", &["bridge", "oracle"]), ["oracle", "signer", "pool"], "a subject is no dependency of itself");
    let a = ask(&reg(&[&deep[..], &[change(json!({"subject_id": "signer", "surface": "access_control"}))]].concat()), 20, 20);
    assert_eq!((a.state, a.reasons[0].via.clone().unwrap()), ("review_required", vec!["pool".to_string(), "bridge".to_string()]));
}
#[test]
fn what_lies_behind_an_assumed_subject_counts() {
    let r = |x: Option<Value>| {
        let base = [
            dep(json!({})),
            dep(json!({"id": "bridge", "depends_on": ["signer"]})),
            dep(json!({"id": "signer", "depends_on": []})),
            claim(json!({"assumes": [{"subject_id": "bridge", "surface": "bridge"}]})),
        ];
        now(&register(&base.into_iter().chain(x).collect::<Vec<_>>()))
    };
    assert_eq!(r(None), FINE);
    assert_eq!(r(Some(incident(json!({"subject_ids": ["bridge"], "confidence": "disputed"})))), only("incident_disputed"));
    assert_eq!(r(Some(incident(json!({"subject_ids": ["bridge", "bridge"]})))), only("incident_after_review"));
    assert_eq!(r(Some(change(json!({"subject_id": "signer", "surface": "access_control"})))), only("undeclared_dependency_changed"));
}
#[test]
fn a_beacon_is_judged_by_its_code() {
    let by = |id: &str, beacon: &str| dep(json!({"id": id, "proxy": "beacon", "beacon_id": beacon, "code_hash": null, "depends_on": []}));
    let last = |id: &str| dep(json!({"id": id, "depends_on": []}));
    let c = claim(json!({"assumes": []}));
    let one = [by("pool", "beacon"), last("beacon"), c.clone()];
    let r = register(&[&one[..], &[change(json!({"subject_id": "beacon"}))]].concat());
    assert_eq!((ask(&r, 9, 9).state, now(&r)), ("applies", only("implementation_changed")));
    let r = register(&[&one[..], &[change(json!({}))]].concat());
    assert_eq!((ask(&r, 9, 9).state, now(&r)), ("applies", only("proxy_unresolved")), "the proxy itself moved");
    let two = register(&[by("pool", "b1"), by("b1", "b2"), last("b2"), c.clone(), change(json!({"subject_id": "b2"}))]);
    assert_eq!((ask(&two, 9, 9).state, now(&two)), ("applies", only("implementation_changed")));
    assert!(has(&ask(&register(&[by("pool", "pool"), c]), 20, 20), "proxy_unresolved"), "a circle");
}
#[test]
fn a_return_to_reviewed_code_needs_review_only_after_the_review() {
    let to = |id: &str, n, code: &str| at(change(json!({"id": id, "new_code_hash": h(code)})), n);
    assert_eq!(now(&reg(&[to("x", 10, "b"), to("back", 12, "a")])), only("reverted_to_reviewed_code"));
    assert_eq!(now(&reg(&[to("x", 2, "b"), to("y", 3, "a")])), FINE);
    assert_eq!(now(&reg(&[to("x", 7, "b"), to("y", 8, "a")])).0, "review_required");
    assert_eq!(now(&reg(&[to("x", 3, "b"), to("back", 5, "a")])), FINE, "back in the moment of the review");
    let late = ask(&reg(&[to("x", 3, "b"), to("back", 6, "a")]), 20, 20);
    assert_eq!((causes(&late), late.reasons[0].record_id.as_str()), (vec!["reverted_to_reviewed_code"], "back"));
    assert_eq!(now(&reg(&[to("x", 3, "b"), to("y", 4, "a"), to("same", 12, "a")])), FINE, "the same code again is no change");
    assert_eq!(now(&reg(&[with(to("x", 6, "a"), json!({"effective_at": day(1)}))])), FINE, "in the moment of deployment");
    assert!(has(&ask(&reg(&[change(json!({"confidence": "disputed", "new_code_hash": h("a")}))]), 20, 20), "change_disputed"));
    assert_eq!(now(&reg(&[change(json!({"new_code_hash": null}))])).0, "unverified");
    assert_eq!(now(&reg(&[change(json!({"confidence": "retracted"}))])), FINE);
}
#[test]
fn upgrades_that_contradict_each_other_are_not_resolved() {
    for (a, b) in [("a", "b"), ("b", "a")] {
        assert_eq!(
            now(&reg(&[change(json!({"id": "c1", "new_code_hash": h(a)})), change(json!({"id": "c2", "new_code_hash": h(b)}))])),
            only("change_history_inconsistent")
        );
    }
    let same_moment = change(json!({"id": "c2", "new_code_hash": h("a"), "effective_at": day(10).replace('Z', ".000Z")}));
    assert_eq!(now(&reg(&[change(json!({"id": "c1"})), same_moment])), only("change_history_inconsistent"), "two spellings of one moment");
    let before = "2025-12-31T00:00:00Z";
    assert_eq!(now(&reg(&[change(json!({"effective_at": before, "known_at": before, "new_code_hash": h("a")}))])), only("change_history_inconsistent"));
}
#[test]
fn incidents_count_from_their_moment_and_keep_both_answers_after_a_correction() {
    assert_eq!(now(&reg(&[incident(json!({"confidence": "disputed"}))])), only("incident_disputed"));
    assert_eq!(now(&reg(&[incident(json!({"subject_ids": ["oracle"]}))])), only("incident_after_review"));
    assert_eq!(now(&reg(&[incident(json!({"subject_ids": ["elsewhere"]})), incident(json!({"id": "i2", "confidence": "retracted"}))])), FINE);
    assert_eq!(now(&reg(&[at(incident(json!({})), 5)])), only("incident_after_review"));
    let r = reg(&[at(incident(json!({})), 10)]);
    assert_eq!(causes(&ask(&r, 10, 10)), ["incident_after_review"]);
    let r = reg(&[incident(json!({"effective_at": day(11), "known_at": day(10)}))]);
    assert_eq!(ask(&r, 10, 10).state, "applies", "announced and not happened");
    let r = reg(&[incident(json!({})), incident(json!({"revision": 2, "effective_at": day(3), "known_at": day(25)}))]);
    assert_eq!(ask(&r, 11, 11).state, "applies", "not disclosed yet");
    assert_eq!([causes(&ask(&r, 24, 24)), causes(&ask(&r, 25, 25))], [["incident_after_review"], ["incident_disclosed_after_review"]]);
    assert_eq!((ask(&r, 20, 24).reasons[0].effective_at.clone(), r.history("inc").len()), (day(8), 2));
    assert_eq!(now(&reg(&[incident(json!({"effective_at": day(3), "known_at": day(4)}))])), FINE, "the reviewer could know");
}
#[test]
fn late_news_covers_code_revisions_and_the_list_of_dependencies() {
    let late = |o| change(with(json!({"subject_id": "oracle", "effective_at": day(3), "known_at": day(12)}), o));
    assert_eq!(now(&reg(&[late(json!({}))])), only("change_disclosed_after_review"));
    assert_eq!(now(&reg(&[late(json!({"known_at": day(4)}))])), FINE);
    assert_eq!(
        now(&reg(&[late(json!({"surface": "oracle", "stage": "proposed", "known_at": day(3)})), late(json!({"surface": "oracle", "revision": 2}))])),
        only("change_disclosed_after_review")
    );
    let old = |o| incident(with(json!({"effective_at": day(3), "known_at": day(4)}), o));
    let now_it_is = |o| incident(with(json!({"effective_at": day(3), "revision": 2}), o));
    assert_eq!(now(&reg(&[old(json!({"subject_ids": ["elsewhere"]})), now_it_is(json!({}))])), only("incident_disclosed_after_review"));
    assert_eq!(now(&reg(&[old(json!({"confidence": "retracted"})), now_it_is(json!({}))])), only("incident_disclosed_after_review"));
    assert_eq!(now(&reg(&[old(json!({})), now_it_is(json!({"citations": ["synthetic:other"]}))])), FINE, "only a citation was added");
}
#[test]
fn a_corrected_list_of_dependencies_needs_review() {
    let again = |o| dep(with(json!({"revision": 2, "known_at": day(12)}), o));
    assert_eq!(now(&reg(&[again(json!({"depends_on": ["oracle2"]}))])), only("dependency_record_changed"));
    assert_eq!(now(&reg(&[again(json!({"id": "oracle", "depends_on": ["signer"]}))])), only("dependency_record_changed"), "one step further");
    assert_eq!(now(&reg(&[again(json!({"source_revision": "synthetic-rev"}))])), FINE);
    // The same names in other roles: a beacon decides the code, and a dependency does not.
    let start = |beacon: &str, other: &str, n: i64| {
        dep(
            json!({"revision": n, "known_at": day(if n == 1 { 1 } else { 12 }), "proxy": "beacon", "beacon_id": beacon, "code_hash": null, "depends_on": [other]}),
        )
    };
    let leaf = |id: &str| dep(json!({"id": id, "depends_on": []}));
    let r = register(&[start("x", "y", 1), leaf("x"), leaf("y"), claim(json!({"assumes": []})), start("y", "x", 2)]);
    assert_eq!((ask(&r, 11, 11).state, now(&r)), ("applies", only("dependency_record_changed")));
}
/// The legacy code read revisions from after the moment of knowledge here, when a report was announced before its period began.
#[test]
fn nothing_from_after_the_moment_of_knowledge_is_used() {
    let base =
        [dep(json!({})), oracle(), claim(json!({"effective_at": day(9), "known_at": day(4)})), incident(json!({"effective_at": day(3), "known_at": day(4)}))];
    let before = ask(&register(&base), 20, 5);
    let after = ask(&register(&[&base[..], &[incident(json!({"revision": 2, "effective_at": day(2), "known_at": day(7)}))]].concat()), 20, 5);
    assert_eq!((before.state, after), ("applies", before));
}
#[test]
fn a_pause_is_a_control_state_and_no_invalidation() {
    let z = with(setting("z", "paused", 12), json!({"subject_id": "oracle"}));
    let r = reg(&[setting("b", "unpaused", 9), setting("a", "paused", 7), z]);
    assert_eq!([6, 7, 8, 9, 13].map(|n| pause(&ask(&r, n, 30))), ["not_recorded", "paused", "paused", "unpaused", "unpaused"]);
    assert_eq!(ask(&r, 8, 30).state, "applies");
    let changed = |o| pause(&ask(&reg(&[with(setting("a", "paused", 7), o)]), 9, 9));
    assert_eq!(
        [changed(json!({"confidence": "disputed"})), changed(json!({"confidence": "retracted"})), changed(json!({"stage": "proposed"}))],
        ["disputed", "not_recorded", "not_recorded"]
    );
    let late = |id: &str, n, stage: &str| with(setting(id, stage, n), json!({"known_at": day(30)}));
    let xs = [late("m", 8, "paused"), late("a", 9, "unpaused"), late("z", 10, "paused"), late("c", 11, "unpaused")];
    for order in [[0, 1, 2, 3], [3, 2, 1, 0], [2, 0, 3, 1]] {
        let r = reg(&order.map(|i| xs[i].clone()));
        assert_eq!([pause(&ask(&r, 20, 30)), pause(&ask(&r, 10, 30))], ["unpaused", "paused"]);
    }
}
#[test]
fn reasons_are_listed_worst_first_and_not_by_arrival() {
    let findings = json!([{"id": "F2", "status": "open"}, {"id": "F1", "status": "open"}]);
    let a = ask(
        &reg(&[
            incident(json!({})),
            incident(json!({"id": "d", "confidence": "disputed"})),
            change(json!({})),
            claim(json!({"revision": 2, "known_at": day(6), "findings": findings})),
        ]),
        20,
        20,
    );
    let rank: Vec<_> = a.reasons.iter().map(|x| State::ALL.iter().position(|s| *s == x.state)).collect();
    assert!(rank.is_sorted() && a.state == a.reasons[0].state.name());
    assert_eq!(a.reasons.iter().filter_map(|x| x.finding.as_deref()).collect::<Vec<_>>(), ["F1", "F2"]);
    let xs = [incident(json!({"id": "i2"})), incident(json!({"id": "i1"})), incident(json!({"id": "i3", "effective_at": day(3)}))];
    let back = [2, 1, 0].map(|i| xs[i].clone());
    let (a, b) = (ask(&reg(&xs), 20, 20), ask(&reg(&back), 20, 20));
    assert_eq!(a, b);
    assert_eq!(a.reasons.iter().map(|x| x.record_id.as_str()).collect::<Vec<_>>(), ["i1", "i2", "i3"]);
}
#[test]
fn notices_name_the_cause_the_times_and_the_dossiers() {
    let notes = |r: &Register, from, to, d: Value| out(&invalidations(r, &day(from), &day(to), &serde_json::from_value::<BTreeMap<_, _>>(d).unwrap()).unwrap());
    let kinds = |v: Value| v.as_array().unwrap().iter().map(|x| x["cause"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
    let r = reg(&[change(json!({"known_at": day(11)}))]);
    let want = json!([{"claim_id": "audit", "cause": "implementation_changed", "state": "invalidated", "record_id": "chg", "effective_at": day(10), "known_at": day(11), "affected_dossier_ids": ["d1", "d2"]}]);
    assert_eq!(notes(&r, 9, 20, json!({"audit": ["d2", "d1"]})), want);
    assert_eq!((notes(&r, 12, 20, json!({})), notes(&reg(&[]), 9, 20, json!({}))), (json!([]), json!([])));
    let new = register(&[dep(json!({})), oracle(), at(claim(json!({})), 10), at(change(json!({})), 15)]);
    assert_eq!(kinds(notes(&new, 9, 20, json!({}))), ["implementation_changed"], "a claim that was published in between");
    let r = reg(&[at(change(json!({})), 15), claim(json!({"revision": 2, "known_at": day(18), "report_status": "withdrawn"}))]);
    assert_eq!(kinds(notes(&r, 16, 20, json!({}))), ["report_withdrawn"], "a claim that was blocked already");
}
#[test]
fn an_answer_does_not_change_with_the_questions_before_it() {
    let mut r = reg(&[change(json!({"known_at": day(12)}))]);
    let first: Vec<_> = (5..45).map(|n| ask(&r, 20, n)).collect();
    let mut back: Vec<_> = (5..45).rev().map(|n| ask(&r, 20, n)).collect();
    back.reverse();
    assert_eq!(first, back);
    assert_eq!([first[6].state, first[7].state], ["applies", "invalidated"]);
    r.add(&claim(json!({"revision": 2, "known_at": day(13), "report_status": "withdrawn"}))).unwrap();
    assert_eq!([ask(&r, 20, 12).state, ask(&r, 20, 13).state], ["invalidated", "withdrawn"]);
}

fn some_records(g: &mut Prng) -> dsi_replay::Result<Vec<Value>> {
    let mut all = vec![];
    for i in 0..g.int(1, 7)? {
        let e = g.int(2, 40)?;
        let when =
            json!({"effective_at": day(e), "known_at": day(e + g.int(0, 10)?), "confidence": g.pick(&["confirmed", "confirmed", "disputed", "retracted"])});
        let hash = g.pick(&[Some("a"), Some("b"), None]).map(h);
        let c = json!({"id": format!("c{i}"), "subject_id": g.pick(&["pool", "oracle", "other"]), "surface": g.pick(&["implementation", "oracle", "admin"]), "stage": g.pick(&["proposed", "executed", "executed", "cancelled", "paused"]), "new_code_hash": hash, "proposal_id": g.pick(&["P", "Q"])});
        all.push(if g.chance(0.7) { change(with(c, when)) } else { incident(with(json!({"id": format!("i{i}")}), when)) });
    }
    Ok(all)
}
#[test]
fn later_knowledge_and_the_order_of_arrival_never_change_an_answer() {
    let known = |x: &Value, n: i64| x["known_at"].as_str().unwrap() <= day(n).as_str();
    for_all(
        41,
        300,
        |g| some_records(g).unwrap(),
        |rs| {
            let full = reg(rs);
            let back = reg(&rs.iter().rev().cloned().collect::<Vec<_>>());
            for n in [6, 15, 30, 50] {
                let seen = reg(&rs.iter().filter(|x| known(x, n)).cloned().collect::<Vec<_>>());
                let a = ask(&full, n, n);
                let same = a == ask(&seen, n, n) && a == ask(&back, n, n);
                if !same
                    || a.may_show_as_verified != a.reasons.is_empty()
                    || (a.state == "applies") != a.reasons.is_empty()
                    || a.reasons.iter().any(|x| x.state != x.cause.state())
                {
                    return Err(format!("day {n}: {a:?}"));
                }
            }
            Ok(())
        },
    );
}
