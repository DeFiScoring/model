//! Translated from `test/domain/chains/recovery.test.mjs`: identity, outages,
//! partial backfills, changed history and lost evidence.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::*;
use dsi_chain::finality::Reference;
use dsi_chain::fleet::Fleet;
use dsi_chain::history::{Class, Event, Link};
use dsi_chain::profiles::{NETWORKS, Position};
use dsi_chain::recovery::{
    Claim, Identity, Joined, Part, Plan, Reach, Read, Revision, Standing, claim_support, confirm_network, indexer_revision, join_backfill, resume_plan,
};
use dsi_chain::replay::{Finality::*, Limits, Replay, Status};
use dsi_replay::prng::{Prng, for_all};
use serde_json::{Value, json};
use std::cell::Cell;
use std::collections::{BTreeMap, HashMap, HashSet};

fn b(position: i64, hash: &str) -> Reference {
    Reference { position, hash: hash.into() }
}
fn identity(chain_id: &str, blocks: &[(i64, &str)]) -> Identity {
    Identity { chain_id: chain_id.into(), blocks: blocks.iter().map(|(p, h)| b(*p, h)).collect() }
}

#[test]
fn a_shared_final_block_decides_and_not_the_label() {
    let recorded = identity("1", &[(10, "a"), (20, "b")]);
    let ask = |id: &str, blocks: &[(i64, &str)]| confirm_network(ETH, &recorded, &identity(id, blocks));
    let whole = ask("1", &[(20, "b"), (10, "a"), (30, "x")]).unwrap();
    assert_eq!((whole.state, whole.agree, whole.differ.len()), ("same", vec![10, 20], 0));
    let state = |id, blocks: &[(i64, &str)]| ask(id, blocks).unwrap().state;
    assert_eq!(state("1", &[(10, "a"), (20, "z")]), "other_history", "a copy that split off after block 10 keeps the ID");
    assert_eq!(state("1", &[(10, "a")]), "unproven", "an old shared block is also there on a copy that split off later");
    assert_eq!(
        (state("1", &[(20, "b")]), state("8453", &[(10, "a")]), state("1", &[]), state("1", &[(30, "x")])),
        ("same", "other_network", "unproven", "unproven")
    );
    assert_eq!(code(confirm_network("eip155:999", &recorded, &recorded)), "unsupported_network");
    assert_eq!(code(ask("", &[])), "chain_id_required");
    for bad in [(-1, "a"), (10, "")] {
        assert_eq!(code(ask("1", &[bad])), "bad_block");
        assert_eq!(code(confirm_network(ETH, &identity("1", &[bad]), &recorded)), "bad_block");
    }
    assert_eq!(code(confirm_network(ETH, &identity("", &[]), &recorded)), "chain_id_required");
    assert_eq!(code(confirm_network(ETH, &identity("1", &[(10, "a"), (10, "a")]), &recorded)), "block_listed_twice");
}

