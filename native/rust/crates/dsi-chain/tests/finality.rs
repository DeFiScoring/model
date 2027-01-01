//! Translated from `test/domain/chains/finality.test.mjs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::*;
use dsi_chain::finality::{Answer, Asked, Batch, Certificate, Evidence, Parent, Reference, Verdict, Verdict::*, Vote, finality_of};
use dsi_chain::infrastructure::{COST_PARTS, Cost, Quote, SOURCE_CLASSES, monthly_cost};
use dsi_chain::profiles::{DSI_ADMISSION, NETWORKS, network};
use std::collections::{BTreeMap, HashSet};

const OP: &str = "eip155:10";
const POL: &str = "eip155:137";
const AVA: &str = "eip155:43114";
const BSC: &str = "eip155:56";

fn chain(tag: &str) -> BTreeMap<i64, String> {
    (0..=200).map(|p| (p, format!("{tag}{p}"))).collect()
}
fn r(position: i64) -> Reference {
    named(position, &format!("h{position}"))
}
fn named(position: i64, hash: &str) -> Reference {
    Reference { position, hash: hash.into() }
}
fn none() -> Evidence<'static> {
    Evidence::default()
}
fn asked(net: &str, position: i64, hash: &str, epoch: Option<i64>, time: Option<&str>, ev: &Evidence<'_>) -> dsi_chain::Result<Answer> {
    finality_of(net, &Asked { position, hash, epoch, time }, ev, &chain("h"))
}
fn at(net: &str, position: i64, epoch: Option<i64>, ev: &Evidence<'_>) -> (Verdict, &'static str) {
    let a = asked(net, position, &format!("h{position}"), epoch, None, ev).unwrap();
    (a.verdict, a.reason)
}
fn says(net: &str, position: i64, ev: &Evidence<'_>) -> (Verdict, &'static str) {
    at(net, position, None, ev)
}

#[test]
fn nine_networks_are_research_only_with_pinned_sources() {
    assert_eq!((NETWORKS.len(), DSI_ADMISSION), (9, "research_only"));
    for n in &NETWORKS {
        assert_eq!(n.product_admission.decision, if n.id == ETH { "candidate-only" } else { "blocked" });
        assert!(n.sources.iter().all(|s| s.commit.len() == 40 && s.commit.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))));
        assert!(!n.traps.is_empty() && !n.sources.is_empty());
        assert_eq!(network(n.id).unwrap(), n);
    }
    assert_eq!(NETWORKS.iter().map(|n| n.id).collect::<HashSet<_>>().len(), 9);
    for id in ["eip155:250", "constructor", "", "eip155:01", "EIP155:1", "eip155:1 "] {
        assert_eq!(code(network(id)), "unsupported_network", "{id:?}");
    }
    let a = asked("eip155:250", 1, "h1", None, None, &none()).unwrap();
    assert_eq!((a.verdict, a.reason, a.regime), (Unknown, "unsupported_network", None));
}

#[test]
fn evidence_never_upgrades_an_orphan_or_a_position_that_is_not_held() {
    let ev = Evidence { finalized: Some(r(100)), ..none() };
    let verdict = |p, h| asked(ETH, p, h, None, None, &ev).unwrap().verdict;
    assert_eq!((verdict(5, "x"), verdict(500, "h500")), (Orphaned, Unknown));
    for (p, h) in [(1, ""), (-1, "h")] {
        assert_eq!(code(asked(ETH, p, h, None, None, &ev)), "invalid_block_reference");
    }
}

#[test]
fn ethereum() {
    let both = Evidence { finalized: Some(r(100)), safe: Some(r(101)), ..none() };
    assert_eq!([100, 101, 102].map(|p| says(ETH, p, &both).0), [Finalized, Safe, Observed]);
    assert_eq!(says(ETH, 1, &none()), (Observed, "finalized_head_unavailable"));
    assert_eq!(says(ETH, 0, &Evidence { finalized: Some(r(0)), ..none() }).0, Finalized, "zero is a position");
    for bad in [named(100, "fork"), named(-1, "h-1"), r(201)] {
        assert_eq!(says(ETH, 1, &Evidence { finalized: Some(bad), ..none() }), (Unknown, "finalized_reference_not_on_held_chain"));
    }
    assert_eq!(says(ETH, 1, &Evidence { safe: Some(named(5, "fork")), ..none() }).0, Observed);
}

