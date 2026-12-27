//! Translated from `test/domain/assurance/assurance.test.mjs`: what a record
//! may say, how revisions follow each other, the checklist and the adapter.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::*;
use dsi_assurance::adapter::deployments;
use dsi_assurance::checklist::{Report, checklist, gap_report};
use dsi_assurance::records::Register;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

fn alone(x: &Value) -> &'static str {
    code(Register::new().add(x))
}

#[test]
fn a_malformed_record_is_refused_with_its_reason() {
    let part = json!({"version": "1"});
    let cases = [
        (dep(json!({"id": ""})), "bad_id"),
        (dep(json!({"id": 5})), "bad_id"),
        (dep(json!({"revision": 0})), "bad_revision"),
        (dep(json!({"revision": 1.5})), "bad_revision"),
        (dep(json!({"evidence": []})), "evidence_required"),
        (dep(json!({"evidence": [""]})), "evidence_required"),
        (dep(json!({"evidence": [5]})), "evidence_required"),
        (dep(json!({"evidence": "x"})), "evidence_required"),
        (dep(json!({"effective_at": "2026-02-30T00:00:00Z"})), "bad_time"),
        (dep(json!({"known_at": 5})), "bad_time"),
        (dep(json!({"kind": "constructor"})), "bad_kind"),
        (dep(json!({"kind": "score"})), "bad_kind"),
        (dep(json!({"component": ""})), "bad_component"),
        (dep(json!({"component": 1})), "bad_component"),
        (dep(json!({"source_revision": ""})), "bad_source_revision"),
        (dep(json!({"compiler": part})), "compiler_settings_incomplete"),
        (dep(json!({"compiler": "0.8.0"})), "compiler_settings_incomplete"),
        (dep(json!({"compiler": compiler(json!({"optimizer_runs": -1}))})), "compiler_settings_incomplete"),
        (dep(json!({"proxy": "beacon"})), "bad_beacon"),
        (dep(json!({"beacon_id": "b"})), "bad_beacon"),
        (dep(json!({"proxy": "other"})), "bad_proxy"),
        (dep(json!({"code_hash": "A".repeat(64)})), "bad_code_hash"),
        (without(dep(json!({})), "code_hash"), "bad_code_hash"),
        (dep(json!({"depends_on": "oracle"})), "depends_on_required"),
        (dep(json!({"depends_on": [5]})), "depends_on_required"),
        (change(json!({"stage": "done"})), "bad_stage"),
        (change(json!({"surface": "logo"})), "bad_surface"),
        (change(json!({"confidence": "sure"})), "bad_confidence"),
        (change(json!({"subject_id": 1})), "bad_subject"),
        (change(json!({"effective_at": day(20)})), "known_before_it_happened"),
        (change(json!({"new_code_hash": "b"})), "bad_code_hash"),
        (without(change(json!({})), "new_code_hash"), "bad_code_hash"),
        (change(json!({"new_source_revision": ""})), "bad_source_revision"),
        (change(json!({"new_compiler": part})), "compiler_settings_incomplete"),
        (change(json!({"proposal_id": 5})), "bad_proposal"),
        (claim(json!({"scope": "x"})), "scope_required"),
        (claim(json!({"scope": null})), "scope_required"),
        (claim(json!({"scope": {}})), "scope_incomplete"),
        (claim(json!({"claim_type": "opinion"})), "bad_claim_type"),
        (claim(json!({"report_status": "draft"})), "bad_report_status"),
        (claim(json!({"deployment_id": null})), "bad_deployment"),
        (claim(json!({"findings": null})), "findings_required"),
        (claim(json!({"findings": [{"id": "F", "status": "gone"}]})), "bad_finding"),
        (claim(json!({"assumes": null})), "assumes_required"),
        (claim(json!({"assumes": [{"subject_id": "a", "surface": "x"}]})), "bad_surface"),
        (claim(json!({"assumes": [{"surface": "oracle"}]})), "bad_subject"),
        (claim(json!({"valid_until": "soon"})), "bad_time"),
        (without(claim(json!({})), "valid_until"), "bad_time"),
        (scoped(json!({}), json!({"components": []})), "components_required"),
        (scoped(json!({}), json!({"components": null})), "components_required"),
        (scoped(json!({}), json!({"components": [""]})), "components_required"),
        (scoped(json!({}), json!({"components": [5]})), "components_required"),
        (scoped(json!({}), json!({"source_revision": ""})), "bad_source_revision"),
        (scoped(json!({}), json!({"code_hash": "x"})), "bad_code_hash"),
        (scoped(json!({}), json!({"compiler": compiler(json!({"version": ""}))})), "compiler_settings_incomplete"),
        (scoped(json!({}), json!({"compiler": part})), "compiler_settings_incomplete"),
        (incident(json!({"subject_ids": []})), "bad_subject"),
        (incident(json!({"subject_ids": "pool"})), "bad_subject"),
        (incident(json!({"confidence": null})), "bad_confidence"),
        (json!("text"), "record_required"),
    ];
    for (x, want) in &cases {
        assert_eq!(alone(x), *want, "{x}");
    }
    let known = [
        dep(json!({"compiler": null})),
        dep(json!({"code_hash": null})),
        change(json!({"stage": "proposed", "effective_at": day(20)})),
        setting("s", "executed", 3),
        scoped(json!({"valid_until": null}), json!({"compiler": compiler(json!({"optimizer_runs": 0}))})),
    ];
    for x in known {
        assert_eq!(alone(&x), "accepted", "{x}");
    }
}
#[test]
fn a_field_that_nothing_reads_is_refused() {
    let odd = compiler(json!({"via_ir": true}));
    let cases = [
        dep(json!({"audited": true})),
        claim(json!({"note": "x"})),
        scoped(json!({}), json!({"commit": "x"})),
        scoped(json!({}), json!({"compiler": odd})),
        change(json!({"component": "Pool"})),
        incident(json!({"surface": "oracle"})),
        dep(json!({"compiler": odd})),
        claim(json!({"findings": [{"id": "F", "status": "open", "severity": "low"}]})),
        claim(json!({"assumes": [{"subject_id": "a", "surface": "oracle", "x": 1}]})),
    ];
    for x in &cases {
        assert_eq!(alone(x), "unknown_field", "{x}");
    }
    assert_eq!(alone(&dep(json!({"citations": ["synthetic:page"]}))), "accepted");
}
#[test]
fn revisions_follow_the_time_of_knowledge() {
    let mut r = reg(&[]);
    let before = r.len();
    assert_eq!(code(r.add(&claim(json!({})))), "accepted", "the same revision again");
    assert_eq!(r.len(), before);
    assert_eq!(code(r.add(&claim(json!({"valid_until": day(9)})))), "revision_conflict");
    assert_eq!(code(r.add(&claim(json!({"revision": 2, "known_at": day(4)})))), "revision_order_conflicts_with_known_at");
    assert_eq!(code(r.add(&change(json!({"id": "audit", "revision": 2})))), "kind_changed");
    assert_eq!(code(r.add(&dep(json!({"revision": 2, "effective_at": day(15), "known_at": day(15), "code_hash": h("b")})))), "record_a_change_instead");
    assert_eq!(code(r.add(&change(json!({"note": null})))), "unknown_field");
    assert!(r.history("chg").is_empty(), "a refused record leaves nothing behind");
    assert_eq!((r.len(), now(&r)), (before, ("applies", vec![])));
}
#[test]
fn revisions_of_one_moment_and_late_ones_may_arrive_in_any_order() {
    let rows =
        [dep(json!({})), dep(json!({"revision": 2})), dep(json!({"revision": 3, "known_at": day(11)})), dep(json!({"revision": 4, "known_at": day(12)}))];
    for order in [[0, 1, 2, 3], [3, 2, 1, 0], [1, 3, 0, 2]] {
        let r = register(&order.map(|i| rows[i].clone()));
        assert_eq!(r.history("pool").iter().map(|x| x.revision).collect::<Vec<_>>(), [1, 2, 3, 4]);
        let seen = |n| r.view(&day(n)).unwrap().get("pool").unwrap().revision;
        assert_eq!([seen(1), seen(10), seen(11), seen(12)], [2, 2, 3, 4], "one moment, the higher revision");
        assert_eq!(r.known_times(), [day(1), day(11), day(12)]);
    }
    let mut r = register(&rows);
    assert_eq!(code(r.add(&dep(json!({"revision": 5, "known_at": "2025-12-01T00:00:00Z"})))), "revision_order_conflicts_with_known_at");
    assert_eq!(code(r.view("today").map(|_| ())), "bad_time");
}
#[test]
fn a_refusal_names_its_reason_and_never_repeats_the_input() {
    const MARK: &str = "SYNTHETIC-SECRET-7f3a";
    let mut r = Register::new();
    let all = [
        r.add(&json!(MARK)).err(),
        r.add(&dep(json!({MARK: 1}))).err(),
        r.add(&dep(json!({"id": MARK, "proxy": MARK}))).err(),
        r.view(MARK).err(),
        gap_report(MARK, &BTreeMap::from([(MARK.to_string(), None)]), &day(1), 1).err(),
        deployments(&json!({"schema": MARK}), &BTreeMap::new()).err(),
    ];
    for (i, e) in all.into_iter().enumerate() {
        let e = e.unwrap_or_else(|| panic!("case {i} was accepted"));
        assert!(!e.to_string().contains(MARK) && !dsi_contracts::DsiError::from(e.clone()).to_string().contains(MARK), "case {i}: {e}");
    }
}

