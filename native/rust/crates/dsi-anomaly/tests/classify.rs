//! What the classifier says about each family, and what it must never say.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{NONE, SUBJECT, add, custom, dev, edit, keep, kind, map, on_chain, on_readings, providers, reading, run, scaled, seeded, tick};
use dsi_anomaly::classify::Category;
use dsi_anomaly::evaluate::{said, score};
use dsi_anomaly::observation::{Basis, Chain, ChainEvent, Draft, Observation};
use dsi_anomaly::synthetic::{FAMILIES, Frame, Plan, Spot, TICK, world};
use std::collections::BTreeMap;

/// Families and seeds in four parts, so that they run side by side.
fn expected(part: usize) {
    for family in FAMILIES.iter().skip(part).step_by(4) {
        for seed in ["test-1", "test-2"] {
            let x = seeded(family, seed);
            let r = run(&x);
            let s = score(&x, &said(&r.events), TICK);
            for l in &s.labels {
                assert!(l.detected && l.cause_right != Some(false), "{family} {seed}: {l:?}");
            }
            assert_eq!(s.quiet[1], 0, "{family} {seed}: false alarm in a quiet stretch");
            if x.labels.is_empty() {
                assert!(r.verdicts().all(|v| v.verdict.finding.category == Category::Quiet), "{family} {seed}");
            }
            if seed == "test-1" {
                evidence(family, &x.records, &r);
            }
        }
    }
}
/// Every verdict cites exact records that were known at the time, and an abstention names the rivals.
fn evidence(family: &str, records: &[Draft], r: &common::Ran) {
    let by: BTreeMap<&str, &Draft> = records.iter().map(|r| (r.id(), r)).collect();
    for v in r.verdicts().map(|v| &v.verdict) {
        for f in v.all() {
            let quiet = f.category == Category::Quiet;
            assert!(quiet || !f.evidence.is_empty(), "{family} {}: no evidence", kind(f));
            for e in &f.evidence {
                assert!(by[e.id.as_str()].known() <= v.at.ms, "{family}: {} was not known at {}", e.id, v.at);
                assert_eq!(by[e.id.as_str()].read().unwrap().digest(), e.digest);
            }
            assert_eq!(f.category.abstains(), !f.alternatives.is_empty(), "{family} {}", kind(f));
            assert_eq!(f.certainty.is_some(), !quiet && !f.category.abstains());
        }
    }
}
#[test]
fn each_family_gets_its_category_cause_and_evidence_part_1() {
    expected(0);
}
#[test]
fn each_family_gets_its_category_cause_and_evidence_part_2() {
    expected(1);
}
#[test]
fn each_family_gets_its_category_cause_and_evidence_part_3() {
    expected(2);
}
#[test]
fn each_family_gets_its_category_cause_and_evidence_part_4() {
    expected(3);
}