#[test]
fn layer_two_waits_for_its_batch_and_its_parent_block() {
    let l1 = chain("L");
    let batch = |first, last, p: i64| Batch { first, last, last_hash: Some(format!("h{last}")), parent: named(p, &format!("L{p}")) };
    let batches = || vec![batch(0, 50, 10), batch(51, 80, 20)];
    let view = |f: i64, s: i64| Some(Parent { chain: &l1, finalized: Some(named(f, &format!("L{f}"))), safe: Some(named(s, &format!("L{s}"))) });
    let ev = |f, s| Evidence { batches: batches(), parent: view(f, s), ..none() };
    for n in [OP, ARB, BASE] {
        assert_eq!(says(n, 50, &ev(10, 15)), (Finalized, "batch_in_finalized_l1_block"));
        assert_eq!(says(n, 51, &ev(10, 20)), (Safe, "batch_in_safe_l1_block"));
        assert_eq!(says(n, 51, &ev(10, 19)), (Observed, "batch_posted_l1_not_safe"));
        assert_eq!(says(n, 81, &ev(99, 99)), (Observed, "not_in_a_posted_batch"));
        assert_eq!(says(n, 50, &Evidence { batches: batches(), ..none() }), (Unknown, "l1_view_unavailable"));
        let one = |b: Batch| Evidence { batches: vec![b], parent: view(99, 99), ..none() };
        assert_eq!(says(n, 50, &one(Batch { parent: named(10, "reorged"), ..batch(0, 50, 10) })), (Unknown, "batch_block_not_on_l1_canonical_chain"));
        assert_eq!(says(n, 50, &one(Batch { last_hash: Some("other".into()), ..batch(0, 50, 10) })), (Unknown, "batch_does_not_match_held_l2_chain"));
        assert_eq!(says(n, 50, &one(Batch { last_hash: None, ..batch(0, 50, 10) })), (Unknown, "batch_hash_missing"));
        let agreed = batch(0, 50, 10);
        let repeated = Evidence { batches: vec![agreed.clone(), agreed.clone()], ..ev(10, 20) };
        assert_eq!(says(n, 50, &repeated).0, Finalized);
        let different = batch(0, 50, 20);
        for batches in [vec![agreed.clone(), different.clone()], vec![different, agreed]] {
            assert_eq!(says(n, 50, &Evidence { batches, ..ev(10, 20) }), (Unknown, "batch_evidence_conflict"));
        }
        let stale_l1 = Parent { chain: &l1, finalized: Some(named(15, "reorged")), safe: Some(named(20, "L20")) };
        assert_eq!(says(n, 50, &Evidence { parent: Some(stale_l1), ..ev(10, 20) }), (Unknown, "l1_finalized_reference_not_on_held_chain"));
    }
}

#[test]
fn an_answer_names_its_verdict_and_what_it_rests_on() {
    let names = [Finalized, Safe, PolicyDepth, Observed, Orphaned, Unknown].map(Verdict::name);
    assert_eq!(names, ["finalized", "safe", "policy_depth", "observed", "orphaned", "unknown"]);
    let l1 = chain("L");
    let batch = Batch { first: 0, last: 50, last_hash: Some("h50".into()), parent: named(10, "L10") };
    let ev = Evidence { batches: vec![batch], parent: Some(Parent { chain: &l1, finalized: Some(named(10, "L10")), safe: None }), ..none() };
    let a = asked(BASE, 50, "h50", None, None, &ev).unwrap();
    assert_eq!((a.parent, a.via), (Some(named(10, "L10")), None));
    let cert = Certificate { block: r(60), round_one: Some(80), round_two: None, total_stake: 100 };
    let a = asked(SOL, 55, "h55", Some(1065), None, &Evidence { certificates: vec![cert], ..none() }).unwrap();
    assert_eq!((a.verdict, a.via, a.parent), (Finalized, Some(60), None));
}

#[test]
fn bitcoin_depth_is_policy_and_never_final() {
    let deep = |tip: Reference, d| Evidence { tip: Some(tip), policy_depth: Some(d), ..none() };
    assert_eq!(says(BTC, 100, &Evidence { tip: Some(r(200)), ..none() }), (Observed, "no_depth_policy"));
    assert_eq!(says(BTC, 95, &deep(r(100), 6)), (PolicyDepth, "probabilistic"));
    assert_eq!(says(BTC, 96, &deep(r(100), 6)), (Observed, "below_policy_depth"));
    assert_eq!(says(BTC, 96, &deep(r(101), 6)).0, PolicyDepth);
    assert_eq!(says(BTC, 95, &deep(named(100, "z"), 6)), (Unknown, "tip_not_on_held_chain"));
    assert_eq!(says(BTC, 95, &deep(r(90), 6)), (Unknown, "tip_below_requested_block"));
    assert_eq!(says(BTC, 95, &Evidence { policy_depth: Some(6), ..none() }).0, Unknown);
    assert_eq!(says(BTC, 5, &deep(r(5), 1)).0, PolicyDepth);
    assert_eq!(asked(BTC, 95, "h95", None, None, &deep(r(100), 6)).unwrap().depth, Some(("proof_of_work", Some(6))));
    assert_eq!(code(asked(BTC, 1, "h1", None, None, &deep(r(100), 0))), "invalid_policy_depth");
}