#[test]
fn an_outage_has_one_way_to_go_on_and_five_reasons_to_stop() {
    let reach = |oldest, head, f: &str, h: &str| {
        let some = |s: &str| Some(s).filter(|s| *s != "-").map(String::from);
        Reach { oldest, head, at_finalized: some(f), at_head: some(h) }
    };
    let plan = |r: &Reach, page| resume_plan(ETH, &b(100, "f"), &b(110, "h"), r, page);
    let go = |oldest, head, f, h| plan(&reach(oldest, head, f, h), 50).unwrap();
    assert_eq!(go(0, 1000, "f", "h"), Plan { state: "continue", read: Some((111, 1000)), pages: 18, orphan_after: None });
    for h in ["other", "-"] {
        assert_eq!(go(0, 1000, "f", h), Plan { state: "rewind", read: Some((101, 1000)), pages: 18, orphan_after: Some(100) });
    }
    assert_eq!(go(0, 105, "f", "-"), Plan { state: "rewind", read: Some((101, 105)), pages: 1, orphan_after: Some(100) });
    assert_eq!(go(0, 110, "f", "h"), Plan { state: "continue", read: None, pages: 0, orphan_after: None });
    let state = |oldest, head, f, h| go(oldest, head, f, h).state;
    assert_eq!((state(0, 1000, "x", "h"), state(500, 1000, "x", "h")), ("conflict", "conflict"), "a contradiction comes before every other reason");
    assert_eq!((state(0, 99, "-", "h"), state(101, 1000, "-", "h"), state(0, 1000, "-", "h")), ("provider_behind", "needs_archive", "unconfirmed"));
    assert_eq!((state(100, 1000, "f", "h"), state(0, 100, "f", "-"), state(100, 100, "f", "-")), ("continue", "rewind", "rewind"));
    assert_eq!(go(0, 100, "f", "-").read, None);
    let pages = |head| plan(&reach(0, head, "f", "h"), 101).unwrap().pages;
    assert_eq!((pages(211), pages(212)), (1, 2));
    assert_eq!(resume_plan(ETH, &b(100, "f"), &b(100, "f"), &reach(0, 100, "f", "f"), 1).unwrap().state, "continue", "everything we had was final");
    for (r, page, want) in [
        (reach(0, 1000, "f", "h"), 0, "page_required"),
        (reach(0, 1000, "f", "h"), -1, "page_required"),
        (reach(-1, 5, "f", "h"), 1, "bad_provider_range"),
        (reach(5, 4, "f", "h"), 1, "bad_provider_range"),
    ] {
        assert_eq!(code(plan(&r, page)), want);
    }
    for (f, h) in [(b(100, "f"), b(110, "")), (b(100, "f"), b(99, "h")), (b(-1, "f"), b(5, "h"))] {
        assert_eq!(code(resume_plan(ETH, &f, &h, &reach(0, 1000, "f", "h"), 1)), "bad_stored_state");
    }
}

fn chain(tag: &str, from: i64, to: i64, parent: &str) -> Vec<Link> {
    let hash = |p: i64| if p < from { parent.to_string() } else { format!("{tag}{p}") };
    (from..=to).map(|p| Link { position: p, hash: hash(p), parent: hash(p - 1), parent_position: None }).collect()
}
fn part(source: &str, headers: &[Link]) -> Part {
    Part { source: source.into(), headers: headers.to_vec(), bodies: headers.iter().map(|h| h.hash.clone()).collect() }
}
fn bodies(source: &str, headers: &[Link], bodies: &[&str]) -> Part {
    Part { bodies: bodies.iter().map(|b| (*b).to_string()).collect(), ..part(source, headers) }
}

#[test]
fn backfill_parts_join_and_nothing_behind_a_gap_is_usable() {
    let all = chain("a", 10, 29, "a9");
    let cut = |a: usize, b: usize| &all[a - 10..b - 9];
    let join = |parts: &[Part]| join_backfill(ETH, 10, 29, parts, 0).unwrap();
    let end = |j: &Joined| (j.state, j.usable_to);
    assert_eq!(end(&join(&[part("x", cut(20, 29)), part("y", cut(10, 21))])), ("complete", Some(29)), "any order, with an overlap");
    let gap = join(&[part("x", cut(10, 14)), part("y", cut(17, 29))]);
    assert_eq!(end(&gap), ("gap", Some(14)));
    assert_eq!(gap.ranges.unwrap(), [(Class::Complete, 10, 14), (Class::Missing, 15, 16), (Class::Complete, 17, 29)]);
    assert_eq!(join(&[part("x", cut(11, 29))]).usable_to, None, "the first block is missing");
    assert_eq!(join(&[bodies("x", &all, &[])]).usable_to, None);
    assert_eq!(join(&[bodies("x", &all, &["a10"]), bodies("y", &[], &["a11"])]).usable_to, Some(11), "headers and events can come from two sources");
    assert_eq!(end(&join_backfill(ETH, 10, 29, &[part("x", cut(15, 29))], 15).unwrap()), ("pruned", None));
    let other = join(&[part("x", &all), part("y", &chain("b", 25, 26, "a24"))]);
    assert_eq!((end(&other), other.ranges.is_none()), (("disputed", None), true));
    let own = |h: &str, s: &str| (h.to_string(), vec![s.to_string()]);
    assert_eq!(other.disputed, [(25, vec![own("a25", "x"), own("b25", "y")]), (26, vec![own("a26", "x"), own("b26", "y")])]);
    assert_eq!(join(&[part("x", &all), part("y", &[Link { parent: "z".into(), ..all[5].clone() }])]).state, "disputed", "one hash with two parents");
    assert_eq!(end(&join(&[part("x", cut(10, 19)), part("y", &chain("c", 20, 29, "c19"))])), ("broken_link", Some(19)));
    let slot = |p, below: i64| Link { position: p, hash: format!("s{p}"), parent: format!("s{below}"), parent_position: Some(below) };
    let slots = |hs: &[Link]| join_backfill(SOL, 10, 13, &[part("x", hs)], 0).unwrap().usable_to;
    assert_eq!((slots(&[slot(10, 9), slot(13, 10)]), slots(&[slot(10, 9)])), (Some(13), Some(10)), "a skipped slot needs the block that jumps over it");
    let mut late = chain("b", 25, 27, "a24");
    late.reverse();
    let d = join(&[part("x", &all), part("y", &late)]).disputed;
    assert_eq!(d.iter().map(|d| d.0).collect::<Vec<_>>(), [25, 26, 27], "in order of position, not of arrival");
    let before = [&[Link { position: 9, hash: "z9".into(), parent: "z8".into(), parent_position: None }], &all[..]].concat();
    assert_eq!(end(&join(&[part("x", &before)])), ("broken_link", None), "the first block does not follow from the one that we hold");
    assert_eq!(code(join_backfill(ETH, 10, 29, &[part("", &[])], 0)), "source_required");
    for bad in [Link { parent: String::new(), ..all[0].clone() }, Link { hash: String::new(), ..all[0].clone() }, Link { position: -1, ..all[0].clone() }] {
        assert_eq!(code(join_backfill(ETH, 10, 29, &[part("x", &[bad])], 0)), "bad_header");
    }
}

