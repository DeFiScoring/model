//! Every defect that an independent adversarial review of the reference reproduced, as a test.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{
    Change, NONE, SUBJECT, Started, add, at, calibrated, checked, custom, dev, edit, find, fix, heard, incident, later, live, mark, moved, named, on_chain,
    on_readings, ordered, providers, reading, row, run, scaled, started, started_with, tick, timed,
};
use dsi_anomaly::adapters::{alert_readings, words};
use dsi_anomaly::classify::{Category, Certainty};
use dsi_anomaly::engine::Pushed;
use dsi_anomaly::evaluate::{Said, Truths, score, summarize};
use dsi_anomaly::observation::{Basis, Block, Chain, ChainEvent, Completeness, Draft, Observation, Time};
use dsi_anomaly::state::LIMITS;
use dsi_anomaly::synthetic::{Label, Plan, Scenario, Spot, TICK};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::collections::BTreeMap;

const ABC: [&str; 3] = ["feed.a", "feed.b", "feed.c"];
const ABCD: [&str; 4] = ["feed.a", "feed.b", "feed.c", "feed.d"];
fn plan(names: &[&str], reading: Change) -> Plan<'static> {
    Plan { providers: providers(names), reading, ..Plan::default() }
}
fn with(names: &[&str], reading: Change) -> Scenario {
    custom(plan(names, reading))
}
fn all(f: impl Fn(Observation, &Spot<'_>) -> Observation + 'static) -> Change {
    edit(|_| true, f)
}
/// The level of the first subject moves by so many parts per million from a tick on.
fn step(from: i64, ppm: i64) -> Option<dsi_anomaly::synthetic::OnLevel<'static>> {
    Some(Box::new(move |i, si| if si == 0 && i >= from { ppm } else { 0 }))
}
/// Feeds that never read at the same instant.
fn apart(o: Observation, x: &Spot<'_>) -> Observation {
    let ms = match x.provider {
        "feed.b" => 700,
        "feed.c" => 1_300,
        _ => 0,
    };
    Observation { effective_at: Time::at(x.t + ms), ..o }
}
/// A small correction of the first subject that becomes known `late` ticks after its tick.
fn small_fix(x: &Scenario, provider: &str, i: i64, late: i64) -> Draft {
    let known = at(i + late);
    let o = scaled(fix(&row(x, provider, i), 1), 0);
    Draft::Observation(Observation { value: Some(nudge(&o)), collected_at: known, first_known_at: known.plus(1), ..o })
}
/// One ten-millionth more.
fn nudge(o: &Observation) -> String {
    let n: i128 = o.value.as_ref().unwrap().replace('.', "").parse().unwrap();
    dsi_anomaly::synthetic::text(n + n / 10_000_000, 8)
}

