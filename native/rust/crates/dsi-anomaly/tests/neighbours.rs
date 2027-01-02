//! Conversions, checked against the real modules beside this one: the ledger, the chain replay and the evidence contract.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{SUBJECT, add, at, checked, dev, find, keep, live, mark, run, tick};
use dsi_anomaly::adapters::{Found, Word, alert_histories, alert_readings, chain_record, to_evidence, to_ledger_item, to_validation_observation, words};
use dsi_anomaly::classify::Category;
use dsi_anomaly::observation::{Block, ChainEvent, Draft, Observation, Status, Time};
use dsi_chain::replay::{Incident, Limits, Replay, Start};
use dsi_replay::ledger::{self, Batch, Ledger, Quote, corroborate};
use serde_json::{Value, json};

fn one() -> Observation {
    find(&live(&dev("quiet")), |o| o.subject == "market.one" && o.provider == "feed.b")
}
fn item(o: Observation) -> Value {
    to_ledger_item(&checked(&Draft::Observation(o)), "synthetic", "synthetic").unwrap()
}
fn word(i: i64, category: Category, beside: &[Category]) -> Word {
    Word { subject: SUBJECT.into(), at: at(i), known_by: at(i), category, beside: beside.to_vec() }
}
#[test]
fn alert_readings_hold_gap_clear_and_get_later_revisions() {
    use Category::{ChainIncident, ProviderIncident, Quiet, Unknown};
    let again = |i, known_by, category| Word { known_by, ..word(i, category, &[]) };
    let said = [
        word(1, ProviderIncident, &[]),
        word(2, ChainIncident, &[ProviderIncident]),
        word(3, Unknown, &[]),
        word(4, Unknown, &[ProviderIncident]),
        word(5, Quiet, &[]),
        Word { subject: "other|x|y".into(), ..word(5, Quiet, &[]) },
        again(1, Time::parse("2026-01-10T00:06:00.400Z").unwrap(), Quiet),
        again(1, at(8), ProviderIncident),
    ];
    let rows = alert_readings(&said, SUBJECT, ProviderIncident).unwrap();
    let got: Vec<_> = rows.iter().map(|r| (r.value, r.status, r.revision)).collect();
    let (on, off, gap) = ((Some("1"), Status::Observed), (Some("0"), Status::ObservedZero), (None, Status::Unavailable));
    let want = [(on, 0), (on, 0), (gap, 0), (on, 0), (off, 0), (off, 1), (on, 2)];
    assert_eq!(got, want.map(|((v, s), r)| (v, s, r)));
    assert_eq!(rows[5].known_at.to_string(), "2026-01-10T00:06:01Z", "a part of a second is rounded up, never down");
    for category in [Quiet, Unknown, Category::InsufficientEvidence] {
        assert_eq!(alert_readings(&said, SUBJECT, category).unwrap_err().code, "category_cannot_alert");
    }
}
#[test]
fn one_alert_history_for_each_subject_and_category_that_ever_held() {
    let said =
        [word(1, Category::ProviderIncident, &[]), word(2, Category::Unknown, &[]), Word { subject: "a|b|c".into(), ..word(1, Category::ChainIncident, &[]) }];
    let got = alert_histories(&said).unwrap();
    let got: Vec<_> = got.iter().map(|(rule, rows)| (rule["id"].as_str().unwrap(), rows.len())).collect();
    assert_eq!(got, [("anomaly:a|b|c:chain_incident", 1), (&*format!("anomaly:{SUBJECT}:provider_incident"), 2)]);
    // A corrected jump is held first, and a later revision takes it back.
    let all = alert_histories(&words(&run(&dev("corrected_jump")).events)).unwrap();
    let (_, rows) = all.iter().find(|(rule, _)| rule["id"].as_str().unwrap().ends_with("one|metric.level:legitimate_change")).unwrap();
    let held = rows.iter().filter(|r| r.revision == 0 && r.value == Some("1"));
    for r in held {
        assert_eq!(rows.iter().rfind(|q| q.at == r.at).unwrap().value, Some("0"));
    }
}
#[test]
fn a_reading_for_the_validation_module_or_none_when_it_cannot_be_one() {
    let o = one();
    let of = |o: Observation| to_validation_observation(&checked(&Draft::Observation(Observation { block: None, ..o })));
    let got = of(o.clone()).unwrap();
    assert_eq!(
        (&got["id"], &got["entity"], &got["value"], &got["source"], &got["revision"]),
        (&json!(o.id), &json!(format!("{SUBJECT}|feed.b")), &json!(o.value), &json!("feed.b"), &json!(0))
    );
    assert!(Time::parse(got["known_at"].as_str().unwrap()).unwrap().ms >= o.first_known_at.ms);
    let missing = Observation { status: Status::Unavailable, value: None, missing_reason: Some("reason.x".into()), ..o.clone() };
    let half = common::timed(o.clone(), tick(1) + 500, tick(2), tick(2));
    let ahead = Observation { effective_at: at(5_000), ..o.clone() };
    assert!([missing, half, ahead].into_iter().all(|o| of(o).is_none()));
    assert!(of(common::timed(o, tick(2), tick(2), tick(2))).is_some(), "known at once is possible");
    let head = Draft::Chain(mark(&dev("quiet").records, ChainEvent::Head));
    assert!(to_validation_observation(&checked(&head)).is_none());
    assert_eq!(to_ledger_item(&checked(&head), "synthetic", "synthetic").unwrap_err().code, "not_an_observation");
}
#[test]
fn an_item_for_the_ledger_keeps_the_digest_the_block_and_the_reason() {
    let o = one();
    let (i, block) = (item(o.clone()), o.block.clone().unwrap());
    assert_eq!((&i["source_revision"], &i["reason"], &i["status"], &i["value"]), (&json!(1), &Value::Null, &json!("observed"), &json!(o.value)));
    assert_eq!(i["raw_digest"], checked(&Draft::Observation(o.clone())).digest());
    assert_eq!(i["chain_ref"], json!({ "network": o.network, "position": block.number, "hash": block.hash }));
    assert_eq!(item(Observation { block: None, ..o.clone() })["chain_ref"], Value::Null);
    let empty = |status, why: &str| {
        let i = item(Observation { status, value: None, missing_reason: Some(why.into()), ..o.clone() });
        ledger::Fact::from_item(&i).expect("the ledger takes it");
        (i["status"].clone(), i["reason"].clone())
    };
    assert_eq!(empty(Status::NoActivity, "reason.quiet"), (json!("missing"), json!("no_activity")));
    assert_eq!(empty(Status::Unavailable, "reason.down"), (json!("unavailable"), json!("reason.down")));
}
/// The newest reading that was known at a time.
fn newest<'a>(rows: &'a [Observation], provider: &str, t: i64) -> &'a Observation {
    let known = rows.iter().filter(|r| r.provider == provider && r.first_known_at.ms <= t);
    known.max_by_key(|r| (r.effective_at.ms, r.revision)).unwrap()
}
#[test]
fn the_ledger_accepts_the_same_records_and_reads_the_same_values() {
    let x = dev("late_correction");
    let mut l = Ledger::new(3_600, &["synthetic"]);
    let rows: Vec<Observation> =
        live(&x).iter().filter_map(Draft::reading).filter(|o| o.subject == "market.one" && o.first_known_at.ms <= tick(45)).cloned().collect();
    for (i, o) in rows.iter().enumerate() {
        let (id, known, items) = (format!("a{i}"), o.first_known_at.to_string(), [item(o.clone())]);
        let done = l.deliver(&Batch { attempt_id: &id, known_at: &known, items: &items, checkpoint: None, interrupt_after: None }).unwrap();
        assert!(matches!(done, ledger::Delivery::Applied(_)), "{done:?}");
    }
    for i in [12, 30, 40] {
        for provider in ["feed.b", "feed.c"] {
            let got = l.read(provider, "net.synthetic", "market.one", &at(i).to_string()).unwrap();
            assert_eq!(got.value, newest(&rows, provider, tick(i)).value, "{provider} {i}");
        }
    }
    let pair = |names: [&str; 2]| {
        let up = |p: &str| find(&x.records, |o| o.provider == p).upstream;
        let ups = names.map(up);
        let quotes = [0, 1].map(|i| Quote { source_id: names[i], upstream_group: ups[i].as_deref(), status: ledger::Status::Observed, value: Some("1") });
        corroborate(&quotes, "0").unwrap().status
    };
    assert_eq!([pair(["feed.a", "feed.d"]), pair(["feed.a", "feed.b"])], ["single_source", "corroborated"]);
}
#[test]
fn a_reserve_drain_is_independent_of_stale_or_missing_provider_observations() {
    use common::{START, reading};
    use dsi_anomaly::classify::Direction;
    use dsi_anomaly::synthetic::{Frame, Plan, blank, world};

    let cases = ["quiet", "reserve_drain", "provider_error", "missing_evidence"];
    let trigger = at(25);
    for case in cases {
        let plan = Plan {
            noise: false,
            providers: vec![("feed.a", "up.a"), ("feed.b", "up.b"), ("feed.c", "up.c")],
            reading: reading(move |mut observation, spot| {
                observation.metric = "metric.reserve_balance".into();
                observation.unit = "unit.reserve_token".into();
                let period = spot.i >= 25;
                let drained = period && (case == "reserve_drain" || (case == "provider_error" && spot.provider == "feed.c"));
                observation.value = Some(if drained { "600.00000000" } else { "1000.00000000" }.into());
                if period && case == "missing_evidence" {
                    observation = blank(observation, Status::Missing, "reason.missing-observation");
                }
                vec![observation]
            }),
            ..Plan::default()
        };
        let tape = world(&Frame { subjects: &["pool.fixture"], ..Frame::new("reserve-controls-1", START) }, plan);
        let result = run(&tape);
        let after = || result.verdicts().filter(|row| row.verdict.at.ms >= trigger.ms).map(|row| &row.verdict);
        let changes: Vec<_> = after().filter(|v| v.all().any(|f| f.category == Category::LegitimateChange)).collect();
        let expected = case == "reserve_drain";
        assert_eq!(!changes.is_empty(), expected, "{case}");
        if expected {
            let first = changes[0];
            assert_eq!(first.direction, Some(Direction::Down));
            assert!(first.at.ms <= at(27).ms);
            let finding = first.all().find(|f| f.cause == Some("independent_agreement")).unwrap();
            let records = tape.read().unwrap();
            assert!(finding.evidence.iter().all(|citation| {
                records.iter().any(|record| record.id() == citation.id && record.digest() == citation.digest && record.known() <= first.known_by.ms)
            }));
        }
        if case == "provider_error" {
            assert!(after().any(|v| v.all().any(|f| f.category == Category::ProviderIncident && f.providers == ["feed.c"])));
        }
        if case == "missing_evidence" {
            assert!(after().any(|v| v.finding.category.abstains()));
        }
        let distinct = changes.len();
        let first = changes.first().map(|d| (d.at.ms - trigger.ms) / dsi_anomaly::synthetic::TICK);
        println!(
            "dsi.synthetic-reserve-control/1 {}",
            json!({"case": case, "expected_reserve_movement": expected, "reserve_change_ticks": distinct, "delay_ticks": first})
        );
    }
}