#[test]
fn an_indexer_that_changes_its_past() {
    let at = |p: i64, hash: &str, value: &str, log: i64| {
        Event::from_json(&json!({"position": p, "block_hash": hash, "tx_index": 0, "log_index": log, "value": value})).unwrap()
    };
    let row = |p, hash, value| at(p, hash, value, 0);
    let first = [row(1, "a1", "5"), row(2, "a2", "6"), row(3, "x3", "7")];
    let ours: BTreeMap<i64, String> = (1..=4).map(|p| (p, format!("a{p}"))).collect();
    let read = |indexed_to, rows: &[Event]| Read { indexed_to, rows: rows.to_vec() };
    let cmp = |rows: &[Event], to, finalized| indexer_revision(ETH, &read(3, &first), &read(to, rows), finalized, &["value"], &ours);
    let state = |rows: &[Event], to, finalized| cmp(rows, to, finalized).unwrap().state;
    let plus = |r: Event| [&first[..], &[r]].concat();
    assert_eq!(state(&first, 3, 2), "unchanged");
    let more = cmp(&plus(row(4, "a4", "1")), 4, 2).unwrap();
    assert_eq!((more.state, more.changes.len()), ("extended", 0), "new blocks are not corrections");
    assert_eq!(state(&first[..2], 2, 2), "went_back");
    let kinds = |r: &Revision| r.changes.iter().map(|c| (c.kind, c.block)).collect::<Vec<_>>();
    let fork = cmp(&[first[0].clone(), first[1].clone(), row(3, "a3", "8")], 3, 2).unwrap();
    assert_eq!((fork.state, kinds(&fork)), ("corrected", vec![("appeared", "canonical"), ("vanished", "orphaned")]));
    let silent = cmp(&[row(1, "a1", "9"), first[1].clone(), first[2].clone()], 3, 2).unwrap();
    assert_eq!((silent.state, silent.changes[0].kind, silent.changes[0].is_final), ("rewrote_final_history", "altered", true));
    assert_eq!(state(&first[1..], 3, 2), "rewrote_final_history", "a row of a final block vanished");
    assert_eq!(state(&plus(at(2, "a2", "1", 1)), 3, 2), "rewrote_final_history", "a late row for a final block: the first read was short");
    assert_eq!(state(&first[..2], 3, 3), "corrected", "taking out an orphaned row is a repair at any height");
    assert_eq!(state(&plus(row(3, "y3", "1")), 3, 2), "rewrote_final_history", "adding an orphaned row never is");
    assert_eq!(state(&[first[0].clone(), row(2, "a2", "9"), first[2].clone()], 3, 1), "corrected");
    let unknown = indexer_revision(ETH, &read(3, &first), &read(3, &first[..2]), 2, &["value"], &BTreeMap::new()).unwrap();
    assert_eq!(kinds(&unknown), [("vanished", "unknown")]);
    assert_eq!(code(cmp(&[first[0].clone(), first[0].clone()], 3, 2)), "row_repeated");
    assert_eq!(code(cmp(&[Event { network: Some(BASE.into()), ..first[0].clone() }], 3, 2)), "wrong_chain");
    let bare = Event::from_json(&json!({"position": 1, "block_hash": "a1", "tx_index": 0, "log_index": 0})).unwrap();
    assert_eq!(code(cmp(&[bare], 3, 2)), "field_missing");
    let args = |a, b, f, fields: &[&str]| indexer_revision(ETH, &read(a, &[]), &read(b, &[]), f, fields, &ours);
    assert_eq!(code(args(1, 1, 1, &[])), "fields_required");
    for (a, b, f) in [(-1, 1, 1), (1, -1, 1), (1, 1, -1)] {
        assert_eq!(code(args(a, b, f, &["value"])), "positions_required");
    }
}