#[test]
fn h1_feeds_that_never_read_at_the_same_instant_are_still_compared() {
    run(&custom(Plan { level: step(30, -500_000), ..plan(&ABC, all(apart)) })).has(&["legitimate_change/independent_agreement"]);
    let ten = |o, x: &Spot<'_>| if x.provider == "feed.c" && x.one(30, 80) { scaled(apart(o, x), 9_000_000) } else { apart(o, x) };
    let r = run(&with(&ABC, all(ten)));
    r.has(&["provider_incident/diverging"]);
    assert_ne!(r.of(50).last_valid.as_ref().unwrap().last.reading.provider, "feed.c");
}
#[test]
fn h1_without_a_known_spread_between_sources_there_is_no_verdict_and_no_valid_value() {
    let turns = reading(|o, x| if (x.provider == "feed.b") == (x.i.rem_euclid(2) == 1) { vec![o] } else { vec![] });
    let r = run(&custom(Plan { calibration: 300, ..plan(&["feed.a", "feed.b"], turns) }));
    r.only("insufficient_evidence/no_comparison_scale");
    assert!(r.of(40).last_valid.is_none());
}
#[test]
fn h2_a_slower_feed_is_not_blamed_for_a_move_after_its_last_reading_and_cannot_outvote_the_fresh_one() {
    let slow = |names: &'static [&'static str]| reading(move |o, x| if names.contains(&x.provider) && x.i.rem_euclid(10) != 0 { vec![] } else { vec![o] });
    let a = run(&custom(Plan { calibration: 700, level: step(31, 30_000), ..plan(&ABCD, slow(&["feed.c"])) }));
    a.never("provider");
    a.has(&["legitimate_change/independent_agreement"]);
    let b = run(&custom(Plan { calibration: 700, level: step(31, 30_000), ..plan(&ABC, slow(&["feed.b", "feed.c"])) }));
    b.never("provider");
    b.has(&["insufficient_evidence/other_sources_not_current", "legitimate_change/independent_agreement"]);
}
#[test]
fn h3_silence_about_finality_is_not_a_finality_stall() {
    run(&custom(Plan { finals: Some(Box::new(|f, x| if x.i >= 20 { vec![] } else { vec![f] })), ..Plan::default() })).only(NONE);
}
#[test]
fn h4_a_shared_failure_needs_an_independent_source_without_it() {
    let of = |f: fn(Observation) -> Observation| {
        let r = run(&with(&["feed.a", "feed.d"], edit(|x| x.one(20, 30), move |o, _| f(o))));
        r.never("shared");
        r.has(&["insufficient_evidence/no_independent_contrast"]);
    };
    of(|o| Observation { unit: "unit.other".into(), ..o });
    of(|o| Observation { completeness: Some(Completeness { received: 50, expected: 100 }), ..o });
}

/// A correction arrives after so many other records that the history of the verdict is no longer stored.
fn restated(name: &str, x: &Scenario, i: i64, late: i64) {
    let r = run(&add(x, [small_fix(x, "feed.a", i, late)]));
    let said: Vec<_> = r.restatements().filter(|e| e.subject == SUBJECT).collect();
    assert!(said.iter().all(|e| e.outcome != "changed"), "{name}");
    if name != "polls" {
        assert!(said.iter().any(|e| e.reason == Some("history_no_longer_stored") && e.after.is_none() && e.before.is_some()), "{name}: {said:?}");
    }
}
#[test]
fn h5_a_restatement_never_rests_on_less_history_than_the_first_verdict() {
    let often = |o: &Observation, s: i64| {
        let t = o.effective_at.ms + s * 1_000;
        timed(named(o, &format!(".s{s}")), t, t + 2_000, t + 3_000)
    };
    restated("dense", &with(&ABCD, reading(move |o, x| if x.provider == "feed.b" { (0..6).map(|k| often(&o, k * 10)).collect() } else { vec![o] })), 20, 38);
    let noisy = |f: fn(&Observation, i64) -> Observation| {
        reading(move |o, x| if x.provider == "feed.b" && x.one(20, 55) { (0..6).map(|k| f(&o, k)).chain([o.clone()]).collect() } else { vec![o] })
    };
    restated("repeats", &with(&ABCD, noisy(|o, k| later(named(o, &format!(".again{k}")), k * 1_000 + 3_000))), 21, 36);
    let ahead = |o: &Observation, k: i64| Observation { effective_at: o.effective_at.plus(3_600_000 + k * 1_000), ..named(o, &format!(".{k}")) };
    let clocks = reading(move |o, x| if x.provider == "feed.b" && x.one(20, 55) { (0..6).map(|k| ahead(&o, k)).collect() } else { vec![o] });
    restated("clocks", &with(&ABCD, clocks), 21, 36);
    let polls = |h: Chain, x: &dsi_anomaly::synthetic::Node<'_>| {
        let still = Chain { block: x.clock.block(x.clock.tick(10)), ..h.clone() };
        let again = |k: i64| Chain { id: format!("{}.{k}", h.id), first_known_at: h.first_known_at.plus(k), ..still.clone() };
        match x.i {
            10..14 => vec![still],
            14..40 => vec![],
            40 => (0..130).map(again).collect(),
            _ => vec![h],
        }
    };
    restated("polls", &custom(Plan { heads: Some(Box::new(polls)), ..Plan::default() }), 14, 27);
}

