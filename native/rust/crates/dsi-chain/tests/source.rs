//! Translated from `test/domain/chains/source.test.mjs` and its tapes.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::{code, with, without};
use dsi_chain::Result;
use dsi_chain::message::Seen;
use dsi_chain::replay::{Limits, Replay, Start};
use dsi_chain::source::{ChainSource, Tag};
use dsi_replay::evidence::to_text;
use serde_json::{Value, json};
use std::fmt::Debug;

const ZERO: i64 = 1_767_225_600; // 2026-01-01T00:00:00Z
fn time(s: i64) -> String {
    to_text((ZERO + s) * 1000)
}

/// Each network gets the same story: a first branch, then a longer one that
/// replaces its last two blocks, then a block with a hole behind it.
struct Story {
    network: &'static str,
}
impl Story {
    fn at(&self, n: i64) -> i64 {
        100 + if self.network == common::SOL { 2 * n } else { n } // every second slot is skipped
    }
    fn by_work(&self) -> bool {
        self.network == common::BTC
    }
    fn block(&self, hash: &str, n: i64, parent: &str) -> [Value; 2] {
        let mut header = json!({"network": self.network, "op": "header", "hash": hash, "position": self.at(n), "parent": parent,
            "effective_at": time(12 * n), "observed_at": time(12 * n + 3), "source_generation": "synthetic/1"});
        if self.network == common::SOL {
            header["parent_position"] = self.at(n - 1).into();
        }
        if self.by_work() {
            header["work"] = "10".into();
        }
        let logs = common::l_on(self.network, hash, &[(hash, 1), (hash, 1)]);
        [header, with(logs, json!({"observed_at": time(12 * n + 4), "source_generation": "synthetic/1"}))]
    }
    fn line(&self, tag: &str, from: i64, to: i64, parent: &str) -> Vec<Value> {
        let name = |n: i64| if n < from { parent.to_string() } else { format!("{tag}{n}") };
        (from..=to).flat_map(|n| self.block(&name(n), n, &name(n - 1))).collect()
    }
    fn head(&self, hash: &str, seq: i64) -> Vec<Value> {
        if self.by_work() { vec![] } else { vec![with(common::head_on(self.network, hash), json!({"seq": seq}))] }
    }
    fn first(&self) -> Vec<Value> {
        let mark = if self.by_work() { vec![] } else { vec![common::fin_on(self.network, self.at(2), "a2")] };
        [self.line("a", 1, 5, "g"), mark, self.head("a5", 1)].concat()
    }
    fn fork(&self) -> Vec<Value> {
        [self.line("b", 4, 6, "a3"), self.head("b6", 2)].concat()
    }
    fn replay(&self, tapes: &[&[Value]]) -> Replay {
        let start = Start { position: 100, hash: "g".into(), total_work: None };
        let mut r = Replay::new(self.network, start, Limits { max_rewind: 10, max_records: 10_000 }).unwrap();
        common::feed(&mut r, &tapes.concat()).unwrap();
        r
    }
}
fn source(r: &Replay) -> ChainSource<'_> {
    ChainSource::new(r, "genesis", 1000)
}
fn why<T: Debug>(r: Result<T>) -> String {
    let e = r.unwrap_err();
    format!("{}:{}", e.code, e.detail.unwrap_or_default())
}
const ETHEREUM: Story = Story { network: common::ETH };

