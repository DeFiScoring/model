//! How far a sentence about a claim may go (#230).
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::scenarios::{CHAIN, Case, all, full, upgrade, whole};
use common::*;
use dsi_assurance::completeness::{Projection, SCHEMA, Statement, Status, Withdrawal, project};
use dsi_assurance::evaluate::LIMITATION;
use dsi_assurance::records::Surface;
use dsi_replay::canonical::{canonical, digest};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

#[test]
fn a_matching_implementation_on_another_chain_cannot_back_a_proxy_review() {
    let proxy = whole(json!({"proxy": "beacon", "beacon_id": "beacon", "code_hash": null}));
    let beacon = whole(json!({"id": "beacon", "chain_id": "eip155:10", "proxy": "none"}));
    let reg = register(&[proxy, beacon, oracle(), claim(json!({}))]);
    let checked = project(&reg, "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
    assert_eq!((checked.statement, checked.because), (Statement::Withheld, Some("beacon_chain_conflict")));
}

#[test]
fn contradictory_implementation_records_withhold_the_projection() {
    let r = register(&full(&[upgrade("one", "b", 12), upgrade("two", "c", 12)]));
    let p = project(&r, "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
    assert_eq!((p.state, p.statement, p.because), ("unverified", Statement::Withheld, Some("change_history_inconsistent")));
}

#[test]
fn equal_code_hashes_do_not_hide_contradictory_build_records() {
    let incomplete = with(upgrade("b-incomplete", "a", 12), json!({"new_source_revision": null, "new_compiler": null}));
    let first = upgrade("a-first", "a", 12);
    for changed in [json!({"new_source_revision": "a-different-revision"}), json!({"new_compiler": compiler(json!({"optimizer_runs": 1}))})] {
        let last = with(upgrade("c-last", "a", 12), changed);
        let r = register(&full(&[first.clone(), incomplete.clone(), last]));
        let p = project(&r, "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
        assert_eq!((p.statement, p.because), (Statement::Withheld, Some("change_history_inconsistent")));
    }
}

#[test]
fn a_governance_timeline_cites_dated_stages_within_one_deployment_and_surface() {
    let step = |id: &str, stage: &str, when, details| {
        with(at(change(json!({"id": id, "stage": stage, "surface": "governance", "proposal_id": "P", "evidence": [id]})), when), details)
    };
    let proposal = step("proposal", "proposed", 7, json!({}));
    let queued = step("queue", "queued", 10, json!({}));
    let executed = step("execution", "executed", 12, json!({"known_at": day(15)}));
    let wrong = step("other-surface", "cancelled", 11, json!({"surface": "admin"}));
    let foreign = step("other-deployment", "cancelled", 11, json!({"subject_id": "oracle"}));
    let later = step("later-pause", "paused", 18, json!({}));
    let mut r = register(&full(&[proposal, queued, executed.clone(), wrong, foreign, later]));
    let query = |reg: &dsi_assurance::records::Register, chain, effective, known, withdrawals: &[Withdrawal]| {
        reg.view(&day(known)).unwrap().governance_timeline(chain, "pool", Surface::Governance, "P", &day(effective), withdrawals).unwrap()
    };
    let at = query(&r, CHAIN, 14, 14, &[]);
    let stages = |value: &dsi_assurance::completeness::GovernanceTimeline| value.events.iter().map(|event| event.stage.name()).collect::<Vec<_>>();
    assert_eq!((at.status, stages(&at)), ("recorded", vec!["proposed", "queued"]));
    let current = query(&r, CHAIN, 15, 20, &[]);
    assert_eq!(stages(&current), ["proposed", "queued", "executed"]);
    assert_eq!(current.deployment.as_ref().unwrap().record_id, "pool");
    let evidence = &current.events[2].citation;
    assert_eq!((evidence.revision, &evidence.digest, &evidence.effective_at, &evidence.known_at), (1, &digest(&executed).unwrap(), &day(12), &day(15)));
    assert_eq!(evidence.sources, ["execution"]);
    assert!(query(&r, "eip155:10", 15, 20, &[]).events.is_empty());

    let withdrawn = [Withdrawal { source: "execution".into(), known_at: day(21) }];
    assert_eq!(query(&r, CHAIN, 15, 20, &withdrawn), current);
    let lost = query(&r, CHAIN, 15, 21, &withdrawn);
    assert_eq!((lost.status, lost.reason, stages(&lost)), ("withheld", Some("evidence_withdrawn"), vec!["proposed", "queued"]));
    assert_eq!(lost.withdrawn_evidence[0].record_id, "execution");

    r.add(&step("actual-cancellation", "cancelled", 11, json!({"known_at": day(21)}))).unwrap();
    let conflict = query(&r, CHAIN, 15, 21, &[]);
    assert_eq!((conflict.status, conflict.reason), ("withheld", Some("execution_after_cancellation")));
    assert_eq!(stages(&conflict), ["proposed", "queued", "cancelled", "executed"]);

    r.add(&with(executed, json!({"revision": 2, "known_at": day(22), "confidence": "retracted"}))).unwrap();
    assert_eq!(stages(&query(&r, CHAIN, 18, 22, &[])), ["proposed", "queued", "cancelled", "paused"]);
    assert_eq!(query(&r, CHAIN, 15, 20, &[]), current, "a later correction preserves the historical answer");
}

#[test]
fn knowing_a_dependency_early_does_not_make_it_effective_early() {
    let target = whole(json!({"depends_on": ["oracle"]}));
    let later = with(oracle(), json!({"effective_at": day(25), "known_at": day(12), "evidence": ["later-oracle"]}));
    let reg = register(&[target, later, claim(json!({}))]);
    let gone = [Withdrawal { source: "later-oracle".into(), known_at: day(15) }];
    let before = project(&reg, "audit", CHAIN, &day(20), &day(26), &gone).unwrap();
    assert_eq!(before.unrecorded_dependencies, ["oracle"]);
    assert!(before.withdrawn_evidence.is_empty());
    let after = project(&reg, "audit", CHAIN, &day(25), &day(26), &gone).unwrap();
    assert_eq!((after.statement, after.because), (Statement::Withheld, Some("evidence_withdrawn")));
}

#[test]
fn observed_and_inferred_incidents_require_review_without_becoming_confirmed() {
    for (confidence, reason) in [("observed", "incident_observed"), ("inferred", "incident_inferred")] {
        let mut ledger = register(&full(&[json!({
            "kind": "incident", "id": "reported", "revision": 1, "subject_ids": ["pool"], "confidence": confidence,
            "effective_at": day(12), "known_at": day(15), "evidence": ["one-report"]
        })]));
        let before = project(&ledger, "audit", CHAIN, &day(14), &day(14), &[]).unwrap();
        assert_eq!(before.statement, Statement::CompleteWithinScope);
        let observed = project(&ledger, "audit", CHAIN, &day(15), &day(15), &[]).unwrap();
        assert_eq!((observed.statement, observed.because), (Statement::ReviewRequired, Some(reason)));
        assert!(observed.citations.iter().any(|r| r.sources == ["one-report"]));
        ledger
            .add(&json!({
                "kind": "incident", "id": "reported", "revision": 2, "subject_ids": ["pool"], "confidence": "disputed",
                "effective_at": day(13), "known_at": day(16), "evidence": ["independent-correction"]
            }))
            .unwrap();
        let corrected = project(&ledger, "audit", CHAIN, &day(15), &day(16), &[]).unwrap();
        assert_eq!((corrected.statement, corrected.because), (Statement::Withheld, Some("incident_disputed")));
        assert_eq!(corrected.reasons[0].effective_at, day(13));
        assert_eq!(project(&ledger, "audit", CHAIN, &day(15), &day(15), &[]).unwrap(), observed);
    }
}

fn status(p: &Projection, field: &str) -> Status {
    p.compared.iter().find(|r| r.field == field).unwrap().status
}
/// A name, a statement, its reason, the missing parts and the parts that differ.
type Want = (&'static str, &'static str, Option<&'static str>, &'static [&'static str], &'static [&'static str]);
/// Written by hand: the statement, its reason, the missing parts and the parts that differ.
const WANT: &[Want] = &[
    ("complete", "complete_within_scope", None, &[], &[]),
    (
        "no_source_or_compiler",
        "incomplete",
        Some("comparison_incomplete"),
        &["source_revision", "compiler.version", "compiler.optimizer_runs", "compiler.evm_version", "compiler.settings_digest"],
        &[],
    ),
    ("no_chain", "incomplete", Some("comparison_incomplete"), &["chain_id"], &[]),
    ("other_chain", "withheld", Some("records_contradict"), &[], &["chain_id"]),
    (
        "no_code",
        "unverified",
        Some("component_unknown"),
        &["component", "code_hash", "source_revision", "compiler.version", "compiler.optimizer_runs", "compiler.evm_version", "compiler.settings_digest"],
        &[],
    ),
    (
        "no_deployment",
        "unverified",
        Some("deployment_unknown"),
        &[
            "chain_id",
            "component",
            "code_hash",
            "source_revision",
            "compiler.version",
            "compiler.optimizer_runs",
            "compiler.evm_version",
            "compiler.settings_digest",
        ],
        &[],
    ),
    ("other_source", "withheld", Some("records_contradict"), &[], &["source_revision"]),
    ("upgraded", "withheld", Some("implementation_changed"), &[], &["code_hash"]),
    ("before_the_upgrade", "complete_within_scope", None, &[], &[]),
    ("upgrade_not_known_yet", "complete_within_scope", None, &[], &[]),
    ("rolled_back", "review_required", Some("reverted_to_reviewed_code"), &[], &[]),
    (
        "same_code_without_source",
        "incomplete",
        Some("comparison_incomplete"),
        &["source_revision", "compiler.version", "compiler.optimizer_runs", "compiler.evm_version", "compiler.settings_digest"],
        &[],
    ),
    ("disputed_finding", "withheld", Some("finding_disputed"), &[], &[]),
    ("closed_finding", "complete_within_scope", None, &[], &[]),
    ("reopened_finding", "review_required", Some("finding_open"), &[], &[]),
    ("expired", "withheld", Some("expired"), &[], &[]),
    ("no_period", "unverified", Some("expiry_unknown"), &["valid_until"], &[]),
    ("report_withdrawn", "withheld", Some("report_withdrawn"), &[], &[]),
    ("internal_review", "review_required", Some("not_independent"), &[], &[]),
    ("proof_of_unknown_origin", "incomplete", Some("comparison_incomplete"), &["independence"], &[]),
    ("compiler_without_optimizer", "unverified", Some("compiler_settings_unknown"), &["compiler.optimizer_runs"], &[]),
    ("unrecorded_dependency", "incomplete", Some("comparison_incomplete"), &["dependencies"], &[]),
    ("source_withdrawn", "withheld", Some("evidence_withdrawn"), &[], &[]),
    ("source_withdrawn_later", "complete_within_scope", None, &[], &[]),
    ("source_of_a_dependency_withdrawn", "withheld", Some("evidence_withdrawn"), &[], &[]),
    ("source_of_a_retracted_change_withdrawn", "complete_within_scope", None, &[], &[]),
    ("unknown_claim", "unavailable", Some("claim_unknown"), &[], &[]),
];
#[test]
fn every_named_situation_gives_the_statement_that_was_written_by_hand() {
    let cases = all();
    assert_eq!(cases.iter().map(|c| c.name).collect::<Vec<_>>(), WANT.iter().map(|w| w.0).collect::<Vec<_>>());
    for (c, (name, statement, because, missing, contradicted)) in cases.iter().zip(WANT) {
        let p = c.project();
        assert_eq!((p.statement.name(), p.because), (*statement, *because), "{name}");
        assert_eq!((&p.missing[..], &p.contradicted[..]), (*missing, *contradicted), "{name}");
        assert_eq!((p.schema, p.limitation), (SCHEMA, LIMITATION), "{name}");
    }
    let seen: BTreeSet<_> = WANT.iter().map(|w| w.1).collect();
    assert_eq!(seen.len(), Statement::ALL.len(), "every statement occurs");
}

/// All combinations of what can be known about one claim, against a rule that was written apart from the code.
#[test]
fn the_truth_table_never_calls_a_partial_comparison_complete() {
    let sides = ["same", "not_deployed", "not_reported", "other"]; // of the source, the compiler and the code
    let mut counts = BTreeMap::new();
    let mut rows = 0;
    for chain in ["same", "missing", "other"] {
        for component in ["same", "missing", "other"] {
            for code in sides {
                for source in sides {
                    for compiled in ["same", "part_deployed", "not_deployed", "not_reported", "other"] {
                        for finding in ["fixed_reviewed", "open", "disputed"] {
                            for kind in ["audit", "internal_review", "formal_verification"] {
                                for (period, dependency) in [("in", "recorded"), ("none", "recorded"), ("over", "recorded"), ("in", "unrecorded")] {
                                    let pick = |v: &str, missing: &str, same: Value, other: Value| match v {
                                        x if x == missing => Value::Null,
                                        "other" => other,
                                        _ => same,
                                    };
                                    let deployed_compiler = match compiled {
                                        "part_deployed" => compiler(json!({"settings_digest": null})),
                                        v => pick(v, "not_deployed", compiler(json!({})), compiler(json!({"version": "0.7.0"}))),
                                    };
                                    let d = dep(json!({
                                        "chain_id": pick(chain, "missing", json!(CHAIN), json!("eip155:10")),
                                        "component": pick(component, "missing", json!("Pool"), json!("Other")),
                                        "code_hash": pick(code, "not_deployed", json!(h("a")), json!(h("c"))),
                                        "source_revision": pick(source, "not_deployed", json!("synthetic-rev"), json!("other-rev")),
                                        "compiler": deployed_compiler,
                                        "depends_on": if dependency == "recorded" { json!(["oracle"]) } else { json!(["oracle", "bridge"]) },
                                    }));
                                    let until = match period {
                                        "none" => Value::Null,
                                        "over" => json!(day(15)),
                                        _ => json!(day(300)),
                                    };
                                    let c = scoped(
                                        json!({"claim_type": kind, "valid_until": until, "findings": [{"id": "F", "status": finding}]}),
                                        json!({
                                            "code_hash": pick(code, "not_reported", json!(h("a")), json!(h("a"))),
                                            "source_revision": pick(source, "not_reported", json!("synthetic-rev"), json!("synthetic-rev")),
                                            "compiler": pick(compiled, "not_reported", compiler(json!({})), compiler(json!({}))),
                                        }),
                                    );
                                    let p = project(&register(&[d, oracle(), c]), "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
                                    let compared = [chain, component, code, source, compiled];
                                    let want = if period == "over" || finding == "disputed" || compared.contains(&"other") {
                                        "withheld"
                                    } else if component == "missing"
                                        || code != "same"
                                        || source == "not_reported"
                                        || compiled == "not_reported"
                                        || period == "none"
                                    {
                                        "unverified"
                                    } else if finding == "open" || kind == "internal_review" {
                                        "review_required"
                                    } else if compared.iter().any(|x| *x != "same") || kind == "formal_verification" || dependency == "unrecorded" {
                                        "incomplete"
                                    } else {
                                        "complete_within_scope"
                                    };
                                    let case = || format!("{chain} {component} {code} {source} {compiled} {finding} {kind} {period} {dependency}");
                                    assert_eq!(p.statement.name(), want, "{}", case());
                                    let gap = compared.iter().any(|x| !["same", "other"].contains(x))
                                        || period == "none"
                                        || kind == "formal_verification"
                                        || dependency == "unrecorded";
                                    assert_eq!(!p.missing.is_empty(), gap, "{}", case());
                                    assert_eq!(!p.contradicted.is_empty(), compared.contains(&"other"), "{}", case());
                                    assert_eq!(p.because.is_none(), want == "complete_within_scope", "{}", case());
                                    *counts.entry(want).or_insert(0) += 1;
                                    rows += 1;
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    println!("{rows} rows: {counts:?}");
    assert_eq!((rows, counts["complete_within_scope"]), (25_920, 1), "exactly one combination is complete");
}

#[test]
fn an_empty_not_compared_does_not_hide_that_nothing_was_compared() {
    let p =
        Case { name: "", records: vec![whole(json!({"code_hash": null, "source_revision": null})), oracle(), claim(json!({}))], ..all().remove(0) }.project();
    assert!(p.not_compared.is_empty(), "the unchanged answer ends before it compares");
    assert_eq!(p.missing, ["code_hash", "source_revision"]);
    assert_eq!((status(&p, "code_hash"), status(&p, "compiler.version")), (Status::MissingInDeployment, Status::Matched));
}
#[test]
fn a_dossier_without_code_stays_unverified_whatever_else_is_recorded() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/domain/finance/vectors/dossier-views.v1.jsonl");
    let mut asked = 0;
    for line in std::fs::read_to_string(path).expect("the vector file is part of the repository").lines() {
        let v = &serde_json::from_str::<Value>(line).unwrap()["view"];
        let ids = v["entities"].as_array().unwrap().iter().map(|e| (e["id"].as_str().unwrap().to_owned(), day(1))).collect();
        let records = dsi_assurance::adapter::deployments(v, &ids).unwrap();
        for x in &records {
            let mut r = register(&records);
            r.add(&at(claim(json!({"deployment_id": x["id"], "assumes": []})), 20)).unwrap();
            let p = project(&r, "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
            assert_eq!(p.statement, Statement::Unverified);
            for f in ["chain_id", "component", "code_hash", "source_revision", "compiler.version"] {
                assert!(p.missing.contains(&f), "{f}");
            }
            asked += 1;
        }
    }
    assert!(asked > 20, "{asked} contracts");
}
#[test]
fn a_beacon_gives_the_code_and_the_contract_gives_the_chain_and_the_name() {
    let proxy = whole(json!({"proxy": "beacon", "beacon_id": "beacon", "code_hash": null, "source_revision": null, "compiler": null, "depends_on": []}));
    let beacon = whole(json!({"id": "beacon", "component": "Beacon", "depends_on": []}));
    let base = [proxy, beacon, claim(json!({"assumes": []}))];
    let r = register(&base);
    let p = project(&r, "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
    assert_eq!(p.statement, Statement::CompleteWithinScope);
    assert_eq!(p.citations.iter().map(|c| c.record_id.as_str()).collect::<Vec<_>>(), ["audit", "beacon", "pool"]);
    let up = with(upgrade("up", "b", 10), json!({"subject_id": "beacon"}));
    let p = project(&register(&[&base[..], &[up]].concat()), "audit", CHAIN, &day(20), &day(20), &[]).unwrap();
    assert_eq!((p.statement, p.because), (Statement::Withheld, Some("implementation_changed")));
    assert!(p.citations.iter().any(|c| c.record_id == "up"), "the upgrade is cited");
}
#[test]
fn two_clocks_give_the_statement_of_their_moment() {
    let late = |x: Value, n: i64| with(x, json!({"known_at": day(n)}));
    let records = full(&[
        late(upgrade("up", "b", 10), 12),
        late(upgrade("back", "a", 14), 17),
        claim(json!({"revision": 2, "known_at": day(19), "report_status": "withdrawn"})),
    ]);
    let r = register(&records);
    let at = |when, known| project(&r, "audit", CHAIN, &day(when), &day(known), &[]).unwrap().statement.name();
    let whole = "complete_within_scope";
    assert_eq!([at(9, 9), at(11, 11), at(9, 12), at(11, 12)], [whole, whole, whole, "withheld"]);
    assert_eq!([at(15, 16), at(15, 17), at(15, 18), at(15, 19)], ["withheld", "review_required", "review_required", "withheld"]);
    // An answer from the past does not change with later records.
    let known = |n: i64| records.iter().filter(|x| x["known_at"].as_str().unwrap() <= day(n).as_str()).cloned().collect::<Vec<_>>();
    for n in 5..25 {
        let then = project(&register(&known(n)), "audit", CHAIN, &day(20), &day(n), &[]).unwrap();
        assert_eq!(project(&r, "audit", CHAIN, &day(20), &day(n), &[]).unwrap(), then, "day {n}");
    }
}
#[test]
fn a_withdrawn_source_counts_wherever_it_was_used_and_from_its_moment() {
    let from = |s: &str, x: Value| with(x, json!({"evidence": ["synthetic:doc", s]}));
    let gone = |n| [Withdrawal { source: "synthetic:gone".into(), known_at: day(n) }];
    let deep = |s: &str| {
        let bridge = dep(json!({"id": "bridge", "depends_on": ["signer"]}));
        [whole(json!({"depends_on": ["oracle", "bridge"]})), oracle(), bridge, from(s, dep(json!({"id": "signer", "depends_on": []}))), claim(json!({}))]
    };
    let ask = |records: &[Value], n| project(&register(records), "audit", CHAIN, &day(20), &day(20), &gone(n)).unwrap();
    let p = ask(&deep("synthetic:gone"), 20);
    assert_eq!((p.statement, p.because), (Statement::Withheld, Some("evidence_withdrawn")));
    assert_eq!(out(&p.withdrawn_evidence), json!([{"record_id": "signer", "source": "synthetic:gone"}]), "two steps away, and another source is left");
    assert_eq!(ask(&deep("synthetic:gone"), 21).statement, Statement::CompleteWithinScope, "not known yet");
    assert_eq!(ask(&deep("synthetic:kept"), 20).statement, Statement::CompleteWithinScope);
    let elsewhere = from("synthetic:gone", dep(json!({"id": "elsewhere"})));
    assert_eq!(ask(&full(&[elsewhere]), 20).statement, Statement::CompleteWithinScope, "the claim does not rest on it");
    // A reason stays a reason when its source is withdrawn: silence would turn the answer positive.
    let hit = from("synthetic:gone", incident(json!({})));
    let p = ask(&full(std::slice::from_ref(&hit)), 20);
    assert_eq!((p.statement, p.reasons.len(), p.withdrawn_evidence.len()), (Statement::Withheld, 1, 1));
    let later = with(hit, json!({"effective_at": day(25)}));
    assert_eq!(ask(&full(&[later]), 20).statement, Statement::CompleteWithinScope, "announced and not happened");
}
#[test]
fn the_answer_and_its_digest_stay_as_they_were() {
    for c in all() {
        let r = register(&c.records);
        let old = dsi_assurance::evaluate(&r, "audit", &day(c.when), &day(c.known)).unwrap();
        let p = c.project();
        assert_eq!(p.answer_digest, digest(&out(&old)).unwrap(), "{}", c.name);
        assert_eq!((p.state, &p.reasons), (old.state, &old.reasons), "{}", c.name);
        assert_eq!(p.not_compared, old.known.map(|k| k.not_compared).unwrap_or_default(), "{}", c.name);
        assert!(p.statement != Statement::CompleteWithinScope || old.may_show_as_verified, "it is never more generous");
    }
    // A record without the new field keeps the digest that it always had.
    assert_eq!(register(&[dep(json!({}))]).history("pool")[0].digest, digest(&dep(json!({}))).unwrap());
}
#[test]
fn malformed_questions_and_chains_are_refused() {
    let r = register(&full(&[]));
    let ask = |chain: &str, when: &str, w: &[Withdrawal]| code(project(&r, "audit", chain, when, &day(20), w));
    for bad in ["", "1", "eip155", "eip155:", ":1", "eip155:1:2", "eip155:1 ", "Ethereum Mainnet", "toolongname:1", &format!("a:{}", "1".repeat(33))] {
        assert_eq!(ask(bad, &day(20), &[]), "bad_chain", "{bad:?}");
        assert_eq!(code(dsi_assurance::records::Record::read(&whole(json!({"chain_id": bad})))), "bad_chain", "{bad:?}");
    }
    assert_eq!(ask("solana:mainnet-beta", &day(20), &[]), "accepted");
    assert_eq!(ask(CHAIN, "today", &[]), "bad_time");
    assert_eq!(ask(CHAIN, &day(20), &[Withdrawal { source: "s".into(), known_at: "today".into() }]), "bad_time");
}
#[test]
fn the_written_form_has_fixed_fields_and_fixed_vectors() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/domain/monitoring/vectors/completeness.v1.jsonl");
    let text = std::fs::read_to_string(path).expect("the vector file is part of the repository");
    let now: String = all().iter().map(|c| canonical(&vector(c)).unwrap() + "\n").collect();
    assert_eq!(text, now, "examples/completeness_vectors.rs writes it");
    for line in text.lines() {
        let v: Value = serde_json::from_str(line).unwrap();
        let keys: Vec<_> = v["want"].as_object().unwrap().keys().map(String::as_str).collect::<BTreeSet<_>>().into_iter().collect();
        assert_eq!(
            keys,
            [
                "answer_digest",
                "because",
                "chain_id",
                "citations",
                "claim_id",
                "compared",
                "contradicted",
                "effective_at",
                "known_at",
                "limitation",
                "missing",
                "not_compared",
                "pause_state",
                "pending_changes",
                "reasons",
                "report",
                "schema",
                "state",
                "statement",
                "unrecorded_dependencies",
                "withdrawn_evidence"
            ]
        );
        assert!(v["want"]["compared"].as_array().unwrap().len() == 8 || v["name"] == "unknown_claim");
    }
}
