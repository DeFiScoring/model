//! Translated from `test/domain/chains/replay.test.mjs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::*;
use dsi_chain::message::MAX_WORK;
use dsi_chain::replay::{Finality::*, Incident, Limits, Missing, Replay, SlotClass, Status, Through, classify_slots};
use dsi_replay::prng::{Prng, for_all};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap};

fn acct(r: &Replay) -> String {
    r.projection(Through::Head).unwrap().balance("acct").map_or("none".into(), ToString::to_string)
}
fn reason(r: &Replay) -> &'static str {
    match r.status() {
        Status::Halted(h) => h.reason(),
        s => panic!("{s:?}"),
    }
}
fn ok(r: &Replay) -> bool {
    matches!(r.status(), Status::Ok { .. })
}
fn tip(r: &Replay, t: Through) -> (i64, String) {
    r.projection(t).unwrap().tip
}
fn at(p: i64, h: &str) -> (i64, String) {
    (p, h.to_string())
}

#[test]
fn one_message_cannot_overrun_the_record_limit() {
    let mut r = Replay::new(ETH, start(), Limits { max_rewind: 4, max_records: 3 }).unwrap();
    let before = r.checkpoint();
    assert_eq!(r.apply_json(&l("a101", &[("x", 1), ("x", 2)])).unwrap_err().code, "capacity_reached");
    assert_eq!(r.checkpoint(), before);
    r.apply_json(&head("a101")).unwrap();
    let at_two = r.checkpoint();
    assert_eq!(r.apply_json(&h("a103", 103, "a102")).unwrap_err().code, "capacity_reached");
    assert_eq!(r.checkpoint(), at_two);
    r.apply_json(&h("a101", 101, "g100")).unwrap();
    r.apply_json(&head("a102")).unwrap();
    let full = r.checkpoint();
    assert_eq!(Replay::restore(&full.text, &full.digest, ETH, 3).unwrap().checkpoint(), full);
    assert_eq!(Replay::restore(&full.text, &full.digest, ETH, 2).unwrap_err().code, "capacity_reached");
}

#[test]
fn a_fork_rewinds_to_the_common_ancestor_and_keeps_the_orphans() {
    let r = run(&cat(&[&line("a", 101, 5, "g100"), &[head("a105")], &line_on(ETH, "b", 104, 3, "a103", 10), &[head("b106")]]));
    assert!(ok(&r));
    assert_eq!(acct(&r), "33"); // a101-a103 at 1, b104-b106 at 10
    assert_eq!(r.snapshot().orphans, ["a104", "a105"]);
    assert_eq!((r.supports("a104"), r.supports("b104")), (Err("orphaned"), Ok(Observed)));
    let names = |xs: &[&str]| xs.iter().map(|s| (*s).to_string()).collect();
    let want = Incident::Reorg { ancestor: 103, orphaned: names(&["a104", "a105"]), replaced_by: names(&["b104", "b105", "b106"]) };
    assert_eq!(r.snapshot().incidents, [want]);
}

#[test]
fn a_branch_that_becomes_canonical_again_is_no_longer_orphaned() {
    let r = run(&cat(&[&line("a", 101, 2, "g100"), &[head("a102")], &line("b", 102, 1, "a101"), &[head("b102"), head("a102")]]));
    assert_eq!(r.snapshot().orphans, ["b102"]);
    assert_eq!(r.supports("a102"), Ok(Observed));
}

#[test]
fn finalized_history_cannot_be_rewound() {
    let mut r = run(&cat(&[&line("a", 101, 5, "g100"), &[head("a105"), fin(103, "a103")], &line("b", 103, 4, "a102"), &[head("b106")]]));
    assert_eq!(reason(&r), "finalized_conflict");
    assert!(r.projection(Through::Head).is_err());
    assert_eq!(r.supports("a101"), Err("projection_halted"));
    let before = r.checkpoint();
    feed(&mut r, &[head("a105"), json!(null)]).unwrap();
    assert_eq!((reason(&r), r.checkpoint()), ("finalized_conflict", before), "a halt has no automatic way out");
    let edge = run(&cat(&[&line("a", 101, 5, "g100"), &[head("a105"), fin(103, "a103")], &line("b", 104, 1, "a103"), &[head("b104")]]));
    assert!(ok(&edge), "a rewind that stops exactly at the final block is allowed");
}

#[test]
fn two_final_hashes_at_one_height_halt() {
    for marks in [[(103, "a103"), (103, "x103")], [(103, "a103"), (102, "x102")], [(102, "a103"), (102, "a103")]] {
        let marks = marks.map(|(p, h)| fin(p, h));
        assert_eq!(reason(&run(&cat(&[&line("a", 101, 3, "g100"), &[head("a103")], &marks]))), "finalized_disagreement");
    }
}