#[test]
fn solana_follows_the_epoch() {
    let n = network(SOL).unwrap();
    let id = |position, epoch| n.regime_at(position, epoch, None).map(|r| r.id);
    assert_eq!((id(None, Some(1063)), id(None, Some(1065))), (Ok("tower-bft"), Ok("alpenglow")));
    assert_eq!((id(Some(459_652_999), Some(1064)), id(Some(459_653_000), Some(1064))), (Ok("tower-bft"), Ok("alpenglow")));
    assert_eq!((code(id(None, Some(1064))), code(id(Some(1), None))), ("regime_needs_slot", "regime_needs_epoch"));
    let cert =
        |a: u128, b: Option<u128>| Evidence { certificates: vec![Certificate { block: r(60), round_one: Some(a), round_two: b, total_stake: 100 }], ..none() };
    let rooted = Evidence { rooted: Some(r(50)), ..none() };
    let (old, new) = (Some(1063), Some(1065));
    assert_eq!(at(SOL, 50, old, &rooted), (Finalized, "at_or_below_rooted_slot"));
    assert_eq!(at(SOL, 51, old, &Evidence { rooted: Some(r(50)), ..cert(100, None) }).0, Observed, "a certificate does not count yet");
    assert_eq!(at(SOL, 51, old, &Evidence { rooted: Some(named(60, "x")), ..none() }).0, Unknown);
    assert_eq!(at(SOL, 51, old, &none()).1, "no_rooted_slot");
    for (a, b, want) in [(80, None, "fast_certificate"), (60, Some(60), "two_round_certificate")] {
        assert_eq!(at(SOL, 60, new, &cert(a, b)), (Finalized, want));
    }
    for (a, b) in [(79, None), (79, Some(59)), (59, Some(79))] {
        assert_eq!(at(SOL, 60, new, &cert(a, b)), (Observed, "no_finalization_certificate"));
    }
    assert_eq!((at(SOL, 59, new, &cert(80, None)).0, at(SOL, 61, new, &cert(80, None)).0), (Finalized, Observed));
    let odd =
        |block, stake| Evidence { certificates: vec![Certificate { block, round_one: Some(stake), round_two: Some(stake), total_stake: stake }], ..none() };
    assert_eq!((at(SOL, 60, new, &odd(named(60, "fork"), 100)).0, at(SOL, 5, new, &odd(r(6), 0)).0), (Observed, Observed), "no stake is not a share of it");
    assert_eq!(at(SOL, 6, new, &odd(r(6), u128::MAX)).0, Finalized, "the product is exact");
}

#[test]
fn polygon_needs_two_thirds_and_our_hash() {
    let m = |block, power, total| Evidence { milestone: Some(Vote { block, power, total }), ..none() };
    assert_eq!(says(POL, 10, &m(r(10), 2, 3)), (Finalized, "at_or_below_milestone"));
    assert_eq!(says(POL, 11, &m(r(10), 2, 3)), (Observed, "above_milestone"));
    for (power, total) in [(66, 100), (0, 0), (1, 0), (101, 100)] {
        assert_eq!(says(POL, 10, &m(r(10), power, total)), (Observed, "milestone_below_two_thirds"));
    }
    assert_eq!(says(POL, 10, &m(named(10, "x"), 2, 3)), (Unknown, "milestone_hash_not_on_held_chain"));
    assert_eq!(says(POL, 10, &none()), (Observed, "no_milestone"));
}

#[test]
fn bnb_needs_a_justified_child_and_labels_the_fallback() {
    let votes = |ps: &[i64], power| Evidence { attestations: ps.iter().map(|p| Vote { block: r(*p), power, total: 21 }).collect(), ..none() };
    assert_eq!((says(BSC, 10, &votes(&[10, 11], 14)).0, says(BSC, 9, &votes(&[10, 11], 14)).0), (Finalized, Finalized));
    assert_eq!(asked(BSC, 9, "h9", None, None, &votes(&[10, 11], 14)).unwrap().via, Some(10));
    assert_eq!(says(BSC, 11, &votes(&[10, 11], 14)), (Observed, "justified_only"));
    assert_eq!(says(BSC, 10, &votes(&[10, 12], 14)).0, Observed);
    assert_eq!(says(BSC, 10, &votes(&[10, 11], 13)), (Observed, "not_justified"));
    let a = asked(BSC, 10, "h10", None, None, &Evidence { tip: Some(r(100)), policy_depth: Some(15), ..none() }).unwrap();
    assert_eq!((a.verdict, a.depth.unwrap().0, a.regime), (PolicyDepth, "fast_finality_absent", Some("fast-finality")));
}

