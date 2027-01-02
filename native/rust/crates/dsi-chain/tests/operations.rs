//! Translated from `test/domain/chains/operations.test.mjs`: checkpoints,
//! provider disagreement, completeness, indexer rows and network isolation.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::*;
use dsi_chain::finality::Reference;
use dsi_chain::fleet::Fleet;
use dsi_chain::history::{Canonical, Class, Completeness, Event, IndexerReport, Link, compare_events, compare_indexer, completeness, event_key};
use dsi_chain::providers::{Comparison, Report, Verdict::*, compare_providers};
use dsi_chain::replay::{Finality::*, Limits, Replay, SlotClass, Status, Through, classify_slots};
use dsi_replay::prng::{Prng, for_all};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashSet};

const MANY: usize = 100_000;

/// Forks, heads, marks, repeats and lost messages in a random order.
fn tape(r: &mut Prng, net: &str) -> Vec<Value> {
    let (by_work, slots) = (net == BTC, net == SOL);
    let (mut out, mut tips) = (vec![], vec![("g100".to_string(), 100)]);
    for i in 0..r.int(3, 14).unwrap() {
        let from = tips.len().saturating_sub(4);
        let (parent, below) = r.pick(&tips[from..]).clone();
        let (hash, position) = (format!("h{i}"), below + if slots { r.int(1, 3).unwrap() } else { 1 });
        tips.push((hash.clone(), position));
        let mut m = h_on(net, &hash, position, &parent);
        if by_work {
            m = with(m, json!({"work": r.int(1, 3).unwrap()}));
        }
        if slots {
            m = with(m, json!({"parent_position": below}));
        }
        out.extend([m, l_on(net, &hash, &[("acct", r.int(-3, 3).unwrap()), ("acct", r.int(1, 5).unwrap())])]);
        if !by_work && r.chance(0.6) {
            let m = head_on(net, &hash);
            out.push(if r.chance(0.5) { with(m, json!({"seq": i})) } else { m });
        }
        if !by_work && r.chance(0.2) {
            let (hash, position) = r.pick(&tips).clone();
            out.push(fin_on(net, position, &hash));
        }
    }
    if r.chance(0.5) {
        r.shuffle(&mut out);
    }
    let again: Vec<Value> = out.iter().filter(|_| r.chance(0.1)).cloned().collect();
    out.into_iter().chain(again).filter(|_| r.chance(0.96)).collect()
}
fn lenient(r: &mut Replay, ms: &[Value]) {
    for m in ms {
        let _ = r.apply_json(m);
    }
}
fn restarted(r: &Replay) -> Replay {
    let c = r.checkpoint();
    Replay::restore(&c.text, &c.digest, r.profile().id, MANY).unwrap()
}

#[test]
fn a_replay_that_stops_anywhere_ends_in_the_same_state() {
    let seen = std::cell::RefCell::new([0; 3]);
    let generate = |r: &mut Prng| {
        let net = *r.pick(&[ETH, BTC, SOL]);
        let t = tape(r, net);
        let last = i64::try_from(t.len()).unwrap();
        let mut cuts = [r.int(0, last).unwrap(), r.int(0, last).unwrap()].map(|c| usize::try_from(c).unwrap());
        cuts.sort_unstable();
        (net, t, cuts)
    };
    for_all(21, 1500, generate, |(net, t, [a, b])| {
        let (mut whole, mut part) = (replay(net, 4), replay(net, 4));
        lenient(&mut whole, t);
        for ms in [&t[..*a], &t[*a..*b], &t[*b..]] {
            lenient(&mut part, ms);
            part = restarted(&part);
        }
        let i = match whole.status() {
            Status::Ok { .. } => 0,
            Status::Gap { .. } => 1,
            Status::Halted(_) => 2,
        };
        seen.borrow_mut()[i] += 1;
        let view = |r: &Replay| (r.status(), r.projection(Through::Head), r.projection(Through::Finalized), r.snapshot(), r.checkpoint(), r.records());
        same(view(&part), view(&whole))
    });
    assert!(seen.borrow().iter().all(|n| *n > 50), "{seen:?}");
}