#[test]
fn a_finality_mark_moves_the_path_and_waits_for_its_header() {
    let r = run(&cat(&[&line("a", 101, 3, "g100"), &[head("a103")], &line("b", 102, 1, "a101"), &[fin(102, "b102")]]));
    assert_eq!((r.canonical_at(102), r.finalized()), (Some("b102"), (102, "b102")));
    let mut w = run(&cat(&[&line("a", 101, 1, "g100"), &[head("a101"), fin(102, "a102")]]));
    assert_eq!(w.status(), Status::Gap { missing: Missing::Header("a102".into()), served_to: 101 });
    feed(&mut w, &line("a", 102, 1, "a101")).unwrap();
    assert_eq!((w.finalized().0, ok(&w)), (102, true));
}

#[test]
fn a_missing_header_or_log_set_is_a_gap_and_never_an_empty_block() {
    let all = cat(&[&line("a", 101, 4, "g100"), &[head("a104")]]);
    let lacks = |op: &str, key: &str, hash: &str| run(&all.iter().filter(|m| !(m["op"] == op && m[key] == hash)).cloned().collect::<Vec<_>>());
    assert_eq!(lacks("header", "hash", "a102").status(), Status::Gap { missing: Missing::Header("a102".into()), served_to: 100 });
    let r = lacks("logs", "block_hash", "a103");
    assert_eq!(r.status(), Status::Gap { missing: Missing::Logs("a103".into()), served_to: 103 });
    assert_eq!((acct(&r).as_str(), r.projection(Through::Head).unwrap().complete, r.supports("a103")), ("2", false, Err("logs_incomplete")));
    let one = [h("a101", 101, "g100"), head("a101")];
    let short = with(l("a101", &[("acct", 1), ("acct", 1)]), json!({"total": 3}));
    let mut holed = l("a101", &[("acct", 1), ("acct", 1)]);
    holed["items"][1]["ordinal"] = 2.into();
    let mut twice = l("a101", &[("acct", 1), ("acct", 1)]);
    twice["items"][1]["ordinal"] = 0.into();
    for (bad, declared) in [(short, 3), (holed, 2), (twice, 2)] {
        let r = run(&cat(&[&one, &[bad]]));
        assert!(matches!(r.status(), Status::Gap { missing: Missing::Logs(_), .. }));
        assert_eq!(r.snapshot().incidents, [Incident::IncompleteLogs { block: "a101".into(), got: 2, declared }]);
    }
}

#[test]
fn a_log_stream_without_headers_supports_nothing() {
    let r = run(&[l("a101", &[("acct", 1)]), l("a102", &[("acct", 1)])]);
    assert_eq!((r.supports("a101"), r.supports("zz")), (Err("stream_only_no_header"), Err("unknown_block")));
    assert!(r.projection(Through::Head).unwrap().balances.is_empty());
}

#[test]
fn replayed_messages_add_nothing_and_a_different_log_set_halts() {
    let tape = cat(&[&line("a", 101, 3, "g100"), &[head("a103")]]);
    let digest = |t: &[Value]| run(t).projection(Through::Head).unwrap().digest;
    assert_eq!(digest(&cat(&[&tape, &tape, &tape])), digest(&tape));
    for other in [l("a102", &[("acct", 2)]), l("a102", &[("other", 1)]), l("a102", &[]), l("a102", &[("acct", 1), ("acct", 1)])] {
        assert_eq!(reason(&run(&cat(&[&tape, &[other]]))), "log_set_disagreement");
    }
}

#[test]
fn the_rewind_limit_is_inclusive_and_a_branch_below_the_start_is_unknown() {
    let tape = cat(&[&line("a", 101, 10, "g100"), &[head("a110")], &line("b", 103, 9, "a102"), &[head("b111")]]); // orphans 8
    assert!(ok(&run_with(&tape, 8)));
    assert_eq!(run_with(&tape, 7).status().to_value(), json!({"state": "halted", "reason": "rewind_too_deep", "depth": 8, "max_rewind": 7, "ancestor": 102}));
    assert_eq!(run(&[h("x101", 101, "other100"), head("x101")]).status().to_value(), json!({"state": "halted", "reason": "unknown_ancestor", "position": 101}));
    let two = cat(&[&line("a", 101, 2, "g100"), &[head("a102")], &line("b", 102, 1, "a101"), &[head("b102")]]);
    assert_eq!(reason(&run_with(&two, 0)), "rewind_too_deep", "a limit of zero is allowed");
}