#[test]
fn a_source_answers_from_the_canonical_branch_only() {
    for network in [common::ETH, common::BTC, common::SOL, common::BASE] {
        let s = Story { network };
        let r = s.replay(&[&s.first(), &s.fork()]);
        let (src, p) = (source(&r), |n| s.at(n));
        assert_eq!(src.identify_network(), Ok((network, "genesis")));
        assert_eq!(src.head(Tag::Latest), Ok((p(6), "b6".into())));
        if !s.by_work() {
            assert_eq!(src.head(Tag::Finalized), Ok((p(2), "a2".into())));
        }
        let b = src.block(Some(p(4)), None).unwrap();
        assert_eq!((b.number, b.hash.as_str(), b.parent_hash.as_str(), b.timestamp), (p(4), "b4", "a3", ZERO + 48));
        assert_eq!(src.block(Some(p(4)), Some("b4")).unwrap(), b);
        assert_eq!(why(src.block(None, Some("a4"))), "unavailable:orphaned");
        assert_eq!(why(src.block(None, Some("zz"))), "unavailable:block_not_held");
        assert_eq!(why(src.block(None, None)), "unavailable:block_not_held");
        assert_eq!(why(src.block(Some(p(7)), None)), "unavailable:block_not_held");
        assert_eq!(why(src.block(Some(p(5)), Some("b4"))), "unavailable:block_and_hash_disagree");
        assert_eq!(why(src.block(None, Some("g"))), "unavailable:parent_or_time_not_held");
        let (logs, end) = src.logs(p(3), p(5)).unwrap();
        let got: Vec<_> = logs.iter().map(|l| (l.block_number, l.block_hash.as_str(), l.log_index, l.delta.to_string())).collect();
        let want: Vec<_> = [("a3", 3), ("b4", 4), ("b5", 5)].iter().flat_map(|(h, n)| [0, 1].map(|i| (p(*n), *h, i, "1".to_string()))).collect();
        assert_eq!((got, end), (want, (p(5), "b5".into())));
    }
}

#[test]
fn a_gap_or_a_halt_is_an_error_and_never_a_shorter_answer() {
    let s = &ETHEREUM;
    let (first, fork, p) = (s.first(), s.fork(), |n| s.at(n));
    let b8 = s.block("b8", 8, "b7");
    let header = s.replay(&[&first, &fork, &b8, &s.head("b8", 3)]);
    assert_eq!(why(source(&header).head(Tag::Latest)), "unavailable:head_unresolved");
    assert_eq!(why(source(&header).block(None, Some("b8"))), "unavailable:not_canonical");
    let logs = s.replay(&[&first, &fork, &s.block("b7", 7, "b6")[..1], &b8, &s.head("b8", 3)]);
    assert_eq!(why(source(&logs).logs(p(6), p(8))), "unavailable:logs_incomplete");
    assert!(source(&logs).logs(p(8), p(8)).is_ok() && source(&logs).logs(p(1), p(6)).is_ok());
    let halted = s.replay(&[&first, &s.line("c", 2, 9, "a1"), &s.head("c9", 9)]);
    let src = source(&halted);
    for q in [why(src.identify_network()), why(src.head(Tag::Finalized)), why(src.block(None, Some("a1"))), why(src.logs(p(1), p(1)))] {
        assert_eq!(q, "unavailable:halted:finalized_conflict");
    }
    let r = s.replay(&[&first]);
    let src = ChainSource::new(&r, "genesis", 3);
    assert_eq!(why(src.logs(p(1), p(4))), "range_too_large:3");
    assert!(src.logs(p(1), p(3)).is_ok());
    assert_eq!(why(src.logs(p(0), p(1))), "unavailable:before_the_start");
    assert_eq!(why(src.logs(p(5), p(6))), "unavailable:block_not_held");
    assert_eq!(code(src.logs(p(3), p(1))), "bad_range", "a reversed range is not an empty one");
}

#[test]
fn bitcoin_has_no_final_head_and_a_slot_range_ends_at_a_block() {
    let (b, s) = (Story { network: common::BTC }, Story { network: common::SOL });
    assert_eq!(why(source(&b.replay(&[&b.first()])).head(Tag::Finalized)), "unsupported:no_protocol_finality");
    let r = s.replay(&[&s.first()]);
    assert_eq!(why(source(&r).logs(s.at(1), s.at(3) + 1)), "unavailable:range_end_is_not_a_block");
    let (logs, _) = source(&r).logs(s.at(1) + 1, s.at(3)).unwrap();
    assert_eq!(logs.len(), 4, "it may begin at a skipped slot, because the next block proves the skip");
}