#[test]
fn a_checkpoint_needs_the_digest_that_was_recorded_for_it() {
    let r = run_with(&cat(&[&line("a", 101, 3, "g100"), &[h("shadow", 102, "a101"), head("a103")]]), 4);
    let c = r.checkpoint();
    let restore = |text: &str, digest: &str, net| Replay::restore(text, digest, net, MANY).map(|r| r.checkpoint());
    assert_eq!(restore(&c.text, &c.digest, ETH), Ok(c.clone()));
    let spaced = serde_json::to_string_pretty(&serde_json::from_str::<Value>(&c.text).unwrap()).unwrap();
    assert_eq!(restore(&spaced, &c.digest, ETH), Ok(c.clone()), "the layout does not matter");
    let mut changed: Value = serde_json::from_str(&c.text).unwrap();
    changed["state"]["logs"][1][1][0]["delta"] = "9".into();
    changed.as_object_mut().unwrap().remove("digest");
    let own = dsi_replay::canonical::digest(&changed).unwrap();
    changed["digest"] = own.clone().into();
    assert_eq!(code(restore(&changed.to_string(), &c.digest, ETH)), "checkpoint_digest_mismatch", "agreeing with itself is not enough");
    // The same layout, with the right digest written in front of a changed body.
    let forged = c.text.replacen("\"max_rewind\":", "\"max_rewind\":1", 1);
    assert!(forged != c.text && forged.contains(&c.digest));
    assert_eq!(code(restore(&forged, &c.digest, ETH)), "checkpoint_digest_mismatch", "a digest in the text proves nothing");
    assert_eq!(code(restore(&c.text, "", ETH)), "checkpoint_digest_mismatch");
    assert_eq!(code(restore(&c.text, &c.digest, BASE)), "wrong_chain");
    for bad in ["", "{}", "[]", "null", &c.text.replace("checkpoint/1", "checkpoint/2"), &c.text[..c.text.len() - 1]] {
        assert_eq!(code(restore(bad, &c.digest, ETH)), "unknown_checkpoint");
    }
    // Whoever controls the digest too can still not bring the engine into an impossible state.
    let base: Value = serde_json::from_str(&c.text).unwrap();
    let twice = |v: &Value| json!([v.as_array().unwrap().as_slice(), v.as_array().unwrap()].concat());
    for (at, v) in [
        ("/state/chain", json!([])),
        ("/state/chain", json!(["a101"])),
        ("/state/chain", json!(["g100", "zz"])),
        ("/state/chain", json!(["g100", "a103"])),
        ("/state/chain", json!(["g100", "a102", "a101", "a103"])),
        ("/state/headers", json!([])),
        ("/state/headers", twice(&base["state"]["headers"])),
        ("/state/headers/4/parent_position", json!(99)),
        ("/state/logs", json!([])),
        ("/state/logs", twice(&base["state"]["logs"])),
        ("/state/logs/1/1/0/ordinal", json!(3)),
        ("/state/orphans", json!([["a103", 103]])),
        ("/state/finalized", json!({"position": 103, "hash": "g100"})),
        ("/state/finalized", json!({"position": 105, "hash": "zz"})),
    ] {
        let mut v2 = base.clone();
        *v2.pointer_mut(at).unwrap() = v;
        v2.as_object_mut().unwrap().remove("digest");
        let d = dsi_replay::canonical::digest(&v2).unwrap();
        assert_eq!(code(restore(&v2.to_string(), &d, ETH)), "bad_checkpoint", "{at}");
    }
}

fn b(position: i64, hash: &str) -> Reference {
    Reference { position, hash: hash.into() }
}
fn rep(provider: &str, upstream: &str, hashes: &[&str]) -> Report {
    let headers: Vec<Reference> = (100..).zip(hashes).map(|(p, h)| b(p, h)).collect();
    let upstream = Some(upstream).filter(|u| *u != "-").map(String::from);
    Report { provider: provider.into(), upstream, network: ETH.into(), head: headers[headers.len() - 1].clone(), finalized: None, headers }
}
fn cmp(rs: &[Report]) -> Comparison {
    compare_providers(rs, ETH, 2).unwrap()
}

#[test]
fn agreement_needs_the_same_hash_from_independent_upstreams() {
    let two = |a, c| cmp(&[rep("p", a, &["a", "b"]), rep("q", c, &["a", "b"])]);
    assert_eq!((two("u1", "u2").agreed_to, two("u1", "u2").verdict), (Some((101, "b".into(), 2)), Agree));
    for (x, y) in [("u1", "u1"), ("-", "-"), ("", "-"), ("u1", "-"), ("", "u2"), ("u1", " ")] {
        assert_eq!((two(x, y).verdict, two(x, y).agreed_to), (Insufficient, None), "an undeclared upstream is not independent");
    }
    let lag = cmp(&[rep("p", "u1", &["a", "b", "c"]), rep("q", "u2", &["a"])]);
    assert_eq!((lag.verdict, lag.behind, lag.agreed_to.unwrap().0), (Lagging, vec![("q".into(), 2)], 100));
}

#[test]
fn an_agreed_ancestor_alone_does_not_explain_a_lagging_head() {
    let high = Report { head: b(102, "c"), headers: vec![b(100, "a")], ..rep("high", "first", &["a"]) };
    let low = rep("low", "second", &["a", "b"]);
    let shadow = rep("mirror", "second", &["a", "b"]);
    let result = cmp(&[high.clone(), low.clone(), shadow.clone()]);
    assert_eq!(result.verdict, Insufficient);
    assert_eq!(result.agreed_to, Some((100, "a".into(), 2)));

    let mut high = high;
    high.headers.push(b(101, "b"));
    let result = cmp(&[high.clone(), low.clone(), shadow]);
    assert_eq!(result.verdict, Lagging);
    assert_eq!(result.agreed_to, Some((101, "b".into(), 2)));
    let invalid = Report { finalized: Some(b(103, "d")), ..high };
    assert_eq!(code(compare_providers(&[invalid, low], ETH, 2)), "finalized_after_head");
}