/// An unproven claim about an invented block.
fn bogus(r: &Chain, i: i64) -> Chain {
    let later = r.first_known_at.plus(120_000);
    Chain {
        id: format!("chain.flood.{i}"),
        source: "node.evil".into(),
        upstream: None,
        basis: Basis::Reported,
        orphaned: vec![format!("0x{i:012}")],
        block: Block { hash: "0xabababababab".into(), ..r.block.clone() },
        first_known_at: later,
        collected_at: later,
        ..r.clone()
    }
}
#[test]
fn h6_unknown_or_noisy_sources_cannot_remove_a_proven_reorganization() {
    let x = dev("reorganization");
    let r = mark(&x.records, ChainEvent::Reorg);
    let want = run(&x).kinds();
    let strangers = run(&add(&x, (0..80).map(|i| Draft::Chain(bogus(&r, i)))));
    assert_eq!((strangers.kinds(), strangers.refused("source_not_calibrated")), (want.clone(), 80));
    let noisy = run(&add(&x, (0..80).map(|i| Draft::Chain(Chain { source: r.source.clone(), upstream: r.upstream.clone(), ..bogus(&r, i) }))));
    assert_eq!(noisy.kinds(), want);
    for r in [strangers, noisy] {
        assert!(!r.restatements().any(|e| e.outcome == "changed" && e.before.as_ref().is_some_and(|b| b.category == Category::ChainIncident)));
    }
    let block = Block { hash: "0xabababababab".into(), ..r.block.clone() };
    let weaker = Chain {
        id: "chain.other".into(),
        source: "node.y".into(),
        upstream: Some("up.nodes-y".into()),
        basis: Basis::Reported,
        block,
        first_known_at: r.collected_at,
        ..r
    };
    assert_eq!(run(&add(&x, [Draft::Chain(weaker)])).kinds(), want, "a weaker report of the same block changes nothing");
}
#[test]
fn h7_two_reports_confirm_a_removed_block_only_when_both_name_it() {
    let x = dev("unconfirmed_reorganization");
    let r = mark(&x.records, ChainEvent::Reorg);
    let other = Chain { id: "chain.y.reorg.1".into(), source: "node.y".into(), upstream: Some("up.nodes-y".into()), ..r };
    let elsewhere = Chain { orphaned: vec!["0x1111111111111111".into()], ..other.clone() };
    run(&add(&x, [Draft::Chain(elsewhere)])).never("chain_incident");
    run(&add(&x, [Draft::Chain(other)])).has(&["chain_incident/reorganization"]);
}
#[test]
fn m9_a_linked_claim_counts_only_from_a_calibrated_source_or_our_own_replay() {
    let x = dev("unconfirmed_reorganization");
    let from = |source: &str| {
        run(&on_chain(&x, |c| if c.event == ChainEvent::Reorg { Chain { source: source.into(), upstream: None, basis: Basis::Linked, ..c } } else { c }))
    };
    from("node.evil").never("chain_incident");
    from("replay.local").has(&["chain_incident/reorganization"]);
}