#[test]
fn malformed_or_foreign_messages_are_refused_and_leave_nothing() {
    let known = [h("a101", 101, "g100"), l("a101", &[("acct", 1)])];
    let slotless = |p: Value| with(h_on(SOL, "s", 101, "p"), json!({"parent_position": p}));
    let item = |i: Value| with(l("q", &[]), json!({"total": 1, "items": [i]}));
    for (m, want) in [
        (with(h("a102", 102, "a101"), json!({"network": "eip155:10"})), "wrong_chain"),
        (json!(null), "wrong_chain"),
        (h("a101", 101, "zzz"), "header_contradiction"),
        (h("a101", 102, "g100"), "header_contradiction"),
        (h("g100", 101, "zzz"), "header_contradiction"),
        (with(h("b101", 101, "g100"), json!({"parent_position": 99})), "height_not_contiguous"),
        (with(h("b101", 101, "g100"), json!({"parent_position": null})), "height_not_contiguous"),
        (h("a105", 105, "g100"), "parent_position_mismatch"),
        (h("a105", 105, "a101"), "parent_position_mismatch"),
        (h("own", 101, "own"), "parent_position_mismatch"),
        (json!({"network": ETH, "op": "mempool"}), "unknown_message"),
        (json!({"network": ETH}), "unknown_message"),
        (with(head("a101"), json!({"seq": 1.5})), "bad_head_seq"),
        (with(head("a101"), json!({"seq": -1})), "bad_head_seq"),
        (with(head("a101"), json!({"seq": null})), "bad_head_seq"),
        (without(h("b", 101, "g100"), "position"), "bad_position"),
        (with(h("b", 101, "g100"), json!({"position": 9_007_199_254_740_992_i64})), "bad_position"),
        (with(fin(1, "a"), json!({"position": "1"})), "bad_position"),
        (h("", 101, "g100"), "bad_hash"),
        (h("b", 101, ""), "bad_hash"),
        (with(head("a"), json!({"hash": 5})), "bad_hash"),
        (with(h("b", 101, "g100"), json!({"work": "0x10"})), "work_required"),
        (item(json!({"ordinal": 0, "account": "x", "delta": 5})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": "x", "delta": "1.5"})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": "x", "delta": "007"})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": "x", "delta": "-0"})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": "x", "delta": "+1"})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": "x", "delta": ""})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": "x", "delta": "1", "memo": "?"})), "bad_logs"),
        (item(json!({"ordinal": 0, "account": 5, "delta": "1"})), "bad_logs"),
        (with(l("q", &[]), json!({"items": null})), "bad_logs"),
        (with(l("q", &[]), json!({"total": "0"})), "bad_logs"),
    ] {
        let mut r = run(&known);
        let before = r.checkpoint();
        assert_eq!(code(r.apply_json(&m)), want, "{m}");
        assert_eq!((r.checkpoint(), r.records()), (before, run(&known).records()), "{m}");
    }
    for p in [json!(101), json!(102), json!(1.5), json!(null)] {
        assert_eq!(code(replay(SOL, 0).apply_json(&slotless(p))), "slot_parent_required");
    }
    assert_eq!(code(replay(SOL, 0).apply_json(&h_on(SOL, "s", 101, "p"))), "slot_parent_required");
    replay(SOL, 0).apply_json(&slotless(json!(99))).unwrap();
    let limits = Limits { max_rewind: 1, max_records: 10 };
    assert_eq!(code(Replay::new("eip155:999999", start(), limits)), "unsupported_network");
    assert_eq!(code(Replay::new(ETH, dsi_chain::replay::Start { hash: String::new(), ..start() }, limits)), "bad_start");
    let heavy = dsi_chain::replay::Start { total_work: Some(1 << 126), ..start() };
    assert_eq!(code(Replay::new(BTC, heavy, limits)), "bad_start");
}

#[test]
fn a_repeat_that_states_something_else_is_refused() {
    let mut s = replay(SOL, 5);
    feed(&mut s, &[slot("s103", 103, "g100", 100)]).unwrap();
    assert_eq!(code(s.apply_json(&slot("s103", 103, "g100", 99))), "header_contradiction");
    let mut b = replay(BTC, 5);
    feed(&mut b, &[work("b1", 101, "g100", 5)]).unwrap();
    assert_eq!(code(b.apply_json(&work("b1", 101, "g100", 6))), "header_contradiction");
    b.apply_json(&work("b1", 101, "g100", 5)).unwrap();
    assert_eq!(b.snapshot().stats.duplicates, 1);
}