#[test]
fn a_utilization_increase_requires_independent_evidence_for_that_metric() {
    use common::{START, reading};
    use dsi_anomaly::classify::Direction;
    use dsi_anomaly::synthetic::{Frame, Plan, world};

    let trigger = at(25);
    for (case, expected) in [("quiet", false), ("one_upstream", false), ("independent_increase", true)] {
        let plan = Plan {
            noise: false,
            providers: vec![("feed.a", "up.shared"), ("feed.b", "up.shared"), ("feed.c", "up.independent")],
            reading: reading(move |mut balance, spot| {
                balance.metric = "metric.reserve_balance".into();
                balance.unit = "unit.reserve_token".into();
                balance.value = Some("1000.00000000".into());
                let mut utilization = balance.clone();
                utilization.id = format!("{}.utilization", balance.id);
                utilization.metric = "metric.utilization".into();
                utilization.unit = "unit.ratio".into();
                let high = spot.i >= 25 && (case == "independent_increase" || (case == "one_upstream" && spot.provider != "feed.c"));
                utilization.value = Some(if high { "0.85000000" } else { "0.40000000" }.into());
                vec![balance, utilization]
            }),
            ..Plan::default()
        };
        let tape = world(&Frame { subjects: &["pool.fixture"], ..Frame::new("utilization-controls-1", START) }, plan);
        let replay = run(&tape);
        let mut changes = replay.verdicts().map(|row| &row.verdict).filter(|v| v.all().any(|f| f.category == Category::LegitimateChange));
        let first = changes.next();
        assert_eq!(first.is_some(), expected, "{case}");
        let delay = first.map(|verdict| verdict.known_by.ms - trigger.ms);
        if let Some(first) = first {
            assert_eq!(first.direction, Some(Direction::Up));
            assert!((trigger.ms..=at(27).ms).contains(&first.known_by.ms));
            assert!(std::iter::once(first).chain(changes).all(|v| v.subject == "net.synthetic|pool.fixture|metric.utilization"));
            let records = tape.read().unwrap();
            let evidence = &first.all().find(|f| f.cause == Some("independent_agreement")).unwrap().evidence;
            let upstreams: std::collections::BTreeSet<_> = evidence
                .iter()
                .map(|citation| {
                    let record = records.iter().find(|r| r.id() == citation.id && r.digest() == citation.digest).unwrap();
                    let observation = record.reading().unwrap();
                    assert_eq!((&*observation.metric, &*observation.unit), ("metric.utilization", "unit.ratio"));
                    assert!(record.known() <= first.known_by.ms);
                    observation.upstream.as_deref().unwrap()
                })
                .collect();
            assert_eq!(upstreams, ["up.independent", "up.shared"].into());
        }
        assert!(!replay.verdicts().any(|row| row.verdict.all().any(|f| f.category == Category::ChainIncident)), "{case}");
        println!("dsi.synthetic-utilization-control/1 {}", json!({"case": case, "expected_increase": expected, "delay_ms": delay}));
    }
}