#[test]
fn h8_names_that_every_object_has_are_refused() {
    let x = custom(Plan::default());
    let mut s = started(&x);
    let o = Draft::Observation(find(&live(&x), |_| true)).to_value();
    let h = Draft::Chain(mark(&live(&x), ChainEvent::Head)).to_value();
    for (r, field) in [(&o, "provider"), (&h, "source"), (&h, "network")] {
        let mut r = r.clone();
        r[field] = json!("constructor");
        assert_eq!(s.engine.push_value(&r).unwrap(), Pushed::Refused(format!("malformed:{field}")));
    }
}
#[test]
fn h9_unknown_networks_take_no_memory() {
    let x = custom(Plan::default());
    let (h, o) = (mark(&live(&x), ChainEvent::Head), find(&live(&x), |_| true));
    let size = |n: i64| {
        let mut s = started_with(&x, &json!({ "max_subjects": 40 }));
        for i in 0..n {
            let r = if i % 2 == 1 {
                Draft::Chain(Chain { id: format!("h.{i}"), network: format!("net.n{i}"), ..h.clone() })
            } else {
                Draft::Observation(Observation { network: format!("net.m{i}"), id: format!("o.{i}"), ..o.clone() })
            };
            s.engine.push(checked(&r)).unwrap();
        }
        s.engine.advance(at(5)).unwrap();
        (s.engine.snapshot().unwrap().len(), s.engine.stats().refused.clone())
    };
    let ((small, _), (large, refused)) = (size(200), size(6_000));
    assert!(large * 100 < small * 102, "{small} {large}");
    assert_eq!((refused["source_not_calibrated"], refused["too_many_networks"]), (3_000, 3_000 - (LIMITS.networks as u64 - 1)));
}
#[test]
fn h10_a_correction_without_effect_does_not_clear_an_alert_that_rests_on_a_further_finding() {
    let base = dev("reorganization");
    let i0 = (mark(&base.records, ChainEvent::Reorg).effective_at.ms - base.start.ms + TICK / 2).div_euclid(TICK);
    let other = |o: &Observation| o.provider == "feed.c" && o.subject == "market.one" && o.effective_at.ms >= tick(i0 - 3);
    let x = on_readings(&base, |o| if other(&o) { Observation { unit: "unit.other".into(), ..o } } else { o });
    let r = run(&add(&x, [small_fix(&x, "feed.a", i0 + 2, 4)]));
    let v = &r.of(i0 + 3).verdict;
    assert_eq!(v.finding.category, Category::ChainIncident);
    assert!(v.findings.iter().any(|f| f.cause == Some("unit_change")));
    let rows = alert_readings(&words(&r.events), SUBJECT, Category::ProviderIncident).unwrap();
    let rows: Vec<_> = rows.iter().filter(|q| q.at.ms == tick(i0 + 3)).collect();
    assert!(rows.len() > 1 && rows.iter().all(|q| q.value == Some("1")));
}

/// A feed changes its model at tick 20. `told` is the move that both models show for one reading, `real` the move that follows.
fn models(told: i64, real: i64) -> common::Ran {
    run(&with(
        &["feed.a"],
        reading(move |o, x| {
            let new = |o, ppm| Observation { model_revision: Some("model.v2".into()), ..scaled(o, ppm) };
            let old = Observation { model_revision: Some("model.v1".into()), ..o.clone() };
            match x.i {
                20.. => vec![new(o, real)],
                19 => vec![old, new(later(fix(&o, 1), TICK), told)],
                _ => vec![old],
            }
        }),
    ))
}
#[test]
fn h11_a_model_revision_needs_a_named_model_an_overlap_that_explains_the_move_and_no_rival() {
    let lost = run(&with(
        &ABCD,
        all(|o, x| if x.provider == "feed.b" && x.one(20, 80) { scaled(o, 50_000) } else { Observation { model_revision: Some("model.v1".into()), ..o } }),
    ));
    lost.never("model");
    lost.has(&["provider_incident/missing_metadata"]);
    let small = models(9_000, -200_000);
    small.never("model_revision");
    small.has(&["unknown/model_change_not_separated"]);
    models(-200_000, -200_000).has(&["model_revision/model_revision"]);
    let rival = all(|o, x| {
        let model = if x.provider == "feed.a" && x.i >= 20 { "model.v2" } else { "model.v1" };
        let upstream = o.upstream.clone().filter(|_| x.provider == "feed.a");
        Observation { model_revision: Some(model.into()), upstream, ..if x.i >= 20 { scaled(o, 50_000) } else { o } }
    });
    let rival = run(&with(&["feed.a", "feed.b"], rival));
    rival.never("model_revision");
    rival.has(&["unknown/model_and_level_changed"]);
}