#[test]
fn most_work_wins_ties_keep_the_first_seen_and_nothing_is_final() {
    let mut r = replay(BTC, 10);
    feed(&mut r, &[work("a1", 101, "g100", 10), work("a2", 102, "a1", 10), work("a3", 103, "a2", 10)]).unwrap();
    for (m, p, want) in [(work("b1", 101, "g100", 15), 101, "a1"), (work("b2", 102, "b1", 15), 102, "a2"), (work("b3", 103, "b2", 1), 103, "b3")] {
        r.apply_json(&m).unwrap();
        assert_eq!(r.canonical_at(p), Some(want));
    }
    let mut s = replay(BTC, 10);
    feed(&mut s, &[work("a1", 101, "g100", 10), work("a2", 102, "a1", 10), work("b1", 101, "g100", 25)]).unwrap();
    assert_eq!((s.canonical_at(101), s.canonical_at(102)), (Some("b1"), None), "shorter but heavier");
    assert_eq!(code(s.apply_json(&fin_on(BTC, 101, "b1"))), "no_protocol_finality");
    assert_eq!(code(s.apply_json(&head_on(BTC, "b1"))), "head_is_selected_by_work");
    for w in [json!("0"), json!(0), json!(-1), json!("01"), json!("1e3"), json!(null), json!((MAX_WORK + 1).to_string())] {
        assert_eq!(code(s.apply_json(&with(work("c1", 101, "g100", 1), json!({"work": w})))), "work_required", "{w}");
    }
    assert_eq!(code(s.apply_json(&h_on(BTC, "c1", 101, "g100"))), "work_required");
    feed(&mut s, &[with(work("c1", 101, "g100", 1), json!({"work": MAX_WORK.to_string()}))]).unwrap();
    assert_eq!(s.canonical_at(101), Some("c1"));
    let mut late = replay(BTC, 9);
    feed(&mut late, &[work("c4", 104, "c3", 1), work("c3", 103, "c2", 1), work("c2", 102, "c1", 1), work("c1", 101, "g100", 1)]).unwrap();
    assert_eq!(late.canonical_at(104), Some("c4"), "headers that arrive child first are weighed once linked");
}

#[test]
fn when_waiting_branches_link_at_once_the_first_learned_wins_a_tie() {
    let block = |name: &str| match name {
        "x" => work("x", 101, "g100", 1),
        "y" => work("y", 102, "x", 1),
        "z" => work("z", 103, "y", 1),
        "w" => work("w", 102, "x", 2), // z and w both end with a total of 3
        _ => work("v", 103, "w", 1),
    };
    for (order, want) in [("zywx", "z"), ("wzyx", "w"), ("yzwx", "z"), ("xwyz", "w"), ("wyzvx", "v")] {
        let mut r = replay(BTC, 9);
        order.chars().for_each(|c| r.apply_json(&block(&c.to_string())).unwrap());
        assert_eq!(r.head().1, want, "{order}");
    }
}

#[test]
fn skipped_slots_are_proven_by_parent_links() {
    let mut r = replay(SOL, 10);
    feed(&mut r, &[slot("s101", 101, "g100", 100), slot("s104", 104, "s101", 101), head_on(SOL, "s104")]).unwrap();
    assert_eq!((r.canonical_at(104), r.canonical_at(102)), (Some("s104"), None));
    use SlotClass::*;
    let classes = |b: &[(i64, i64)], from, to| classify_slots(b, from, to).unwrap().into_iter().map(|x| x.1).collect::<Vec<_>>();
    assert_eq!(classes(&[(101, 100), (104, 101), (107, 106)], 101, 108), [Block, Skipped, Skipped, Block, Unknown, Gap, Block, Unknown]);
    assert_eq!(classes(&[(101, 99), (105, 103)], 100, 103), [Skipped, Block, Unknown, Gap]);
    assert_eq!(classes(&[(103, 100)], 100, 102), [Gap, Skipped, Skipped]);
    assert_eq!(code(classify_slots(&[], 5, 4)), "bad_range");
    assert_eq!(code(classify_slots(&[], 0, 1 << 40)), "bad_range");
}

/// Separate way to the same answer: walk parents from the head over the raw tape and add up.
fn oracle(tape: &[Value], head: &str) -> BTreeMap<String, String> {
    let find = |op: &str, key: &str, hash: &str| tape.iter().find(|m| m["op"] == op && m[key] == hash).unwrap();
    let (mut sums, mut at) = (BTreeMap::<String, i64>::new(), head.to_string());
    while at != "g100" {
        for x in find("logs", "block_hash", &at)["items"].as_array().unwrap() {
            *sums.entry(x["account"].as_str().unwrap().into()).or_default() += x["delta"].as_str().unwrap().parse::<i64>().unwrap();
        }
        at = find("header", "hash", &at)["parent"].as_str().unwrap().into();
    }
    sums.into_iter().map(|(k, v)| (k, v.to_string())).collect()
}
fn balances(r: &Replay) -> BTreeMap<String, String> {
    r.projection(Through::Head).unwrap().balances.into_iter().map(|(a, b)| (a, b.to_string())).collect()
}
/// Random blocks: hash, position, parent.
fn tree(r: &mut Prng, n: i64, extend: f64) -> Vec<(String, i64, String)> {
    let mut blocks = vec![("g100".to_string(), 100, String::new())];
    for i in 0..n {
        let parent = if r.chance(extend) { blocks[blocks.len() - 1].clone() } else { r.pick(&blocks).clone() };
        blocks.push((format!("h{i}"), parent.1 + 1, parent.0));
    }
    blocks.remove(0);
    blocks
}
fn messages(r: &mut Prng, blocks: &[(String, i64, String)]) -> Vec<Value> {
    let mut out = vec![];
    for (hash, position, parent) in blocks {
        let deltas: Vec<(&str, i64)> = (0..r.int(0, 3).unwrap()).map(|_| (*r.pick(&["x", "y", "z"]), r.int(-5, 5).unwrap())).collect();
        out.extend([h(hash, *position, parent), l(hash, &deltas)]);
    }
    out
}