#[test]
fn a_fork_is_not_decided_by_majority_and_a_final_conflict_is_worse() {
    let f = cmp(&[rep("p", "u1", &["a", "b"]), rep("q", "u2", &["a", "b"]), rep("r", "u3", &["a", "x"])]);
    assert_eq!((f.verdict, f.agreed_to.unwrap().0), (Fork, 100));
    assert_eq!(f.conflicts[0].claims.iter().map(|c| c.2).collect::<Vec<_>>(), [2, 1]);
    let fin = |p, h| Report { finalized: Some(b(p, h)), ..rep("p", "u1", &["a", "b"]) };
    let other = rep("q", "u2", &["a", "x"]);
    assert_eq!(cmp(&[fin(101, "b"), other.clone()]).verdict, FinalizedConflict);
    assert_eq!(cmp(&[fin(100, "a"), other]).verdict, Fork);
    let e = cmp(&[Report { head: b(101, "z"), ..rep("p", "u1", &["a", "b"]) }, rep("q", "u2", &["a", "b"])]);
    assert_eq!((e.verdict, e.equivocating), (Equivocation, vec!["p".to_string()]));
}

#[test]
fn provider_reports_are_checked() {
    let one = |r: Report| compare_providers(&[r], ETH, 2);
    let p = || rep("p", "u", &["a"]);
    assert_eq!(code(compare_providers(&[], ETH, 1)), "at_least_two_independent_upstreams");
    assert_eq!(code(compare_providers(&[], "eip155:999", 2)), "unsupported_network");
    assert_eq!(code(one(Report { network: BASE.into(), ..p() })), "wrong_chain");
    assert_eq!(code(one(Report { provider: String::new(), ..p() })), "provider_required");
    assert_eq!(code(compare_providers(&[p(), rep("p", "v", &["a"])], ETH, 2)), "provider_listed_twice");
    for bad in [b(-1, "a"), b(1, "")] {
        assert_eq!(code(one(Report { head: bad.clone(), ..p() })), "header_required");
        assert_eq!(code(one(Report { finalized: Some(bad.clone()), ..p() })), "header_required");
        assert_eq!(code(one(Report { headers: vec![bad], ..p() })), "header_required");
    }
    assert_eq!(cmp(&[]).verdict, Insufficient);
    let zero = |name: &str, up: &str| Report { headers: vec![], head: b(0, "a"), ..rep(name, up, &["a"]) };
    assert_eq!(cmp(&[zero("p", "u"), zero("q", "v")]).verdict, Agree, "zero is a position");
    let h = |t: &str, ps: [i64; 3]| ps.iter().map(|p| b(*p, &format!("{t}{p}"))).collect();
    let c = cmp(&[Report { headers: h("x", [103, 99, 101]), ..p() }, Report { headers: h("y", [101, 103, 99]), ..rep("q", "v", &["a"]) }]);
    assert_eq!((c.conflicts.iter().map(|c| c.position).collect::<Vec<_>>(), c.agreed_to), (vec![99, 101, 103], None));
}

fn link(position: i64, parent: i64) -> Link {
    Link { position, hash: format!("h{position}"), parent: format!("h{parent}"), parent_position: Some(parent) }
}
fn full(net: &str, from: i64, to: i64, headers: &[Link], kept: i64) -> dsi_chain::Result<Completeness> {
    completeness(net, from, to, headers, &headers.iter().map(|h| h.hash.as_str()).collect(), kept)
}

#[test]
fn a_missing_body_a_missing_header_a_pruned_range_and_a_skipped_slot_differ() {
    use Class::*;
    let all: Vec<Link> = (1..=5).map(|p| link(p, p - 1)).collect();
    assert_eq!(full(ETH, 1, 5, &all, 0).unwrap().state, "complete");
    let bodies = |b: &[&str]| completeness(ETH, 1, 5, &all, &b.iter().copied().collect(), 0).unwrap();
    assert_eq!(bodies(&["h1", "h2", "h4", "h5"]).ranges, [(Complete, 1, 2), (HeaderOnly, 3, 3), (Complete, 4, 5)]);
    assert_eq!(bodies(&["h1"]).state, "gap");
    assert_eq!(full(ETH, 1, 5, &all[..4], 0).unwrap().counts, [4, 0, 0, 1, 0]);
    let p = full(ETH, 1, 5, &all[2..], 3).unwrap();
    assert_eq!((p.state, p.counts), ("pruned", [3, 0, 0, 0, 2]));
    assert_eq!(full(ETH, 1, 5, &all[2..], 2).unwrap().state, "gap", "a position that the source should have is missing");
    let mut cut = [all[2].clone(), all[0].clone(), all[1].clone()];
    (cut[0].parent, cut[2].parent) = ("x".into(), "y".into());
    let c = full(ETH, 1, 3, &cut, 0).unwrap();
    assert_eq!((c.state, c.broken.iter().map(|b| b.0).collect::<Vec<_>>()), ("broken_link", vec![2, 3]));
    let two = [&all[..], &[Link { hash: "z".into(), ..link(3, 2) }]].concat();
    assert_eq!(code(full(ETH, 1, 5, &two, 0)), "two_branches");
    for (from, to, kept) in [(5, 4, 0), (-1, 5, 0), (1, 5, -1), (1, i64::MAX, 0)] {
        assert_eq!(code(full(ETH, from, to, &all, kept)), "bad_range");
    }
    let s = |hs: &[Link]| full(SOL, 1, 5, hs, 0).unwrap();
    assert_eq!(s(&[link(1, 0), link(2, 1), link(5, 2)]).counts, [3, 0, 2, 0, 0]);
    assert_eq!(s(&[link(1, 0), link(2, 1), link(5, 4)]).ranges, [(Complete, 1, 2), (Missing, 3, 4), (Complete, 5, 5)], "slot 4 had a block");
    assert_eq!(s(&[link(1, 0), link(2, 1)]).counts[3], 3);
    assert_eq!(code(full(SOL, 1, 5, &[Link { parent_position: None, ..link(1, 0) }], 0)), "slot_parent_required");
    assert_eq!(full(ETH, 2, 2, &all, 0).unwrap().state, "complete", "one position is a range");
    let far = full(ETH, 0, 9_007_199_254_740_991, &all, 7).unwrap();
    assert_eq!(far.counts, [5, 0, 0, 9_007_199_254_740_985, 2], "the size of the range costs nothing");
}