#[test]
fn m1_one_impossible_chain_height_blames_no_feed() {
    let x = custom(Plan::default());
    let h = mark(&x.records, ChainEvent::Head);
    let block = Block { number: 90_000_000, hash: "0xdeadbeefdeadbeef".into(), time: h.block.time };
    let bad = Chain { id: "chain.bad".into(), effective_at: at(20).plus(4_000), block, ..heard(h, tick(20) + 4_000) };
    run(&add(&x, [Draft::Chain(bad.clone())])).only(NONE);
    run(&add(&x, [Draft::Chain(Chain { source: "node.evil".into(), upstream: None, ..bad })])).only(NONE);
}
#[test]
fn m2_nodes_that_alternate_between_two_old_blocks_do_not_make_a_halted_chain_advance() {
    let x = dev("chain_halt");
    let heads: Vec<&Block> = x.records.iter().filter_map(Draft::chain).filter(|c| c.event == ChainEvent::Head).map(|c| &c.block).collect();
    let held = (*heads.iter().find(|b| heads.iter().filter(|c| c.hash == b.hash).count() > 4).unwrap()).clone();
    let n: RefCell<BTreeMap<String, u64>> = RefCell::default();
    let swapped = on_chain(&x, |c| {
        if c.event != ChainEvent::Head || c.block.hash != held.hash {
            return c;
        }
        let mut n = n.borrow_mut();
        let n = n.entry(c.source.clone()).or_default();
        *n += 1;
        if *n % 2 == 1 { c } else { Chain { block: Block { number: held.number - 1, hash: "0x9999999999999999".into(), time: held.time }, ..c } }
    });
    assert_eq!(run(&swapped).kinds(), run(&x).kinds());
}
#[test]
fn m3_a_halt_is_not_claimed_against_feeds_that_show_newer_blocks() {
    let stuck = |h: Chain, x: &dsi_anomaly::synthetic::Node<'_>| {
        vec![if x.i >= 20 { Chain { effective_at: h.effective_at, ..moved(h, x.clock.block(x.clock.tick(20))) } } else { h }]
    };
    let r = run(&custom(Plan { heads: Some(Box::new(stuck)), ..Plan::default() }));
    r.never("chain_incident");
    r.has(&["unknown/chain_state_conflict"]);
}
#[test]
fn m4_one_gap_in_the_calibration_metadata_does_not_switch_off_the_identity_check() {
    let r = run(&with(
        &ABCD,
        all(|o, x| match (x.provider, x.i) {
            ("feed.a", -50) if x.si == 0 => Observation { protocol: None, ..o },
            ("feed.c", 20..30) => Observation { protocol: Some("protocol.other".into()), ..o },
            _ => o,
        }),
    ));
    r.has(&["provider_incident/identity_conflict"]);
    let split = edit(|x| x.provider == "feed.c", |o, _| Observation { protocol: Some("protocol.other".into()), ..o });
    run(&with(&ABCD, split)).only("insufficient_evidence/protocol_not_established");
}
#[test]
fn m5_a_provider_that_says_it_moved_to_a_shared_upstream_no_longer_corroborates() {
    let moves = edit(|x| x.provider == "feed.b" && x.i >= 0, |o, _| Observation { upstream: Some("up.one".into()), ..o });
    let r = run(&custom(Plan { level: step(20, 30_000), ..plan(&["feed.a", "feed.b"], moves) }));
    r.never("legitimate");
    r.has(&["insufficient_evidence/dependent_observations"]);
}
#[test]
fn m6_an_old_revision_that_arrives_late_corrects_nothing() {
    let f = reading(|o, x| if x.provider == "feed.c" && x.one(20, 21) { vec![later(scaled(o.clone(), 20_000), 3 * TICK), fix(&o, 1)] } else { vec![o] });
    run(&with(&ABCD, f)).only(NONE);
}
#[test]
fn m7_a_constant_offset_is_normal_and_a_mirror_does_not_shrink_the_usual_spread() {
    run(&with(&ABCD, edit(|x| x.provider == "feed.b", |o, _| scaled(o, 3_000)))).only(NONE);
    let spread = |names: &[&str]| {
        let wide = edit(|x| x.provider == "feed.b", |o, x| scaled(o, ((x.i * 7_919).rem_euclid(101) - 50) * 60));
        calibrated(&with(names, wide), &json!({})).subjects[SUBJECT].divergence_ppm
    };
    assert_eq!(spread(&["feed.a", "feed.b", "feed.d"]), spread(&["feed.a", "feed.b"]));
}
#[test]
fn m8_feeds_without_enough_calibration_cannot_outvote_a_calibrated_one() {
    let f = reading(|o, x| match x.provider != "feed.a" {
        true if x.i < -14 => vec![],
        true if x.one(5, 80) => vec![scaled(o, 50_000)],
        _ => vec![o],
    });
    let r = run(&with(&ABC, f));
    assert!(!r.mine().any(|v| incident(v, Category::ProviderIncident) && v.verdict.finding.providers.iter().any(|p| p == "feed.a")));
}
#[test]
fn m10_arrival_order_does_not_choose_between_two_records_with_one_id() {
    let x = dev("quiet");
    let rows = live(&x);
    let i = rows.iter().position(|r| r.reading().is_some()).unwrap();
    let clash = Draft::Observation(scaled(rows[i].reading().unwrap().clone(), 500_000));
    let go = |two: [&Draft; 2]| {
        let order: Vec<Draft> = rows[..i].iter().chain(two).chain(&rows[i + 1..]).cloned().collect();
        ordered(&x, &order, x.end)
    };
    let (a, b) = (go([&rows[i], &clash]), go([&clash, &rows[i]]));
    assert_eq!((&a.digest, a.refused("id_reused")), (&b.digest, 1));
}
#[test]
fn m11_one_record_from_the_far_future_does_not_close_the_present() {
    let x = custom(Plan::default());
    let rows = live(&x);
    let bomb = |id: &str, provider: &str, upstream: &str, known: Time| {
        let o = find(&rows, |_| true);
        let o = Observation { id: id.into(), provider: provider.into(), upstream: Some(upstream.into()), first_known_at: known, ..o };
        checked(&Draft::Observation(o))
    };
    let far = at(5 * 1_440);
    let mut s = started(&x);
    s.engine.push(bomb("bomb", "feed.a", "up.one", far)).unwrap();
    for r in &rows {
        assert_eq!(s.engine.push(checked(r)).unwrap(), Pushed::Accepted);
    }
    let Started { mut engine, .. } = started(&x);
    for (id, provider, upstream, known, decided, why) in [
        ("bomb", "feed.a", "up.one", far, 0, "one source"),
        ("bomb.d", "feed.d", "up.one", far, 0, "a mirror confirms nothing"),
        ("bomb.x", "feed.b", "up.one", at(30), 0, "nor does another feed that names the same upstream"),
        ("bomb.b", "feed.b", "up.two", at(30), 28, "a real gap needs two sources"),
    ] {
        engine.push(bomb(id, provider, upstream, known)).unwrap();
        assert_eq!(engine.decided().ms, tick(decided), "{why}");
    }
}
#[test]
fn m12_a_reorganization_recomputes_only_the_subjects_that_used_a_removed_block() {
    let re = mark(&dev("reorganization").records, ChainEvent::Reorg);
    let many = (0..30).map(|i| {
        let c = heard(bogus(&re, i), tick(40 + i));
        Draft::Chain(Chain { source: "node.x".into(), upstream: Some("up.nodes-x".into()), effective_at: at(1), ..c })
    });
    assert_eq!(run(&add(&dev("quiet"), many)).restatements().count(), 0);
}