#[test]
fn avalanche_acceptance_is_finality_and_receipts_are_separate() {
    let ask = |p: i64, time, ev: Evidence<'_>| asked(AVA, p, &format!("h{p}"), None, Some(time), &ev).unwrap();
    let (before, after) = ("2026-09-22T14:59:59Z", "2026-09-22T15:00:00Z");
    let accepted = |a, executed, settled| Evidence { last_accepted: Some(r(a)), last_executed: executed, last_settled: settled, ..none() };
    let parts = |a: Answer| (a.verdict, a.receipts, a.state_root);
    assert_eq!(parts(ask(10, before, accepted(10, None, None))), (Finalized, Some("available"), Some("committed")));
    assert_eq!(parts(ask(10, after, accepted(12, Some(r(10)), Some(r(8))))), (Finalized, Some("available"), Some("pending")));
    assert_eq!(parts(ask(10, after, accepted(12, Some(r(12)), Some(r(10))))), (Finalized, Some("available"), Some("committed")));
    assert_eq!(parts(ask(10, after, accepted(10, Some(r(9)), None))), (Finalized, Some("pending"), Some("unknown")));
    assert_eq!(parts(ask(10, after, accepted(10, Some(named(12, "x")), None))).1, Some("pending"));
    assert_eq!(ask(11, after, accepted(10, None, None)).reason, "not_accepted");
    assert_eq!(ask(10, after, Evidence { finalized: Some(r(20)), ..none() }).reason, "last_accepted_unavailable");
    assert_eq!(ask(10, after, Evidence { last_accepted: Some(named(20, "x")), ..none() }).reason, "last_accepted_not_on_held_chain");
    let regime = |time| network(AVA).unwrap().regime_at(None, None, time);
    assert_eq!((code(regime(None)), code(regime(Some("garbage")))), ("regime_needs_time", "invalid_instant"));
}

#[test]
fn every_source_class_answers_every_criterion() {
    assert_eq!(SOURCE_CLASSES.map(|c| c.name), ["rpc_service", "indexer", "full_node", "archive_node", "hybrid"]);
    let criteria = ["archive_state", "self_verifiable", "log_completeness_proof", "reorg_visibility", "backfill", "independent_of_vendor", "operator_burden"];
    for c in SOURCE_CLASSES {
        assert_eq!(c.answers.map(|a| a.0), criteria);
        assert!(c.answers.iter().all(|a| !a.1.is_empty() && !a.2.is_empty()));
    }
}

#[test]
fn an_unknown_part_makes_the_whole_cost_unknown() {
    let q = |amount| Quote { amount: Some(amount), currency: "USD", quoted_at: "2026-12-01T00:00:00Z", source_id: "synthetic" };
    let all = [q("100"), q("20.10"), q("0"), q("5.005"), q("50")].map(Some);
    let cost = |parts: &[Option<Quote<'_>>; 5], age| monthly_cost(parts, "USD", "2026-12-24T00:00:00Z", age);
    assert_eq!(cost(&all, 30).unwrap(), Cost { total: Some("175.11".into()), known_subtotal: "175.11".into(), missing: vec![] });
    for (part, why) in [
        (None, "unknown"),
        (Some(Quote { amount: None, ..q("1") }), "unknown"),
        (Some(Quote { currency: "EUR", ..q("1") }), "currency"),
        (Some(Quote { source_id: "", ..q("1") }), "no_source"),
        (Some(Quote { quoted_at: "2026-11-01T00:00:00Z", ..q("1") }), "expired_quote"),
        (Some(Quote { quoted_at: "2026-12-24T00:00:00.001Z", ..q("1") }), "future_quote"),
    ] {
        let mut parts = all;
        parts[2] = part;
        assert_eq!(cost(&parts, 30).unwrap(), Cost { total: None, known_subtotal: "175.11".into(), missing: vec![("egress", why)] });
        let c = cost(&[part; 5], 30).unwrap();
        assert_eq!((c.missing, c.known_subtotal.as_str()), (COST_PARTS.map(|p| (p, why)).to_vec(), "0.00"));
    }
    let on = |quoted_at| [Some(Quote { quoted_at, ..q("5") }); 5];
    assert!(cost(&on("2026-12-24T00:00:00Z"), 0).unwrap().missing.is_empty());
    assert!(cost(&on("2026-12-23T00:00:00Z"), 1).unwrap().missing.is_empty(), "the age limit is inclusive");
    assert_eq!(code(cost(&[Some(q("-1")); 5], 30)), "negative_cost");
    assert_eq!(code(cost(&[Some(q("1e3")); 5], 30)), "rational_parse_invalid");
}