#[test]
fn any_arrival_order_gives_the_balances_of_the_final_branch() {
    let generate = |r: &mut Prng| {
        let n = r.int(1, 25).unwrap();
        let blocks = tree(r, n, 0.75);
        let mut tape = messages(r, &blocks);
        for _ in 0..r.int(0, 3).unwrap() {
            tape.push(head(&r.pick(&blocks).0));
        }
        let again = [r.pick(&tape).clone(), r.pick(&tape).clone()];
        tape.extend(again);
        r.shuffle(&mut tape);
        let last = r.pick(&blocks).0.clone();
        tape.push(head(&last));
        (tape, last)
    };
    for_all(21, 400, generate, |(tape, last)| {
        let r = run(tape);
        same((ok(&r), balances(&r)), (true, oracle(tape, last)))?;
        tape.iter().filter(|m| m["op"] == "header").try_for_each(|m| {
            let hash = m["hash"].as_str().unwrap();
            same(r.supports(hash).is_ok(), r.canonical_at(m["position"].as_i64().unwrap()) == Some(hash))
        })
    });
}

#[test]
fn a_tape_that_lacks_one_message_is_never_complete() {
    let tape = cat(&[&line("a", 101, 8, "g100"), &[head("a108")]]);
    for i in 0..tape.len() - 1 {
        let mut t = tape.clone();
        t.remove(i);
        let r = run(&t);
        assert!(matches!(r.status(), Status::Gap { .. }) && !r.projection(Through::Head).unwrap().complete, "message {i}");
    }
}

#[test]
fn a_replacement_at_the_same_height_is_a_reorg_and_a_conflict_once_final() {
    let base = [h("a101", 101, "g100"), h("a102", 102, "a101"), h("b102", 102, "a101"), head("a102")];
    let r = run(&cat(&[&base, &[head("b102")]]));
    assert_eq!(r.canonical_at(102), Some("b102"));
    assert_eq!(reason(&run(&cat(&[&base, &[fin(102, "a102"), head("b102")]]))), "finalized_conflict");
}

#[test]
fn a_repeated_tape_with_an_old_head_and_a_mark_changes_nothing() {
    let tape = cat(&[&line("a", 101, 5, "g100"), &[head("a102"), head("a105"), fin(103, "a103")]]);
    let more = run(&cat(&[&tape, &tape, &[head("a102")]]));
    assert!(ok(&more) && more.snapshot().orphans.is_empty());
    let digest = |r: &Replay| r.projection(Through::Head).unwrap().digest;
    assert_eq!(digest(&more), digest(&run(&tape)));
    let fork = cat(&[&line("a", 101, 5, "g100"), &[head("a105")], &line("b", 104, 3, "a103"), &[head("b106"), fin(105, "b105")]]);
    let twice = run(&cat(&[&fork, &fork]));
    assert!(ok(&twice) && digest(&twice) == digest(&run(&fork)));
}

#[test]
fn a_head_that_moves_back_removes_blocks_without_calling_them_orphans() {
    let r = run(&cat(&[&line("a", 101, 5, "g100"), &[head("a105"), head("a103")]]));
    assert_eq!((acct(&r).as_str(), r.snapshot().orphans.len(), r.supports("a104")), ("3", 0, Err("not_linked_to_canonical_chain")));
    assert_eq!(r.snapshot().incidents, [Incident::HeadMovedBack { to: 103, removed: vec!["a104".into(), "a105".into()] }]);
}

#[test]
fn numbered_heads_make_the_whole_tape_order_free() {
    let generate = |r: &mut Prng| {
        let n = r.int(2, 15).unwrap();
        let blocks = tree(r, n, 0.0);
        let mut tape = messages(r, &blocks);
        let heads: Vec<Value> = (0..4).map(|seq| numbered(&r.pick(&blocks).0, seq)).collect();
        tape.extend([&heads[..], &heads[..]].concat());
        r.shuffle(&mut tape);
        (tape, heads[3]["hash"].as_str().unwrap().to_string())
    };
    for_all(23, 300, generate, |(tape, last)| {
        let r = run(tape);
        same((ok(&r), r.head().1, balances(&r)), (true, last, oracle(tape, last)))
    });
}