#[test]
fn l1_a_real_unit_change_is_still_reported_beside_a_chain_halt() {
    let x = on_readings(&dev("chain_halt"), |o| {
        if o.provider == "feed.c" && o.effective_at.ms >= tick(15) { Observation { unit: "unit.other".into(), ..o } } else { o }
    });
    let r = run(&x);
    assert!(r.verdicts().any(|v| v.verdict.finding.cause == Some("chain_halt") && v.verdict.findings.iter().any(|f| f.cause == Some("unit_change"))));
}
#[test]
fn l3_the_earlier_level_survives_a_fault() {
    let r = run(&with(&["feed.a"], edit(|x| x.one(20, 32), |o, _| Observation { unit: "unit.other".into(), ..o })));
    r.never("insufficient_evidence/insufficient_history");
    r.has(&["provider_incident/unit_change"]);
}
/// The library takes checked records only, so a malformed one cannot reach the calibration.
#[test]
fn l4_malformed_records_never_become_records() {
    let x = custom(Plan::default());
    let clean = calibrated(&x, &json!({}));
    let o = find(&x.records, |o| o.provider == "feed.b");
    let bad = Observation { id: "BAD ID".into(), upstream: Some("up.nine".into()), ..o };
    assert_eq!(Draft::Observation(bad.clone()).read().unwrap_err(), "id");
    assert_eq!(calibrated(&add(&x, [Draft::Observation(bad)]), &json!({})).digest, clean.digest);
}