#[test]
fn a_mirror_cannot_corroborate_not_even_when_it_starts_to_claim_another_upstream() {
    let x = dev("mirrored_jump");
    let lies = |o: &Observation| o.provider == "feed.d" && o.effective_at.ms >= x.start.ms;
    let lie = on_readings(&x, |o| if lies(&o) { Observation { upstream: Some("up.nine".into()), ..o } } else { o });
    for r in [run(&x), run(&lie)] {
        r.has(&["insufficient_evidence/dependent_observations"]);
        r.never("legitimate");
    }
}
const CONFIRMED: &str = "chain_incident/reorganization";
const OPEN: &str = "insufficient_evidence/unconfirmed_reorganization";
fn report(first: &Chain, source: &str, upstream: &str) -> Draft {
    let id = format!("{}.{source}", first.id);
    Draft::Chain(Chain { id, source: source.into(), upstream: Some(upstream.into()), basis: Basis::Reported, ..first.clone() })
}
#[test]
fn a_node_that_moves_behind_another_ones_upstream_confirms_nothing_and_undoes_nothing() {
    let x = dev("reorganization");
    let first = common::mark(&x.records, ChainEvent::Reorg);
    let rest = keep(&x, |r| r.chain().is_none_or(|c| c.event != ChainEvent::Reorg));
    let says = |reports: Vec<Draft>| run(&add(&rest, reports));
    let (one, other) = (report(&first, "node.x", "up.nodes-x"), report(&first, "node.y", "up.nodes-y"));
    says(vec![one.clone(), other.clone()]).has(&[CONFIRMED]);
    let alone = says(vec![one.clone()]);
    alone.never(CONFIRMED);
    alone.has(&[OPEN]);
    for shared in ["up.nodes-x", "up.shared"] {
        let r = says(vec![report(&first, "node.x", shared), report(&first, "node.y", shared)]);
        r.never(CONFIRMED);
        r.has(&[OPEN]);
    }
    // Both nodes share an upstream right after they confirmed it on their own.
    let after = |c: &Chain| c.first_known_at.ms > first.first_known_at.ms;
    let merged = on_chain(&rest, |c| if after(&c) { Chain { upstream: Some("up.shared".into()), ..c } } else { c });
    assert_eq!(run(&add(&merged, [one.clone(), other.clone()])).kinds(), says(vec![one, other]).kinds());
}
#[test]
fn a_source_without_a_known_upstream_adds_no_independence() {
    let x = keep(&dev("market_jump"), |r| r.reading().is_none_or(|o| ["feed.a", "feed.b"].contains(&o.provider.as_str())));
    let r = run(&on_readings(&x, |o| if o.provider == "feed.b" { Observation { upstream: None, ..o } } else { o }));
    r.has(&["insufficient_evidence/dependent_observations"]);
    r.never("legitimate");
}
#[test]
fn a_reported_reorganization_counts_only_from_two_independent_sources() {
    let x = dev("unconfirmed_reorganization");
    let first = common::mark(&x.records, ChainEvent::Reorg);
    run(&add(&x, [report(&first, "node.y", "up.nodes-y")])).has(&[CONFIRMED]);
    run(&add(&x, [report(&first, "node.x", "up.nodes-x")])).never(CONFIRMED);
    // A source without calibrated lineage proves nothing.
    run(&add(&x, [report(&first, "node.new", "up.new")])).never(CONFIRMED);
}
#[test]
fn a_replaced_finalized_block_is_named_as_such() {
    let x = dev("reorganization");
    let reorg = common::mark(&x.records, ChainEvent::Reorg);
    let finals = x.records.iter().filter_map(Draft::chain).filter(|c| c.event == ChainEvent::Finalized);
    let last = finals.rev().find(|c| c.first_known_at.ms < reorg.first_known_at.ms).unwrap().clone();
    let old = x.records.iter().filter_map(Draft::reading).filter_map(|o| o.block.clone()).find(|b| b.hash == reorg.orphaned[0]).unwrap();
    let bad = common::moved(Chain { id: "chain.x.finalized.bad".into(), ..last }, old);
    run(&add(&x, [Draft::Chain(bad)])).has(&["chain_incident/finalized_block_replaced"]);
}