fn claim(id: &str, evidence: &[(&str, &str)]) -> Claim {
    Claim { id: id.into(), evidence: evidence.iter().map(|(n, h)| ((*n).into(), (*h).into())).collect() }
}
fn lost(why: &str) -> Standing {
    Err(vec![why.into()])
}

#[test]
fn a_claim_is_withdrawn_with_its_block_and_comes_back_with_it() {
    let own = |r: &Replay, claims: &[Claim]| {
        let xs = claim_support(claims, |_, h| r.supports(h).map_err(String::from)).unwrap();
        xs.into_iter().map(|x| x.1).collect::<Vec<_>>()
    };
    let claims = [claim("one", &[(ETH, "a101")]), claim("two", &[(ETH, "a101"), (ETH, "a102")]), claim("none", &[])];
    let mut x = run(&cat(&[&line("a", 101, 2, "g100"), &[numbered("a102", 1)]]));
    assert_eq!(own(&x, &claims), [Ok(Observed), Ok(Observed), lost("no_evidence")]);
    feed(&mut x, &cat(&[&line("b", 102, 1, "a101"), &[numbered("b102", 2), fin(101, "a101")]])).unwrap();
    assert_eq!(own(&x, &claims)[..2], [Ok(Finalized), lost("orphaned")], "same height, other block");
    feed(&mut x, &[numbered("a102", 3)]).unwrap();
    assert_eq!(own(&x, &claims)[1], Ok(Observed));
    feed(&mut x, &[numbered("b102", 2)]).unwrap();
    assert_eq!(own(&x, &claims)[1], Ok(Observed), "an old head that comes late changes nothing");
    let no = |_: &str, _: &str| Err("x".to_string());
    assert_eq!(code(claim_support(&[claims[0].clone(), claims[0].clone()], no)), "claim_listed_twice");
    for e in [(ETH, ""), ("", "a")] {
        assert_eq!(code(claim_support(&[claim("x", &[e])], no)), "bad_evidence");
    }
}