fn held(o: Value) -> BTreeMap<String, Option<String>> {
    let all = checklist().unwrap().items.into_iter().flat_map(|c| c.evidence);
    let mut out: BTreeMap<_, _> = all.map(|e| (e, Some(day(10)))).collect();
    out.extend(serde_json::from_value::<BTreeMap<_, _>>(o).unwrap());
    out
}
fn states(r: &Report) -> BTreeSet<&'static str> {
    r.gaps.iter().map(|g| g.state).collect()
}
#[test]
fn every_question_needs_evidence_and_every_citation_is_pinned() {
    let c = checklist().unwrap();
    assert_eq!((c.schema.as_str(), c.items.len()), ("dsi-assurance-checklist/1", 14));
    assert_eq!(c.items.iter().map(|i| &i.id).collect::<BTreeSet<_>>().len(), 14, "each name once");
    for i in &c.items {
        assert!(!i.evidence.is_empty() && i.question.ends_with('?'), "{}", i.id);
        assert!(i.sources.iter().all(|s| c.sources.contains_key(s)), "{}", i.id);
    }
    for s in c.sources.values() {
        assert!(s.commit.len() == 40 && s.commit.bytes().all(|b| b.is_ascii_hexdigit()) && s.repository.starts_with("https://github.com/"));
    }
}
#[test]
fn gaps_are_reported_with_dates() {
    let g = |o, n| gap_report("pool", &held(o), &day(n), 30).unwrap();
    assert_eq!([g(json!({}), 20).gaps.len(), g(json!({}), 40).gaps.len()], [0, 0]);
    assert_eq!(states(&g(json!({}), 41)), ["stale"].into());
    assert_eq!(states(&g(json!({"report": null}), 20)), ["never_verified"].into());
    assert_eq!(states(&g(json!({"report": day(21)}), 20)), ["verified_after_as_of"].into());
    let none = gap_report("pool", &BTreeMap::new(), &day(1), 30).unwrap();
    assert_eq!((none.gaps.len(), states(&none)), (none.checked, ["missing"].into()));
    assert_eq!(none.checked, checklist().unwrap().items.iter().map(|i| i.evidence.len()).sum::<usize>());
    let one = |t: &str, n: u32| {
        gap_report("pool", &BTreeMap::from([("report".to_string(), Some(day(1)))]), t, n)
            .map(|r| r.gaps.iter().find(|x| x.evidence == "report").map(|x| x.state))
    };
    assert_eq!(one(&day(2), 1).unwrap(), None, "the limit is included");
    assert_eq!(one("2026-01-02T00:00:01Z", 1).unwrap(), Some("stale"));
    assert_eq!(code(one(&day(2), 0)), "max_age_required");
    assert_eq!(code(one("today", 1)), "bad_time");
    assert_eq!(code(gap_report("p", &BTreeMap::from([("reprot".into(), None)]), &day(1), 1)), "unknown_evidence", "a misspelt name would hide a gap");
}

