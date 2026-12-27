//! Numbers at the edges of their type. The answer can be a refusal, but never
//! a panic, because a number of a provider must not stop the process.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::*;
use dsi_chain::finality::{Asked, Batch, Certificate, Evidence, Parent, Reference, Vote, finality_of};
use dsi_chain::history::{Canonical, Event, Link, compare_indexer, completeness};
use dsi_chain::profiles::NETWORKS;
use dsi_chain::recovery::{Part, Reach, Read, indexer_revision, join_backfill, resume_plan};
use dsi_chain::replay::{Limits, Replay, classify_slots};
use dsi_replay::prng::Prng;
use serde_json::json;
use std::collections::{BTreeMap, HashSet};

const SAFE: i64 = 9_007_199_254_740_991;
const EDGES: [i64; 13] = [i64::MIN, i64::MIN + 1, -SAFE, -1, 0, 1, 2, 3, SAFE - 1, SAFE, SAFE + 1, i64::MAX - 1, i64::MAX];
const POWER: [u128; 4] = [0, 1, u128::MAX - 1, u128::MAX];

#[test]
fn no_number_at_an_edge_stops_the_process() {
    let mut answers = [0_u32; 2];
    let mut count = |ok: bool| answers[usize::from(ok)] += 1;
    for case in 0..60_000 {
        let mut r = Prng::new(case);
        let id = r.pick(&NETWORKS).id;
        // Most cases stay in a small part of the edges, so that they get past the first check.
        let few = [*r.pick(&EDGES), *r.pick(&EDGES), *r.pick(&EDGES)];
        let hash = |p: i64| format!("h{p}");
        let mut n = || *r.pick(&few);
        let at = |p: i64| Reference { position: p, hash: hash(p) };
        let headers: Vec<Link> = (0..3)
            .map(|_| {
                let p = n();
                Link { position: p, hash: hash(p), parent: hash(p.wrapping_sub(1)), parent_position: Some(n()) }
            })
            .collect();
        let bodies = HashSet::from(["h0", "h1"]);
        count(completeness(id, n(), n(), &headers, &bodies, n()).is_ok());
        count(classify_slots(&[(n(), n()), (n(), n())], n(), n()).is_ok());
        count(join_backfill(id, n(), n(), &[Part { source: "s".into(), headers, bodies: vec!["h0".into()] }], n()).is_ok());
        let reach = Reach { oldest: n(), head: n(), at_finalized: Some(hash(n())), at_head: Some(hash(n())) };
        count(resume_plan(id, &at(n()), &at(n()), &reach, n()).is_ok());

        let chain: BTreeMap<i64, String> = few.iter().map(|p| (*p, hash(*p))).collect();
        let row = |p: i64| Event { network: None, position: p, block_hash: hash(p), place: [Some(Some(0)); 5], content: serde_json::Map::new() };
        let rows = [row(n()), row(n())];
        let (p, one) = (n(), row(n()));
        count(compare_indexer(id, &[Canonical { position: p, hash: &hash(p), events: &[row(p)] }], &rows, n(), &["log_index"]).is_ok());
        let read = |to, rows: &[Event]| Read { indexed_to: to, rows: rows.to_vec() };
        count(indexer_revision(id, &read(n(), &rows), &read(n(), &[one]), n(), &["log_index"], &chain).is_ok());

        let (p, power, total) = (n(), POWER[(case % 4) as usize], POWER[(case / 4 % 4) as usize]);
        let vote = |p| Vote { block: at(p), power, total };
        let evidence = Evidence {
            finalized: Some(at(n())),
            safe: Some(at(n())),
            milestone: Some(vote(n())),
            attestations: vec![vote(n()), vote(n())],
            rooted: Some(at(n())),
            certificates: vec![Certificate { block: at(n()), round_one: Some(power), round_two: Some(power), total_stake: total }],
            last_accepted: Some(at(n())),
            last_executed: Some(at(n())),
            last_settled: Some(at(n())),
            batches: vec![Batch { first: n(), last: n(), last_hash: Some(hash(n())), parent: at(n()) }],
            parent: Some(Parent { chain: &chain, finalized: Some(at(n())), safe: Some(at(n())) }),
            tip: Some(at(n())),
            policy_depth: Some(n()),
        };
        let asked = Asked { position: p, hash: &hash(p), epoch: Some(n()), time: Some("2026-01-01T00:00:00Z") };
        count(finality_of(id, &asked, &evidence, &chain).is_ok());
    }
    assert!(answers.iter().all(|n| *n > 50_000), "{answers:?}");
}

#[test]
fn no_message_at_an_edge_stops_a_replay() {
    let mut answers = [0_u32; 2];
    for case in 0..20_000 {
        let mut r = Prng::new(1_000_000 + case);
        let id = r.pick(&NETWORKS).id;
        let few = [*r.pick(&EDGES), *r.pick(&EDGES), *r.pick(&EDGES), *r.pick(&EDGES)];
        let begin = dsi_chain::replay::Start { position: few[0], ..start() };
        let Ok(mut x) = Replay::new(id, begin, Limits { max_rewind: *r.pick(&[0, 1, 3, usize::MAX]), max_records: 100 }) else { continue };
        let names = ["g100", "a", "b", "c"];
        for _ in 0..8 {
            let (p, q, hash, parent) = (*r.pick(&few), *r.pick(&few), *r.pick(&names), *r.pick(&names));
            let near = |r: &mut Prng, p: i64| if r.chance(0.5) { p } else { few[0].saturating_add(r.int(0, 2).unwrap()) };
            let (p, q) = (near(&mut r, p), near(&mut r, q));
            let m = match r.int(0, 3).unwrap() {
                0 => json!({"network": id, "op": "header", "hash": hash, "position": p, "parent": parent, "parent_position": q, "work": "1"}),
                1 => {
                    json!({"network": id, "op": "logs", "block_hash": hash, "total": q.min(5), "items": [{"ordinal": 0, "account": "x", "delta": p.to_string()}]})
                }
                2 => json!({"network": id, "op": "head", "hash": hash, "seq": q}),
                _ => json!({"network": id, "op": "finalized", "position": p, "hash": hash}),
            };
            answers[usize::from(x.apply_json(&m).is_ok())] += 1;
            let _ = x.status();
        }
        if let Ok(all) = x.projection(dsi_chain::replay::Through::Head) {
            assert!(all.tip.0 >= few[0]);
        }
        let c = x.checkpoint();
        let again = Replay::restore(&c.text, &c.digest, id, 100).unwrap();
        assert_eq!(again.checkpoint(), c);
    }
    assert!(answers.iter().all(|n| *n > 10_000), "{answers:?}");
}