#[test]
fn no_orphaned_observation_ever_supports_a_claim() {
    let nets: Vec<_> = NETWORKS.iter().filter(|n| !n.by_work()).collect();
    let [current, withdrawn, halted] = [0; 3].map(Cell::new);
    let count = |c: &Cell<u32>| c.set(c.get() + 1);
    let generate = |r: &mut Prng| {
        let net = *r.pick(&nets);
        let slots = net.position == Position::Slot;
        let (mut tips, mut msgs, mut up) = (vec![("g100".to_string(), 100)], vec![], HashMap::new());
        for i in 0..r.int(4, 16).unwrap() {
            let from = tips.len().saturating_sub(5);
            let (parent, below) = r.pick(&tips[from..]).clone();
            let (hash, position) = (format!("h{i}"), below + if slots { r.int(1, 3).unwrap() } else { 1 });
            tips.push((hash.clone(), position));
            up.insert(hash.clone(), parent.clone());
            msgs.push(with(h_on(net.id, &hash, position, &parent), json!({"parent_position": below})));
            msgs.push(l_on(net.id, &hash, &[("acct", 1)]));
            if r.chance(0.6) {
                msgs.push(with(head_on(net.id, &hash), json!({"seq": i})));
            }
            if r.chance(0.15) {
                msgs.push(fin_on(net.id, position, &hash));
            }
        }
        if r.chance(0.5) {
            r.shuffle(&mut msgs);
        }
        let cut = usize::try_from(r.int(0, i64::try_from(msgs.len()).unwrap()).unwrap()).unwrap();
        let picks: Vec<[String; 2]> = (0..6).map(|_| [r.pick(&tips[1..]).0.clone(), r.pick(&tips[1..]).0.clone()]).collect();
        (net.id, msgs, cut, picks, up)
    };
    for_all(46, 4000, generate, |(net, msgs, cut, picks, up)| {
        let mut x = replay(net, 50);
        msgs[..*cut].iter().for_each(|m| drop(x.apply_json(m)));
        let c = x.checkpoint();
        x = Replay::restore(&c.text, &c.digest, net, 100_000).unwrap();
        msgs[*cut..].iter().chain(&msgs[..3]).for_each(|m| drop(x.apply_json(m)));
        // The other way to know the canonical chain: walk back from the newest announced head, or from the newest final block if that is on another branch.
        let of = |op: &str, key: &str| msgs.iter().filter(|m| m["op"] == op).max_by_key(|m| m[key].as_i64()).map(|m| m["hash"].as_str().unwrap());
        let path = |from: &str| {
            let (mut s, mut at) = (HashSet::from([from.to_string()]), from.to_string());
            while let Some(p) = up.get(&at) {
                s.insert(p.clone());
                at = p.clone();
            }
            s
        };
        let top = of("finalized", "position").unwrap_or("g100");
        let chain = of("head", "seq").map(path).filter(|p| p.contains(top)).unwrap_or_else(|| path(top));
        let final_blocks = path(top);
        if matches!(x.status(), Status::Halted(_)) {
            count(&halted);
        }
        let claims: Vec<Claim> = picks.iter().enumerate().map(|(i, [a, b])| claim(&i.to_string(), &[(net, a), (net, b)])).collect();
        for ((_, s), pair) in claim_support(&claims, |_, h| x.supports(h).map_err(String::from)).unwrap().into_iter().zip(picks) {
            match s {
                Err(_) => count(&withdrawn),
                Ok(f) => {
                    count(&current);
                    same(pair.iter().all(|h| chain.contains(h)), true)?;
                    same(f == Finalized && !pair.iter().all(|h| final_blocks.contains(h)), false)?;
                }
            }
        }
        Ok(())
    });
    assert!(current.get() > 1000 && withdrawn.get() > 1000 && halted.get() > 50, "{current:?} {withdrawn:?} {halted:?}");
}

#[test]
fn a_layer_two_claim_falls_with_its_parent_block_also_after_a_restart() {
    let limits = Limits { max_rewind: 5, max_records: 1000 };
    let mut f = Fleet::new([ETH, BASE, SOL].map(|n| (n.to_string(), start(), limits))).unwrap();
    let origin: Value = json!({"network": BASE, "op": "origin", "block_hash": "b101", "origin": {"position": 101, "hash": "e101"}});
    let first = [&line("e", 101, 1, "g100")[..], &[head("e101")], &line_on(BASE, "b", 101, 1, "g100", 1), &[head_on(BASE, "b101"), origin]].concat();
    let sol = [slot("s103", 103, "g100", 100), l_on(SOL, "s103", &[("acct", 1)]), head_on(SOL, "s103")];
    first.iter().chain(&sol).for_each(|m| f.apply(m).unwrap());
    let claims = [claim("l2", &[(BASE, "b101")]), claim("both", &[(BASE, "b101"), (SOL, "s103")]), claim("sol", &[(SOL, "s103")])];
    let now = |f: &Fleet| claim_support(&claims, |n, h| f.supports(n, h).unwrap()).unwrap().into_iter().map(|x| x.1).collect::<Vec<_>>();
    assert_eq!(now(&f), [Ok(Observed), Ok(Observed), Ok(Observed)]);
    let (saved, expected) = f.checkpoint().unwrap();
    f = Fleet::restore(&saved, &expected, 1000).unwrap();
    line("x", 101, 1, "g100").iter().chain(&[head("x101")]).for_each(|m| f.apply(m).unwrap());
    assert_eq!(now(&f), [lost("parent_orphaned"), lost("parent_orphaned"), Ok(Observed)]);
}