#[test]
fn complete_ranges_require_consistent_header_coordinates() {
    let good = link(2, 1);
    assert_eq!(full(ETH, 2, 2, &[good.clone(), good.clone()], 0).unwrap().state, "complete");
    assert_eq!(code(full(ETH, 2, 2, &[link(2, 0)], 0)), "parent_position_mismatch");

    let conflicting = Link { parent: "different".into(), ..good.clone() };
    for headers in [[good.clone(), conflicting.clone()], [conflicting, good.clone()]] {
        assert_eq!(code(full(ETH, 2, 2, &headers, 0)), "header_contradiction");
    }

    let misplaced = Link { hash: good.hash.clone(), ..link(3, 2) };
    assert_eq!(code(full(ETH, 2, 3, &[good, misplaced], 0)), "header_contradiction");
}

#[test]
fn a_skipped_slot_cannot_contain_a_held_block_or_another_claimed_parent() {
    for contradictory in [link(104, 100), link(108, 104)] {
        let jump = link(106, 100);
        for headers in [[jump.clone(), contradictory.clone()], [contradictory, jump.clone()]] {
            assert_eq!(code(full(SOL, 101, 105, &headers, 0)), "two_branches");
        }
    }

    let before = link(100, 97);
    let after = link(106, 100);
    let result = full(SOL, 100, 106, &[after, before], 0).unwrap();
    assert_eq!(result.ranges, [(Class::Complete, 100, 100), (Class::Skipped, 101, 105), (Class::Complete, 106, 106)]);
}

#[test]
fn ranges_agree_with_looking_at_every_position() {
    let generate = |r: &mut Prng| {
        let slots = r.chance(0.7);
        let mut headers = BTreeMap::new();
        for _ in 0..r.int(0, 8).unwrap() {
            let p = r.int(0, 25).unwrap();
            let parent = if slots { p - r.int(1, 6).unwrap() } else { p - 1 };
            headers.insert(p, link(p, parent));
        }
        let bodies: HashSet<String> = headers.values().filter(|_| r.chance(0.8)).map(|h| h.hash.clone()).collect();
        let from = r.int(0, 20).unwrap();
        (slots, headers, bodies, from, from + r.int(0, 12).unwrap(), r.int(0, 20).unwrap())
    };
    for_all(8, 3000, generate, |(slots, headers, bodies, from, to, kept)| {
        let list: Vec<Link> = headers.values().rev().cloned().collect();
        let checked = completeness(if *slots { SOL } else { ETH }, *from, *to, &list, &bodies.iter().map(String::as_str).collect(), *kept);
        let blocks: Vec<(i64, i64)> = headers.values().map(|h| (h.position, h.parent_position.unwrap())).collect();
        if *slots
            && blocks
                .iter()
                .any(|&(child, parent)| blocks.iter().flat_map(|&(held, claimed)| [held, claimed]).any(|occupied| parent < occupied && occupied < child))
        {
            return same(checked.unwrap_err().code, "two_branches");
        }
        let got = checked.unwrap();
        let classes: BTreeMap<i64, SlotClass> = classify_slots(&blocks, *from, *to).unwrap().into_iter().collect();
        let one = |p: i64| match headers.get(&p) {
            Some(h) if bodies.contains(&h.hash) => Class::Complete,
            Some(_) => Class::HeaderOnly,
            None if *slots && classes[&p] == SlotClass::Skipped => Class::Skipped,
            None if p < *kept => Class::Pruned,
            None => Class::Missing,
        };
        let flat: Vec<Class> = got.ranges.iter().flat_map(|(c, a, b)| (*a..=*b).map(|_| *c)).collect();
        same(flat.clone(), (*from..=*to).map(one).collect())?;
        same(got.counts.iter().sum::<i64>(), to - from + 1)?;
        same(got.ranges.windows(2).any(|w| w[0].0 == w[1].0), false)
    });
}