fn views() -> Vec<Value> {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/domain/finance/vectors/dossier-views.v1.jsonl");
    let line = |l: &str| serde_json::from_str::<Value>(l).unwrap()["view"].clone();
    std::fs::read_to_string(path).expect("the vector file is part of the repository").lines().map(line).collect()
}
fn times(view: &Value) -> BTreeMap<String, String> {
    view["entities"].as_array().unwrap().iter().map(|e| (e["id"].as_str().unwrap().into(), "2025-12-01T00:00:00Z".into())).collect()
}
#[test]
fn a_dossier_view_gives_dependencies_and_never_a_verified_claim() {
    let mut linked = 0;
    for v in views() {
        let records = deployments(&v, &times(&v)).unwrap();
        let mut r = register(&records);
        for x in &records {
            assert_eq!((&x["proxy"], &x["code_hash"], &x["component"]), (&json!("unknown"), &Value::Null, &Value::Null));
            assert!(x["known_at"].as_str() <= v["known_at"].as_str(), "nothing from after the view");
            linked += x["depends_on"].as_array().unwrap().len();
        }
        if records.iter().any(|x| x["id"] == "pool") {
            r.add(&at(claim(json!({"assumes": []})), 20)).unwrap();
            let a = ask(&r, 20, 20);
            assert_eq!((a.state, a.may_show_as_verified), ("unverified", false));
            assert_eq!(causes(&a), ["component_unknown", "proxy_unresolved"]);
        }
    }
    assert!(linked > 20, "{linked} links");
}
#[test]
fn an_incident_behind_a_dossier_link_reaches_the_claim() {
    let v = views().into_iter().max_by_key(|v| v["claims"].as_array().unwrap().len()).unwrap();
    let mut r = register(&deployments(&v, &times(&v)).unwrap());
    let view = r.view(&day(20)).unwrap();
    let all = dsi_assurance::evaluate::dependency_closure(&view, "pool", &[]);
    let far = (*all.last().unwrap()).to_owned();
    r.add(&at(claim(json!({"assumes": []})), 20)).unwrap();
    r.add(&at(incident(json!({"subject_ids": [far]})), 21)).unwrap();
    assert!(causes(&ask(&r, 25, 25)).contains(&"incident_after_review"), "{far}");
}
#[test]
fn a_view_that_cannot_be_read_gives_no_record() {
    let v = &views()[0];
    let run = |change: &dyn Fn(&mut Value), t: &BTreeMap<String, String>| {
        let mut x = v.clone();
        change(&mut x);
        code(deployments(&x, t))
    };
    let t = times(v);
    assert_eq!(run(&|_| {}, &t), "accepted");
    assert_eq!(run(&|_| {}, &BTreeMap::new()), "deployment_time_required");
    assert_eq!(run(&|x| x["schema"] = "dsi.dossier-view.v2".into(), &t), "dossier_view_required");
    assert_eq!(run(&|x| x["claims"] = Value::Null, &t), "dossier_view_required");
    assert_eq!(run(&|x| x["entities"] = json!([]), &t), "entity_unknown");
    // Either end of a link has to be an entity of the view.
    for end in ["/subject", "/object/entity"] {
        let one =
            |x: &mut Value| x["claims"].as_array_mut().unwrap().iter_mut().for_each(|c| c.pointer_mut(end).into_iter().for_each(|e| *e = "nobody".into()));
        assert_eq!(run(&one, &t), "entity_unknown", "{end}");
    }
    let each = |k: &'static str, v: Value| move |x: &mut Value| x["claims"].as_array_mut().unwrap().iter_mut().for_each(|c| c[k] = v.clone());
    assert_eq!(run(&each("known_at", json!("today")), &t), "bad_time");
    assert_eq!(run(&each("root_source_ids", json!([])), &t), "evidence_required");
}
#[test]
fn only_an_executed_upgrade_has_to_say_which_code_it_brought() {
    let bare = |stage: &str, surface: &str| code(Register::new().add(&without(change(json!({"stage": stage, "surface": surface})), "new_code_hash")));
    assert_ne!(bare("executed", "implementation"), "accepted");
    assert_eq!([bare("proposed", "implementation"), bare("executed", "parameter")], ["accepted"; 2]);
}
#[test]
fn a_register_counts_its_revisions_and_not_repeats() {
    let mut r = Register::new();
    assert_eq!((r.is_empty(), r.len()), (true, 0));
    for record in [change(json!({})), change(json!({})), change(json!({"id": "other"})), change(json!({"revision": 2, "known_at": day(11)}))] {
        r.add(&record).unwrap();
    }
    assert_eq!((r.is_empty(), r.len()), (false, 3));
}