#[test]
fn a_block_without_a_time_is_not_given_one() {
    let s = &ETHEREUM;
    let bare = without(s.first()[0].clone(), "effective_at");
    let r = s.replay(&[&[bare, common::head_on(s.network, "a1")]]);
    assert_eq!(why(source(&r).block(None, Some("a1"))), "unavailable:parent_or_time_not_held");
    assert_eq!(source(&r).head(Tag::Latest).unwrap().1, "a1");
}

#[test]
fn times_and_source_versions_stay_with_the_block() {
    let s = &ETHEREUM;
    let first = s.first();
    let mut r = s.replay(&[&first]);
    let seen = |t| Seen { observed_at: Some(time(t)), source_generation: Some("synthetic/1".into()) };
    let want = r.block("a1").unwrap();
    assert_eq!((want.position, want.parent.clone(), want.effective_at.clone()), (101, Some((100, "g".into())), Some(time(12))));
    let (items, logs_seen) = want.logs.clone().unwrap();
    assert_eq!((want.header.clone(), items.len(), logs_seen), (seen(15), 2, seen(16)));
    assert_eq!(r.block("zz"), None);
    let c = r.checkpoint();
    let again = Replay::restore(&c.text, &c.digest, s.network, 10_000).unwrap();
    assert_eq!((again.block("a1").unwrap(), again.checkpoint()), (want.clone(), c));
    let header = &first[0];
    r.apply_json(&with(header.clone(), json!({"observed_at": time(99), "source_generation": "synthetic/2"}))).unwrap();
    assert_eq!(r.block("a1").unwrap(), want, "the first sighting is kept");
    assert_eq!(code(r.apply_json(&with(header.clone(), json!({"effective_at": time(13)})))), "header_contradiction");
    r.apply_json(&with(header.clone(), json!({"effective_at": time(12).replace('Z', ".000Z")}))).unwrap();
    let bare = without(without(without(header.clone(), "effective_at"), "observed_at"), "source_generation");
    let mut q = s.replay(&[&[bare]]);
    let b = q.block("a1").unwrap();
    assert_eq!((b.effective_at, b.header, b.logs), (None, Seen::default(), None));
    q.apply_json(header).unwrap();
    assert_eq!(q.block("a1").unwrap().effective_at, Some(time(12)), "a later copy can add the time of the block");
}

#[test]
fn a_field_that_the_replay_does_not_read_is_refused() {
    let s = &ETHEREUM;
    let [header, logs] = s.block("a1", 1, "g");
    let refused = |m: Value| {
        let mut r = s.replay(&[]);
        let before = r.checkpoint();
        let c = code(r.apply_json(&m));
        assert_eq!(r.checkpoint(), before, "nothing was kept");
        c
    };
    for m in [
        with(header.clone(), json!({"l1_anchor": "x"})),
        with(logs.clone(), json!({"effective_at": time(1)})),
        with(common::head_on(s.network, "a1"), json!({"observed_at": time(1)})),
        with(common::fin_on(s.network, 101, "a1"), json!({"source_generation": "x"})),
    ] {
        assert_eq!(refused(m), "unknown_field");
    }
    for t in [json!("2026-01-01"), json!(5), json!(null), json!("2026-13-01T00:00:00Z")] {
        assert_eq!(refused(with(header.clone(), json!({"effective_at": t}))), "bad_time");
        assert_eq!(refused(with(logs.clone(), json!({"observed_at": t}))), "bad_time");
    }
    for g in [json!(""), json!(1), json!(null)] {
        assert_eq!(refused(with(header.clone(), json!({"source_generation": g}))), "bad_source_generation");
    }
    assert_eq!(refused(json!({"network": s.network, "op": "constructor"})), "unknown_message");
}