fn verdict(i: i64, category: Category) -> Said {
    Said { subject: "S".into(), at: tick(i), category, cause: None, certainty: Some(Certainty::High), findings: vec![], restated: None }
}
fn label(subject: &str, from: i64, to: i64, category: Category) -> Label {
    Label { subject: subject.into(), from: at(from), to: at(to), category, causes: None, accept: None, corrected_at: None, corrected: None }
}
fn overall(labels: &[Label], said: &[Said]) -> Value {
    summarize(&[score(Truths { family: "f", seed: "1", start: None, labels }, said, TICK)])["overall"].take()
}
#[test]
fn the_score_counts_what_a_reader_would_call_wrong() {
    use Category::{ChainIncident, LegitimateChange, ProviderIncident, Quiet};
    let ticks = |f: &dyn Fn(i64) -> Category| (1..=80).map(|i| verdict(i, f(i))).collect::<Vec<_>>();
    let on = |c| move |i| if i > 30 && i <= 40 { c } else { Quiet };
    let inc = label("S", 30, 40, ProviderIncident);
    let loud = overall(std::slice::from_ref(&inc), &ticks(&|_| ProviderIncident));
    assert_eq!(loud["precision"]["k"], 0, "an alarm that was already on detects nothing");
    assert!(loud["tick_precision"]["rate"].as_f64().unwrap() < 0.2);
    let one = overall(&[inc, label("S2", 30, 40, ProviderIncident)], &ticks(&on(ProviderIncident)));
    assert_eq!((&one["recall"]["k"], &one["recall"]["n"]), (&json!(1), &json!(2)));
    let late = overall(&[label("S", 30, 55, ChainIncident)], &ticks(&|i| if i == 56 { ChainIncident } else { Quiet }));
    assert_eq!(late["recall"]["k"], 0, "after the end is too late");
    let fixed = Label { corrected_at: Some(45), corrected: Some(Quiet), ..label("S", 30, 40, LegitimateChange) };
    let mut said = ticks(&on(LegitimateChange));
    said[39].restated = Some(Quiet);
    let fixed = overall(&[fixed], &said);
    assert_eq!((&fixed["correction_accuracy"]["k"], &fixed["correction_accuracy"]["n"]), (&json!(1), &json!(10)));
    let beside: Vec<Said> = (1..=80).map(|i| Said { findings: vec![ChainIncident], ..verdict(i, Quiet) }).collect();
    assert_eq!(overall(&[], &beside)["false_positive_rate"]["k"], 80);
}
#[test]
fn a_verdict_whose_history_is_gone_is_reported_once() {
    let ahead = |o: &Observation, k: i64| Observation { effective_at: o.effective_at.plus(3_600_000 + k * 1_000), ..named(o, &format!(".{k}")) };
    let clocks = reading(move |o, x| if x.provider == "feed.b" && x.one(20, 55) { (0..6).map(|k| ahead(&o, k)).collect() } else { vec![o] });
    let x = with(&ABCD, clocks);
    // The second correction comes a tick after the first one and concerns the same verdicts.
    let r = run(&add(&x, [small_fix(&x, "feed.a", 21, 36), small_fix(&x, "feed.c", 21, 37)]));
    let lost: Vec<_> = r.restatements().filter(|e| e.subject == SUBJECT && e.reason == Some("history_no_longer_stored")).map(|e| e.at.unwrap().ms).collect();
    let distinct: std::collections::BTreeSet<_> = lost.iter().collect();
    assert!(!lost.is_empty() && distinct.len() == lost.len(), "{lost:?}");
}