#[test]
fn a_reorganization_found_by_the_canonical_replay_explains_the_orphaned_readings() {
    let x = dev("unconfirmed_reorganization");
    let report = mark(&x.records, ChainEvent::Reorg);
    let (n0, network) = (report.ancestor.unwrap(), "eip155:1");
    let mut replay =
        Replay::new(network, Start { position: n0, hash: "0x00000000".into(), total_work: None }, Limits { max_rewind: 64, max_records: 1_000 }).unwrap();
    let mut branch = |hashes: &[String], seq: i64| {
        let mut parent = "0x00000000";
        for (position, hash) in (n0 + 1..).zip(hashes) {
            replay.apply_json(&json!({ "network": network, "op": "header", "position": position, "hash": hash, "parent": parent })).unwrap();
            replay.apply_json(&json!({ "network": network, "op": "logs", "block_hash": hash, "total": 0, "items": [] })).unwrap();
            parent = hash;
        }
        replay.apply_json(&json!({ "network": network, "op": "head", "hash": parent, "seq": seq })).unwrap();
    };
    branch(&report.orphaned, 1);
    let last = report.orphaned.len() - 1;
    let fresh: Vec<String> = (0..=last).map(|i| if i == last { report.block.hash.clone() } else { format!("0x0000000{i}aa") }).collect();
    branch(&fresh, 2);
    let incidents = replay.snapshot().incidents;
    let found: Vec<Found> = incidents
        .into_iter()
        .filter_map(|i| match i {
            Incident::Reorg { ancestor, orphaned, replaced_by } => {
                let block = Block { hash: replaced_by.last()?.clone(), ..report.block.clone() };
                Some(Found { ancestor, orphaned, block, replaced_by, known_at: report.first_known_at })
            }
            _ => None,
        })
        .collect();
    assert_eq!((found.len(), &found[0].orphaned), (1, &report.orphaned));
    let on = |network| chain_record(&found[0], network, "replay.local", None).unwrap();
    assert_ne!(on("net.synthetic").id(), on("net.other").id(), "records of two networks never collide");
    let rest = keep(&x, |r| r.id() != report.id);
    let r = run(&add(&rest, [(*on("net.synthetic")).clone()]));
    r.has(&["chain_incident/reorganization"]);
    r.never("insufficient_evidence/unconfirmed_reorganization");
    let bad = Found { orphaned: vec![], ..found[0].clone() };
    assert_eq!(chain_record(&bad, "net.synthetic", "replay.local", None).unwrap_err().code, "bad_anomaly_record");
}
#[test]
fn verdicts_become_candidate_evidence_that_passes_the_shared_contract() {
    let r = run(&dev("market_jump"));
    let v = r.verdicts().find(|v| v.verdict.finding.category == Category::LegitimateChange).unwrap();
    let e = to_evidence(v).unwrap();
    assert_eq!((&e["admission"], &e["trust"], &e["content_digest"]), (&json!("candidate"), &json!("deterministic"), &json!(v.digest)));
    assert!(!e["parents"].as_array().unwrap().is_empty());
    assert_eq!(e["id"], format!("anomaly.{}", v.digest));
}