#[test]
fn an_unresolved_head_or_mark_withdraws_support_above_finality() {
    let up = [head("a105"), fin(102, "a102"), h("b105", 105, "b104"), h("b106", 106, "b105"), head("b106")];
    let gap = run(&cat(&[&line("a", 101, 5, "g100"), &up]));
    assert_eq!(gap.status(), Status::Gap { missing: Missing::Header("b104".into()), served_to: 105 });
    assert_eq!((gap.supports("a105"), gap.supports("a102")), (Err("canonical_head_unresolved"), Ok(Finalized)));
    let mark = run(&cat(&[&line("a", 101, 4, "g100"), &[head("a104"), fin(101, "a101"), fin(103, "x103")]]));
    assert_eq!((mark.supports("a103"), mark.supports("a101")), (Err("finality_unresolved"), Ok(Finalized)));
    let p = mark.projection(Through::Head).unwrap();
    assert_eq!((p.tip.0, p.complete), (101, false));
}

#[test]
fn contiguity_is_checked_in_both_arrival_orders() {
    let (c, p) = (h("c", 105, "p"), h("p", 101, "g100"));
    for t in [[&c, &p], [&p, &c], [&c, &h("d", 103, "p")]] {
        let mut r = replay(ETH, 5);
        r.apply_json(t[0]).unwrap();
        assert_eq!(code(r.apply_json(t[1])), "parent_position_mismatch");
    }
    let mut b = replay(BTC, 5);
    assert_eq!(code(b.apply_json(&h_on(BTC, "b1", 101, "g100"))), "work_required");
    feed(&mut b, &[work("b1", 101, "g100", 5), work("b2", 102, "b1", 5)]).unwrap();
    assert_eq!(b.canonical_at(102), Some("b2"), "a refused header leaves nothing behind");
    let s = run(&cat(&[&[l("g100", &[("acct", 7)])], &line("a", 101, 1, "g100"), &[head("a101")]]));
    assert_eq!((ok(&s), acct(&s).as_str()), (true, "1"), "the start state already contains its logs");
    assert_eq!(run(&[with(h("a101", 101, "g100"), json!({"parent_position": 100})), head("a101")]).canonical_at(101), Some("a101"));
}

#[test]
fn numbered_heads_and_marks_in_any_order_end_at_the_same_place() {
    let (extends, ruled_out) = (std::cell::Cell::new(0), std::cell::Cell::new(0));
    let up = |by: &HashMap<String, (i64, String)>, from: &str| {
        let (mut path, mut at) = (vec![], from.to_string());
        while at != "g100" {
            path.push(at.clone());
            at = by[&at].1.clone();
        }
        path
    };
    let generate = |r: &mut Prng| {
        let n = r.int(3, 14).unwrap();
        let blocks = tree(r, n, 0.7);
        let by: HashMap<String, (i64, String)> = blocks.iter().map(|(h, p, q)| (h.clone(), (*p, q.clone()))).collect();
        let mut tape = messages(r, &blocks);
        let last_final = r.pick(&blocks).0.clone();
        let mark = |hash: &String| fin(by[hash].0, hash);
        let marks: Vec<Value> = up(&by, &last_final).iter().filter(|_| r.chance(0.5)).map(mark).collect();
        let heads = [0, 1].map(|seq| numbered(&r.pick(&blocks).0, seq));
        let name = |m: &Value| m["hash"].as_str().unwrap().to_string();
        let last = name(&heads[1]);
        let on = up(&by, &last).contains(&last_final);
        let clash = heads.iter().any(|h| !up(&by, &name(h)).contains(&last_final) && !up(&by, &last_final).contains(&name(h)));
        tape.extend(marks);
        tape.extend([mark(&last_final), r.pick(&heads).clone(), r.pick(&tape).clone()]);
        tape.extend(heads);
        r.shuffle(&mut tape);
        (tape, if on { last } else { last_final }, on, clash)
    };
    for_all(24, 1500, generate, |(tape, end, on, clash)| {
        let r = run(tape);
        if let Status::Halted(h) = r.status() {
            // Only a head that contradicts finality may halt it.
            return same((*clash, h.reason()), (true, "finalized_conflict"));
        }
        let seen = if *on { &extends } else { &ruled_out };
        seen.set(seen.get() + 1);
        same((ok(&r), r.head().1, balances(&r)), (true, end, oracle(tape, end)))
    });
    assert!(extends.get() > 200 && ruled_out.get() > 100, "{extends:?} {ruled_out:?}");
}

#[test]
fn a_mark_keeps_a_newer_head_that_is_still_unresolved() {
    let mut r = run(&cat(&[&line("a", 101, 3, "g100"), &[numbered("a105", 1), fin(103, "a103")]]));
    assert!(matches!(r.status(), Status::Gap { .. }));
    feed(&mut r, &line("a", 104, 2, "a103")).unwrap();
    assert_eq!((ok(&r), r.head().0), (true, 105));
}

