//! What the state keeps of each record, and what it drops.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::held::NET;
use common::{SUBJECT, at, checked, dev, find, fix, heard, mark, moved, named, tick, timed};
use dsi_anomaly::observation::{Basis, Block, Chain, ChainEvent, Draft, Finality, Observation, Time};
use dsi_anomaly::state::{Bounds, LIMITS, Outcome, State};
use dsi_anomaly::synthetic::TICK;

const BOUNDS: Bounds = Bounds { skew_ms: 5_000, max_subjects: 8, tick_ms: TICK };
fn put(s: &mut State, r: Draft) -> Outcome {
    s.apply(&checked(&r), BOUNDS)
}
/// A reading of `feed.a` without a block, with all times at `ms` after the start.
fn reading(ms: i64) -> Observation {
    let o = find(&dev("quiet").records, |o| o.provider == "feed.a" && o.subject == "market.one");
    let t = tick(0) + ms;
    timed(Observation { id: format!("obs.{ms}"), block: None, ..o }, t, t, t)
}
#[test]
fn deliveries_are_kept_once_for_each_tick_with_the_last_time_in_it() {
    let mut s = State::default();
    let kept = |s: &State| s.networks[NET].deliveries["feed.a"].iter().map(|t| t - tick(0)).collect::<Vec<_>>();
    // A tick ends with its boundary, because the decision on the boundary sees it.
    for ms in [30_000, 60_000, 60_001, 90_000, 120_000, 120_001] {
        assert_eq!(put(&mut s, Draft::Observation(reading(ms))), Outcome::Applied);
    }
    assert_eq!(kept(&s), [60_000, 120_000, 120_001]);
    let mut s = State::default();
    for (n, ms) in (1..).zip((1..=130).map(|i| i * TICK)) {
        put(&mut s, Draft::Observation(reading(ms)));
        assert_eq!(kept(&s).len(), LIMITS.slots.min(n));
    }
    assert_eq!((kept(&s)[0], kept(&s)[127]), (3 * TICK, 130 * TICK));
}
#[test]
fn a_revision_whose_first_reading_never_came_is_a_correction() {
    let mut s = State::default();
    assert_eq!(put(&mut s, Draft::Observation(reading(0))), Outcome::Applied);
    assert_eq!(put(&mut s, Draft::Observation(fix(&reading(TICK), 1))), Outcome::Correction);
}
#[test]
fn the_last_four_answers_about_finality_are_kept_and_survive_a_snapshot() {
    let (mut s, o) = (State::default(), reading(0));
    let says = |i: i64| Observation {
        finality: if i % 2 == 0 { Finality::Unknown } else { Finality::Finalized },
        ..timed(named(&o, &format!(".{i}")), o.effective_at.ms, o.collected_at.ms, o.first_known_at.ms + i)
    };
    for i in 0..6 {
        assert_eq!(put(&mut s, Draft::Observation(says(i))), if i == 0 { Outcome::Applied } else { Outcome::Finality });
        let kept = |s: &State| s.subjects[SUBJECT].providers["feed.a"].slots[0].revs[0].finality.iter().map(|f| f.0 - tick(0)).collect::<Vec<_>>();
        let want: Vec<i64> = ((i - 3).max(0)..=i).collect();
        assert_eq!(kept(&s), want);
        let again: State = serde_json::from_value(serde_json::to_value(&s).unwrap()).unwrap();
        assert_eq!(kept(&again), want);
    }
}
#[test]
fn a_noisy_source_only_pushes_out_its_own_reorganizations() {
    let r = mark(&dev("reorganization").records, ChainEvent::Reorg);
    let mut s = State::default();
    let mut add = |source: &str, basis: Basis, i: i64| {
        let id = format!("{source}.{}.{i}", if basis == Basis::Linked { "linked" } else { "other" });
        put(&mut s, Draft::Chain(Chain { id, source: source.into(), basis, ..heard(r.clone(), r.first_known_at.ms + i) }));
        s.networks[NET].reorgs.iter().map(|x| x.cite.id.clone()).collect::<Vec<_>>()
    };
    let other = if r.basis == Basis::Linked { Basis::Reported } else { Basis::Linked };
    add("node.quiet", r.basis, 0);
    add("node.noisy", other, 0);
    let most = i64::try_from(LIMITS.reorgs).unwrap();
    let kept = (1..=most).map(|i| add("node.noisy", r.basis, i)).last().unwrap();
    assert_eq!(kept.len(), LIMITS.reorgs + 2, "exactly the limit is kept");
    let more = add("node.noisy", r.basis, most + 1);
    let want: Vec<String> = kept.iter().enumerate().filter(|(i, _)| *i != 2).map(|(_, id)| id.clone()).chain([more.last().unwrap().clone()]).collect();
    assert_eq!(more, want, "the oldest of this source and basis is dropped");
}
#[test]
fn a_repeated_head_is_a_poll_and_an_upstream_is_noted_when_it_changes() {
    let h = mark(&dev("quiet").records, ChainEvent::Head);
    let mut s = State::default();
    let mut report = |i: i64, number: i64, upstream: &str| {
        let t = tick(i);
        let block = Block { number, hash: format!("0x{number:064}"), time: Time::at(tick(0)) };
        put(&mut s, Draft::Chain(Chain { id: format!("head.{i}"), upstream: Some(upstream.into()), ..heard(moved(h.clone(), block), t) }))
    };
    let got = [report(1, 100, "up.x"), report(2, 100, "up.x"), report(3, 101, "up.x"), report(4, 102, "up.y")];
    assert_eq!(got, [Outcome::Applied, Outcome::Poll, Outcome::Applied, Outcome::Applied]);
    let source = &s.networks[NET].sources[&h.source];
    assert_eq!(
        source.head.iter().map(|m| (m.number, m.seen.clone())).collect::<Vec<_>>(),
        [(100, vec![tick(1), tick(2)]), (101, vec![tick(3)]), (102, vec![tick(4)])]
    );
    let claims: Vec<_> = source.claims.iter().map(|c| (c.known, c.upstream.as_deref())).collect();
    assert_eq!(claims, [(at(1).ms, Some("up.x")), (at(4).ms, Some("up.y"))]);
}