#[test]
fn without_dispersion_the_floor_decides_exactly() {
    let of = |ppm| {
        let level = move |i, si| if si == 0 && i >= 20 { ppm } else { 0 };
        run(&custom(Plan { noise: false, level: Some(Box::new(level)), ..Plan::default() }))
    };
    of(1_500).only(NONE);
    of(1_501).has(&["legitimate_change/independent_agreement"]);
    of(-1_501).has(&["legitimate_change/independent_agreement"]);
}
#[test]
fn chains_are_isolated_an_incident_on_one_network_leaves_the_other_unchanged() {
    let quiet = world(&Frame { network: "net.other", ..Frame::new("test-1", common::START) }, Plan::default());
    let alone = run(&quiet).verdicts().count();
    let other = map(&quiet, |r| match r {
        Draft::Observation(o) => Draft::Observation(common::named(&o, ".other")),
        Draft::Chain(c) => Draft::Chain(Chain { id: format!("{}.other", c.id), ..c }),
    });
    for family in ["reorganization", "chain_halt", "provider_outage", "shared_upstream_error"] {
        let x = dev(family);
        let joint = run(&add(&x, other.records.clone()));
        let there: Vec<_> = joint.verdicts().filter(|v| v.verdict.subject.starts_with("net.other")).collect();
        assert_eq!(there.len(), alone);
        assert!(there.iter().all(|v| v.verdict.finding.category == Category::Quiet), "{family}");
        assert_eq!(joint.kinds(), run(&x).kinds(), "{family}");
    }
}
#[test]
fn the_last_valid_observation_survives_an_incident_and_is_labelled_as_not_current() {
    let x = dev("all_sources_failed");
    let r = run(&x);
    let from = r.kinds().iter().position(|k| k == "unknown/all_sources_failed").unwrap() as i64;
    let (v, before) = (r.of(from + 10), r.of(from - 5));
    let (last, earlier) = (v.last_valid.as_ref().unwrap(), before.last_valid.as_ref().unwrap());
    assert!(!last.current && earlier.current);
    let (l, e) = (&last.last.reading, &earlier.last.reading);
    assert!(l.effective_at.ms >= e.effective_at.ms && l.effective_at.ms < v.verdict.at.ms);
    assert!(x.records.iter().filter_map(Draft::reading).any(|o| o.id == l.id && o.value == l.value));
    let r = run(&dev("outlier_feed"));
    let wrong: Vec<_> = r.mine().filter(|v| common::incident(v, Category::ProviderIncident)).collect();
    assert!(!wrong.is_empty());
    assert!(wrong.iter().all(|v| v.last_valid.as_ref().unwrap().last.reading.provider != "feed.c"), "an outlier must never become the last valid value");
}
#[test]
fn one_odd_reading_is_not_yet_a_fault_and_two_are() {
    let off = |n: i64| run(&custom(Plan { reading: edit(move |x| x.provider == "feed.c" && x.one(20, 20 + n), |o, _| scaled(o, 20_000)), ..Plan::default() }));
    off(1).only(NONE);
    off(2).has(&["provider_incident/diverging"]);
}
#[test]
fn a_wrong_protocol_or_a_missing_one_is_never_used_as_a_value() {
    let swap = |protocol: Option<&'static str>| {
        let f = move |o, _: &Spot<'_>| Observation { protocol: protocol.map(String::from), ..o };
        run(&custom(Plan { reading: edit(|x| x.provider == "feed.c" && x.during(20, 30), f), ..Plan::default() }))
    };
    assert_eq!(swap(Some("protocol.other")).cause(25), Some("identity_conflict"));
    let missing = swap(None);
    assert_eq!(kind(&missing.of(25).verdict.finding), "provider_incident/missing_metadata");
}
#[test]
fn without_calibration_for_a_subject_there_is_no_attribution() {
    let x = dev("market_jump");
    let new = x.records.iter().filter_map(Draft::reading).filter(|o| o.subject == "market.one" && o.effective_at.ms >= x.start.ms);
    let new: Vec<Draft> = new.map(|o| Draft::Observation(Observation { subject: "market.new".into(), ..common::named(o, ".new") })).collect();
    let r = run(&add(&x, new));
    let alien: Vec<_> = r.verdicts().filter(|v| v.verdict.subject.contains("market.new")).collect();
    assert_eq!((alien.len(), run(&x).verdicts().count()), (80, 160));
    assert!(alien.iter().all(|v| kind(&v.verdict.finding) == "insufficient_evidence/no_calibration"));
    assert_eq!(alien[0].verdict.at.ms, tick(1));
}
#[test]
fn an_unknown_schema_is_harmless_only_while_independent_sources_confirm_the_value() {
    let swap = |names: &[&str], more: i64| {
        let new = move |o, _: &Spot<'_>| Observation { schema_revision: "schema.v2".into(), ..scaled(o, more) };
        run(&custom(Plan { providers: providers(names), reading: edit(|x| x.provider == "feed.b" && x.i >= 20, new), ..Plan::default() }))
    };
    let all = ["feed.a", "feed.b", "feed.c", "feed.d"];
    swap(&all, 0).only(NONE);
    swap(&all, 999_000_000).has(&["provider_incident/schema_change"]);
    swap(&["feed.b", "feed.c"], 0).has(&["provider_incident/schema_change"]);
}
#[test]
fn a_verdict_carries_its_subject_and_names_no_other() {
    let x = custom(Plan { reading: reading(|o, _| vec![o]), ..Plan::default() });
    let r = run(&x);
    assert!(r.verdicts().all(|v| v.verdict.subject == SUBJECT || v.verdict.subject == SUBJECT.replace("one", "two")));
}