#[test]
fn an_unresolved_head_does_not_hide_disputed_blocks() {
    let mut r = run(&cat(&[&line("b", 101, 2, "g100"), &[head("b102"), fin(102, "a102")]]));
    for _ in 0..2 {
        let p = r.projection(Through::Head).unwrap();
        assert_eq!((p.tip.0, p.balances.len()), (100, 0));
        assert!(matches!(r.status(), Status::Gap { served_to: 100, .. }));
        r.apply_json(&head("c105")).unwrap();
    }
    let above = run(&cat(&[&line("a", 101, 1, "g100"), &[head("a101"), fin(103, "x103")]]));
    assert_eq!(above.supports("a101"), Err("finality_unresolved"));
}

#[test]
fn a_repeated_head_that_finality_ruled_out_is_ignored_and_a_new_one_halts() {
    let (a, b) = (line("a", 101, 2, "g100"), line("b", 101, 2, "g100"));
    assert!(ok(&run(&cat(&[&a, &[head("b102"), head("a102"), fin(102, "a102"), head("b102")], &b]))));
    assert_eq!(reason(&run(&cat(&[&a, &[head("a102"), fin(102, "a102"), head("b102")], &b]))), "finalized_conflict");
    let mut r = run(&cat(&[&a, &[numbered("a101", 3)]]));
    assert_eq!(code(r.apply_json(&numbered("a102", 3))), "head_seq_conflict");
    feed(&mut r, &[numbered("a101", 4), numbered("a101", 4)]).unwrap();
    let base = cat(&[&line("a", 101, 5, "g100"), &line("b", 103, 2, "a102")]);
    let r = run(&cat(&[&base, &[head("b104"), head("a105"), fin(103, "a103"), head("b104")]]));
    assert_eq!((ok(&r), r.head()), (true, (105, "a105")), "it moves nothing, without a number");
    let q = run(&cat(&[&base, &[numbered("b104", 5), fin(103, "a103"), numbered("b104", 5)]]));
    assert_eq!((ok(&q), q.head()), (true, (103, "a103")), "nor with one");
    let early = run(&cat(&[&line("a", 101, 5, "g100"), &[head("a105"), head("b104"), fin(103, "a103")], &line("b", 103, 2, "a102")]));
    assert_eq!((ok(&early), early.head()), (true, (103, "a103")), "a head announced before its blocks falls back to the final block");
}

#[test]
fn incidents_and_counters_say_what_happened() {
    let back = [head("b105"), head("a105")];
    let r = run(&cat(&[&line("a", 101, 5, "g100"), &[head("a105")], &line("b", 105, 1, "a104"), &back, &line("c", 104, 2, "a103"), &[head("c105")]]));
    let s = r.snapshot().stats;
    assert_eq!((s.rewinds, s.max_rewind_seen, r.snapshot().orphans.len()), (3, 2, 3));
    let old = run(&cat(&[&line("a", 101, 3, "g100"), &[head("a103"), fin(103, "a103"), head("a101")]]));
    assert_eq!((old.snapshot().stats.ignored_heads, old.head().0), (1, 103));
    let at_final = run(&cat(&[&line("a", 101, 3, "g100"), &[head("a103"), fin(102, "a102"), head("a102")]]));
    assert_eq!(at_final.head().0, 102, "a head at the final block itself is not old news");
    let news = run(&cat(&[&line("a", 101, 3, "g100"), &[numbered("a103", 1), fin(102, "a102"), numbered("a101", 2)]]));
    assert_eq!(news.head().0, 102, "a newest head below finality means the final block");
}

#[test]
fn a_projection_up_to_finality_is_complete_only_when_final_blocks_are() {
    let tape = cat(&[&line("a", 101, 4, "g100"), &[head("a104"), fin(102, "a102")]]);
    let lacks = |hash: &str| run(&tape.iter().filter(|m| m["block_hash"] != hash).cloned().collect::<Vec<_>>());
    let done = |r: &Replay, t| r.projection(t).unwrap().complete;
    let r = run(&tape);
    let p = r.projection(Through::Finalized).unwrap();
    assert_eq!((p.tip.clone(), p.balance("acct").unwrap().to_string(), p.complete), (at(102, "a102"), "2".into(), true));
    assert_eq!((done(&r, Through::Head), r.supports("a102"), r.supports("a103")), (true, Ok(Finalized), Ok(Observed)));
    let gap = lacks("a104");
    assert_eq!((done(&gap, Through::Finalized), done(&gap, Through::Head), gap.supports("a104")), (true, false, Err("logs_incomplete")));
    let early = lacks("a102");
    assert_eq!((done(&early, Through::Finalized), tip(&early, Through::Finalized).0), (false, 101));
    assert_eq!(run(&cat(&[&tape, &[fin(101, "zz")]])).supports("a101"), Err("projection_halted"));
    let below = run(&cat(&[&line("a", 101, 1, "g100"), &[fin(99, "z")]]));
    assert!(ok(&below) || matches!(below.status(), Status::Gap { .. }), "a mark below the start says nothing about our chain");
    assert_eq!(reason(&run(&[fin(100, "zz")])), "finalized_disagreement");
}