fn event(over: Value) -> Event {
    Event::from_json(&with(json!({"position": 1, "block_hash": "0xaa"}), over)).unwrap()
}

#[test]
fn event_names_differ_between_networks_and_order_exists_only_inside_one() {
    let e = event(json!({"tx_index": 0, "log_index": 0}));
    let key = |net, e: &Event| event_key(net, e);
    assert_eq!(key(ETH, &e).unwrap(), r#"["eip155:1","0xaa",0,0]"#);
    assert_ne!(key(ETH, &e), key(BASE, &e));
    assert_eq!(key(ETH, &e), key(ETH, &event(json!({"tx_index": 0, "log_index": 0, "value": "9"}))));
    for bad in [json!({"tx_index": 0}), json!({"tx_index": 0, "log_index": null}), json!({"tx_index": 0, "log_index": -1})] {
        let e = key(ETH, &event(bad)).unwrap_err();
        assert_eq!((e.code, e.detail.as_deref()), ("event_identity", Some("log_index")));
    }
    assert_eq!(key(ETH, &Event { block_hash: String::new(), ..e.clone() }).unwrap_err().detail.as_deref(), Some("block_hash"));
    assert_eq!(code(key("eip155:999", &e)), "unsupported_network");
    assert_eq!(key(SOL, &event(json!({"tx_index": 0, "instruction_index": 1, "inner_index": null}))).unwrap(), format!(r#"["{SOL}","0xaa",0,1,null]"#));
    assert_eq!(key(SOL, &event(json!({"tx_index": 0, "instruction_index": 1}))).unwrap_err().detail.as_deref(), Some("inner_index"));
    for bad in [json!({"position": 1, "block_hash": ""}), json!({"position": 1, "block_hash": "a", "tx_index": 0.5})] {
        assert_eq!(code(Event::from_json(&bad)), "event_identity");
    }
    assert_eq!(code(Event::from_json(&json!({"position": -1, "block_hash": "a"}))), "bad_position");
    let at = |o: Value| event(with(json!({"network": SOL, "tx_index": 0, "instruction_index": 0, "inner_index": null}), o));
    let want = [
        at(json!({})),
        at(json!({"inner_index": 0})),
        at(json!({"inner_index": 1})),
        at(json!({"instruction_index": 1})),
        at(json!({"tx_index": 1})),
        at(json!({"position": 2, "block_hash": "c"})),
    ];
    let mut xs = want.clone();
    xs.reverse();
    xs.sort_by(|a, b| compare_events(a, b).unwrap());
    assert_eq!(xs, want);
    assert_eq!(code(compare_events(&at(json!({})), &at(json!({"network": ETH})))), "no_order_between_networks");
    assert_eq!(code(compare_events(&at(json!({})), &at(json!({"block_hash": "z"})))), "two_blocks_at_one_position");
}

fn row(position: i64, block_hash: &str, tx: i64, value: &str) -> Event {
    event(json!({"position": position, "block_hash": block_hash, "tx_index": tx, "log_index": 0, "value": value}))
}
fn judged(rows: &[Event], indexed_to: i64) -> IndexerReport {
    let (a, b) = ([row(5, "a", 0, "1"), row(5, "a", 1, "2")], [row(7, "b", 0, "3")]);
    let blocks = [Canonical { position: 5, hash: "a", events: &a }, Canonical { position: 7, hash: "b", events: &b }];
    compare_indexer(ETH, &blocks, rows, indexed_to, &["value"]).unwrap()
}

#[test]
fn each_kind_of_indexer_fault_has_its_own_list() {
    let good = || vec![row(5, "a", 0, "1"), row(5, "a", 1, "2"), row(7, "b", 0, "3")];
    let sizes = |r: &IndexerReport| [r.missing.len(), r.orphaned.len(), r.invented.len(), r.altered.len(), r.repeated.len()];
    type Fault = fn(&mut Vec<Event>);
    let kinds: [Fault; 5] = [
        |x| x.retain(|e| e.position != 7),
        |x| x.push(row(5, "z", 0, "1")),
        |x| x.push(row(5, "a", 9, "1")),
        |x| x[0] = row(5, "a", 0, "8"),
        |x| x.insert(0, row(5, "a", 1, "2")),
    ];
    let mut back = good();
    back.reverse();
    assert_eq!((judged(&good(), 7).state, judged(&back, 7).state), ("consistent", "consistent"));
    for i in 0..5 {
        for j in i..5 {
            let mut rows = good();
            kinds[j](&mut rows);
            if i != j {
                kinds[i](&mut rows);
            }
            let r = judged(&rows, 7);
            assert_eq!(r.state, "inconsistent", "two kinds never cancel each other out");
            if i == j {
                assert_eq!(sizes(&r), std::array::from_fn(|k| usize::from(k == i)));
            }
        }
    }
    let behind = judged(&good()[..2], 5);
    assert_eq!((behind.state, behind.judged, judged(&good()[..2], 6).missing.len()), ("behind", (5, 5), 0));
    assert_eq!((judged(&good(), 5).above_watermark, judged(&good()[..2], 7).missing.len()), (1, 1));
    for p in [4, 6, 8] {
        let mut rows = good();
        rows.push(row(p, "z", 0, "1"));
        let r = judged(&rows, 7);
        assert_eq!((r.unjudged, r.orphaned.len(), r.state), (1, 0, "consistent"), "position {p}");
    }
}

#[test]
fn named_events_cannot_be_relabelled_as_another_chain() {
    let mut foreign = row(5, "a", 0, "1");
    foreign.network = Some(BASE.into());
    assert_eq!(code(event_key(ETH, &foreign)), "wrong_chain");
    let block = Canonical { position: 5, hash: "a", events: std::slice::from_ref(&foreign) };
    assert_eq!(code(compare_indexer(ETH, &[block], &[], 5, &["value"])), "wrong_chain");
}

#[test]
fn an_orphaned_indexer_row_cannot_satisfy_a_missing_canonical_event() {
    let canonical = row(5, "a", 0, "1");
    let expected_key = event_key(ETH, &canonical).unwrap();
    let blocks = [Canonical { position: 5, hash: "a", events: &[canonical] }, Canonical { position: 7, hash: "b", events: &[] }];
    let wrong = row(7, "a", 0, "1");
    let report = compare_indexer(ETH, &blocks, &[wrong], 7, &["value"]).unwrap();
    assert_eq!(report.state, "inconsistent");
    let expected_keys = [expected_key];
    assert_eq!(report.orphaned, expected_keys);
    assert_eq!(report.missing, expected_keys);

    let reused_hash = [blocks[0].clone(), Canonical { hash: "a", ..blocks[1] }];
    assert_eq!(code(compare_indexer(ETH, &reused_hash, &[], 7, &["value"])), "header_contradiction");
}

#[test]
fn an_indexer_comparison_refuses_what_it_cannot_compare() {
    let events = [row(5, "a", 0, "1")];
    let block = Canonical { position: 5, hash: "a", events: &events };
    let c = |blocks: &[Canonical], rows: &[Event], fields: &[&str]| compare_indexer(ETH, blocks, rows, 9, fields);
    let one = std::slice::from_ref(&block);
    assert_eq!(code(c(&[], &[], &["value"])), "no_canonical_blocks");
    assert_eq!(code(c(one, &[], &[])), "fields_required");
    assert_eq!(code(c(&[block.clone(), Canonical { hash: "b", events: &[], ..block.clone() }], &[], &["value"])), "two_branches");
    assert_eq!(code(c(one, &[Event { network: Some(BASE.into()), ..events[0].clone() }], &["value"])), "wrong_chain");
    let bare = event(json!({"position": 5, "block_hash": "a", "tx_index": 0, "log_index": 0}));
    let e = c(one, &[bare], &["value"]).unwrap_err();
    assert_eq!((e.code, e.detail.as_deref()), ("field_missing", Some("value")));
    let twice = [events[0].clone(), events[0].clone()];
    assert_eq!(code(c(&[Canonical { events: &twice, ..block.clone() }], &[], &["value"])), "canonical_event_repeated");
    assert_eq!(code(c(&[Canonical { hash: "b", ..block.clone() }], &[], &["value"])), "event_of_another_block");
}

fn fleet(nets: &[&str]) -> Fleet {
    Fleet::new(nets.iter().map(|n| ((*n).to_string(), start(), Limits { max_rewind: 4, max_records: MANY }))).unwrap()
}
fn send(f: &mut Fleet, ms: &[Value]) {
    ms.iter().for_each(|m| f.apply(m).unwrap());
}
fn origin(net: &str, block: &str, position: i64, hash: &str) -> Value {
    json!({"network": net, "op": "origin", "block_hash": block, "origin": {"position": position, "hash": hash}})
}
#[test]
fn origins_share_the_record_limit_of_their_network() {
    for (max_records, blocks) in (4..9).flat_map(|n| (0..3).map(move |b| (n, b))) {
        let mut f = Fleet::new([(BASE.to_string(), start(), Limits { max_rewind: 4, max_records })]).unwrap();
        if blocks > 0 {
            send(&mut f, &line_on(BASE, "a", 101, blocks, "g100", 1)[..1]);
        }
        let held = f.get(BASE).unwrap().records();
        let taken = (0..9).take_while(|i| f.apply(&origin(BASE, &format!("b{i}"), 1, "x")).is_ok()).count();
        assert_eq!(taken + held, max_records);
        assert_eq!(code(f.apply(&origin(BASE, "b9", 1, "x"))), "capacity_reached");
        assert_eq!(code(f.apply(&h_on(BASE, "a103", 103, "a102"))), "capacity_reached");
        send(&mut f, &[origin(BASE, "b0", 1, "x")]);
        let (saved, digest) = f.checkpoint().unwrap();
        let restored = Fleet::restore(&saved, &digest, max_records).unwrap();
        assert_eq!(restored.checkpoint().unwrap(), (saved, digest));
    }
}
#[test]
fn a_refusal_names_its_reason_and_never_repeats_the_input() {
    const MARK: &str = "SYNTHETIC-SECRET-7f3a";
    let mut f = fleet(&FOUR);
    let all = [
        dsi_chain::profiles::network(MARK).err(),
        Fleet::new([(MARK.to_string(), start(), Limits { max_rewind: 4, max_records: MANY })]).err(),
        f.get(MARK).err(),
        f.apply(&json!({"network": MARK})).err(),
        f.apply(&json!({"network": BASE, "op": MARK})).err(),
        f.apply(&json!({"network": BASE, "op": "origin", MARK: 1})).err(),
    ];
    for (i, e) in all.into_iter().enumerate() {
        let e = e.unwrap_or_else(|| panic!("case {i} was accepted"));
        assert!(!e.to_string().contains(MARK), "case {i}: {e}");
    }
}
const FOUR: [&str; 4] = [ETH, BASE, ARB, BTC];

#[test]
fn a_halt_or_a_bad_message_on_one_network_changes_no_other() {
    let mut f = fleet(&FOUR);
    send(&mut f, &cat(&[&line_on(BASE, "b", 101, 3, "g100", 1), &[head_on(BASE, "b103")], &line("a", 101, 3, "g100"), &[head("a103")]]));
    let base = |f: &Fleet| f.get(BASE).unwrap().checkpoint();
    let before = base(&f);
    send(&mut f, &[fin(103, "a103"), fin(102, "zz")]);
    assert!(matches!(f.get(ETH).unwrap().status(), Status::Halted(_)));
    assert_eq!(code(f.apply(&slot("x", 101, "g100", 100))), "network_not_configured");
    assert_eq!(code(f.apply(&Value::Null)), "network_not_configured");
    assert_eq!(code(f.apply(&head_on(BTC, "x"))), "head_is_selected_by_work");
    assert_eq!(code(f.apply(&h_on(BASE, "b103", 109, "q"))), "header_contradiction");
    assert_eq!(base(&f), before);
    let twice = [ETH, ETH].map(|n| (n.to_string(), start(), Limits { max_rewind: 1, max_records: 9 }));
    assert_eq!(code(Fleet::new(twice)), "network_listed_twice");
    assert_eq!(code(f.get(SOL)), "network_not_configured");
    assert_eq!(f.networks().map(|n| n.0).collect::<Vec<_>>(), [BTC, ETH, ARB, BASE], "in order of name");
}

#[test]
fn a_layer_two_block_is_supported_only_while_its_parent_block_is() {
    let mut f = fleet(&FOUR);
    send(&mut f, &cat(&[&line("a", 101, 3, "g100"), &[head("a103")], &line_on(BASE, "b", 101, 2, "g100", 1)]));
    send(&mut f, &[head_on(BASE, "b102"), fin_on(BASE, 102, "b102"), origin(BASE, "b101", 101, "a101"), origin(BASE, "b102", 103, "a103")]);
    let on = |f: &Fleet, h| f.supports(BASE, h).unwrap();
    assert_eq!(on(&f, "b102"), Ok(Observed), "the layer 2 says final, but its parent block is not");
    send(&mut f, &[fin(101, "a101")]);
    assert_eq!(on(&f, "b101"), Ok(Finalized));
    send(&mut f, &cat(&[&line("x", 103, 2, "a102"), &[head("x104")]]));
    assert_eq!((on(&f, "b102"), on(&f, "b101")), (Err("parent_orphaned".into()), Ok(Finalized)));
    let empty = with(origin(BASE, "c", 5, "x"), json!({"origin": null}));
    for (m, want) in [
        (origin(BASE, "b101", 101, "other"), "origin_contradiction"),
        (origin(BASE, "b101", 102, "a101"), "origin_contradiction"),
        (origin(ETH, "a101", 1, "q"), "network_has_no_parent_chain"),
        (origin(BASE, "c", 5, ""), "bad_origin"),
        (origin(BASE, "", 5, "x"), "bad_origin"),
        (empty, "bad_origin"),
        (with(origin(BASE, "c", 5, "x"), json!({"origin": {"position": 1.5, "hash": "x"}})), "bad_origin"),
        (with(origin(BASE, "c", 5, "x"), json!({"memo": 1})), "unknown_field"),
    ] {
        assert_eq!(code(f.apply(&m)), want, "{m}");
    }
    send(&mut f, &[origin(BASE, "b101", 101, "a101")]);
    assert_eq!(on(&f, "none"), Err("unknown_block".into()), "the layer's own reason comes first");
    assert_eq!(f.supports(ETH, "a101").unwrap(), Ok(Finalized));
    send(&mut f, &[fin(101, "zz")]);
    assert_eq!(on(&f, "b101"), Err("parent_projection_halted".into()));

    let mut g = fleet(&[BASE]);
    send(&mut g, &cat(&[&line_on(BASE, "b", 101, 1, "g100", 1), &[head_on(BASE, "b101")]]));
    assert_eq!(on(&g, "b101"), Err("parent_block_unknown".into()));
    send(&mut g, &[origin(BASE, "b101", 101, "a101")]);
    assert_eq!(on(&g, "b101"), Err("parent_chain_not_configured".into()));
    let mut w = fleet(&[BASE, ETH]);
    send(
        &mut w,
        &cat(&[
            &line_on(BASE, "b", 101, 1, "g100", 1),
            &[head_on(BASE, "b101"), origin(BASE, "b101", 102, "a101")],
            &line("a", 101, 2, "g100"),
            &[head("a102")],
        ]),
    );
    assert_eq!(on(&w, "b101"), Err("parent_position_contradiction".into()));
}

#[test]
fn networks_can_be_interleaved_and_restarted_in_any_way() {
    let mut r = Prng::new(900);
    for _ in 0..150 {
        let tapes = FOUR.map(|n| tape(&mut r, n));
        let state = |f: &Fleet, n: &str| f.get(n).unwrap().checkpoint();
        let alone: Vec<_> = FOUR
            .iter()
            .zip(&tapes)
            .map(|(n, t)| {
                let mut f = fleet(&FOUR);
                t.iter().for_each(|m| drop(f.apply(m)));
                state(&f, n)
            })
            .collect();
        let (mut f, mut next) = (fleet(&FOUR), [0; 4]);
        while let Some(open) = Some((0..4).filter(|i| next[*i] < tapes[*i].len()).collect::<Vec<_>>()).filter(|o| !o.is_empty()) {
            let i = *r.pick(&open);
            let _ = f.apply(&tapes[i][next[i]]);
            next[i] += 1;
            if r.chance(0.05) {
                let (saved, expected) = f.checkpoint().unwrap();
                f = Fleet::restore(&saved, &expected, MANY).unwrap();
            }
        }
        assert_eq!(FOUR.map(|n| state(&f, n)).to_vec(), alone);
    }
}

#[test]
fn a_saved_fleet_is_accepted_only_whole() {
    let mut f = fleet(&FOUR);
    send(&mut f, &[origin(BASE, "b1", 101, "a101")]);
    let (saved, expected) = f.checkpoint().unwrap();
    let again = Fleet::restore(&saved, &expected, MANY).unwrap();
    assert_eq!(again.checkpoint().unwrap(), (saved.clone(), expected.clone()));
    let mut s = saved.clone();
    s.origins = "[]".into();
    assert_eq!(code(Fleet::restore(&s, &expected, MANY)), "checkpoint_digest_mismatch");
    let mut e = expected.clone();
    e.networks.insert(ETH.into(), "0".into());
    assert_eq!(code(Fleet::restore(&saved, &e, MANY)), "checkpoint_digest_mismatch");
    let mut s = saved.clone();
    s.networks.remove(1);
    assert_eq!(code(Fleet::restore(&s, &expected, MANY)), "checkpoint_digest_mismatch", "a network must not vanish");
    let mut e = expected;
    e.networks.remove(ETH);
    assert_eq!(code(Fleet::restore(&saved, &e, MANY)), "checkpoint_digest_mismatch");
}

#[test]
fn a_replay_is_a_view_of_its_canonical_chain() {
    let r = run_with(&cat(&[&line("a", 101, 3, "g100"), &line("b", 101, 2, "g100"), &[head("a103")]]), 4);
    let view: &dyn dsi_chain::finality::View = &r;
    assert_eq!([99, 100, 101, 103, 104].map(|p| view.hash_at(p)), [None, Some("g100"), Some("a101"), Some("a103"), None]);
}

#[test]
fn slots_are_classified_in_a_bounded_range_of_safe_numbers() {
    use SlotClass::*;
    let got = classify_slots(&[(12, 10), (15, 13)], 9, 16).unwrap();
    assert_eq!(got, [(9, Unknown), (10, Gap), (11, Skipped), (12, Block), (13, Gap), (14, Skipped), (15, Block), (16, Unknown)]);
    assert_eq!(classify_slots(&[(12, 8)], 9, 10).unwrap(), [(9, Skipped), (10, Skipped)], "a block after the range proves both");
    for (from, to) in [(5, 4), (0, 10_000_001), (i64::MIN, i64::MAX), (0, i64::MAX), (i64::MIN, 0)] {
        assert_eq!(code(classify_slots(&[], from, to)), "bad_range", "{from} to {to}");
    }
    assert_eq!(code(classify_slots(&[(5, i64::MAX)], 0, 9)), "bad_range");
    let far = |position, parent_position| Link { position, hash: "x".into(), parent: "y".into(), parent_position };
    for h in [far(i64::MAX, None), far(5, Some(i64::MIN))] {
        assert_eq!(code(completeness(ETH, 0, 9, &[h], &HashSet::new(), 0)), "bad_position");
    }
}