#[test]
fn entry_order_does_not_matter_and_balances_are_listed_by_account() {
    let mut m = l("a101", &[("z", 1), ("b", 2), ("a", 3)]);
    m["items"].as_array_mut().unwrap().reverse();
    let r = run(&[h("a101", 101, "g100"), head("a101"), m]);
    let accounts: Vec<String> = r.projection(Through::Head).unwrap().balances.into_iter().map(|b| b.0).collect();
    assert_eq!((ok(&r), accounts), (true, vec!["a".into(), "b".into(), "z".into()]));
}

#[test]
fn marks_that_arrive_highest_first_are_settled_lowest_first() {
    for marks in [[104, 102, 103], [103, 104, 102], [102, 103, 104]] {
        let marks = marks.map(|p| fin(p, &format!("a{p}")));
        let r = run(&cat(&[&marks, &line("a", 101, 2, "g100"), &[head("a102")]]));
        assert_eq!(tip(&r, Through::Finalized), at(102, "a102"));
    }
}

#[test]
fn balances_are_exact_beyond_every_machine_integer() {
    let big = "170141183460469231731687303715884105727"; // 2^127 - 1
    let set = |deltas: &[&str]| {
        let items: Vec<Value> = deltas.iter().enumerate().map(|(i, d)| json!({"ordinal": i, "account": "acct", "delta": d})).collect();
        json!({"network": ETH, "op": "logs", "block_hash": "a101", "total": items.len(), "items": items})
    };
    let max = i64::MAX.to_string();
    for (deltas, want) in [
        (vec![big, "1"], "170141183460469231731687303715884105728"),
        (vec![big, big, "-1"], "340282366920938463463374607431768211453"),
        (vec![&max, &max, "2"], "18446744073709551616"),
        (vec!["1", "-1"], "0"),
    ] {
        assert_eq!(acct(&run(&[h("a101", 101, "g100"), head("a101"), set(&deltas)])), want);
    }
}

#[test]
fn a_full_replay_refuses_new_records_and_keeps_answering() {
    let mut r = Replay::new(ETH, start(), Limits { max_rewind: 5, max_records: 12 }).unwrap();
    feed(&mut r, &cat(&[&line("a", 101, 3, "g100"), &[head("a103")]])).unwrap();
    assert!(r.records() < 12);
    let mut refused = 0;
    for m in line("a", 104, 10, "a103") {
        match r.apply_json(&m) {
            Ok(()) => assert_eq!(refused, 0),
            Err(e) => {
                assert_eq!(e.code, "capacity_reached");
                refused += 1;
            }
        }
    }
    assert!(refused > 10 && r.records() <= 12);
    for m in [head("a103"), fin(105, "a105"), with(l("q", &[]), json!({"total": 9}))] {
        assert_eq!(code(r.apply_json(&m)), "capacity_reached");
    }
    feed(&mut r, &[h("a101", 101, "g100"), l("a101", &[("acct", 1)])]).unwrap();
    assert_eq!((acct(&r).as_str(), r.head().0, r.snapshot().stats.duplicates), ("3", 103, 2), "what is held still answers");
    let c = r.checkpoint();
    assert_eq!(code(Replay::restore(&c.text, &c.digest, ETH, 5)), "capacity_reached");
}

#[test]
fn the_record_limit_is_exact_and_a_repeat_needs_no_room() {
    let limited = |max_records| {
        let mut r = Replay::new(ETH, start(), Limits { max_rewind: 5, max_records }).unwrap();
        // A head and a mark need room for a moment, so they come before the last header.
        let tape = [h("a101", 101, "g100"), l("a101", &[]), head("a101"), fin(101, "a101"), h("a102", 102, "a101")];
        let refused = tape.iter().filter(|m| r.apply_json(m).is_err()).count();
        (refused, r)
    };
    let used = limited(1000).1.records();
    let (refused, mut full) = limited(used);
    assert_eq!((refused, full.records()), (0, used), "a full replay holds exactly its limit");
    assert!(limited(used - 1).0 > 0);
    let before = full.snapshot().stats.duplicates;
    feed(&mut full, &[fin(101, "a101"), l("g100", &[("acct", 1)]), l("g100", &[])]).unwrap();
    assert_eq!((full.records(), full.snapshot().stats.duplicates - before), (used, 2), "the start state contains its own logs");
    assert_eq!(code(full.apply_json(&fin(102, "a102"))), "capacity_reached");
}

#[test]
fn refusals_repeat_no_input_in_their_message() {
    let mut r = replay(ETH, 1);
    let e = r.apply_json(&json!({"network": ETH, "op": "SYNTHETIC-SECRET-7f3a"})).unwrap_err();
    assert_eq!((e.to_string().as_str(), e.detail.as_deref()), ("unknown_message", Some("SYNTHETIC-SECRET-7f3a")));
}
