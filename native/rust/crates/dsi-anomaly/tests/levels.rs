//! How sources are compared, on levels that are set by hand. Every feed shows one million at every tick, so a distance
//! in parts per million is a plain difference. A move or a distance of 100 is usual, and 101 is not.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::held::{FAR, Held, NOW, ids, named, quiet};
use common::{custom, tick};
use dsi_anomaly::classify::{Certainty, Direction, Features, Verdict};
use dsi_anomaly::observation::{Basis, Status};
use dsi_anomaly::state::{Aside, Content, Ref, Reorg};
use dsi_anomaly::synthetic::{Plan, TICK};

const BASE: i64 = 1_000_000;
const USUAL: i64 = 100;
/// The effective time of the newest reading.
const T: i64 = tick(30);
const MODEL_NOW: &str = "model.now";
const NONE: [&str; 1] = ["none/null"];
/// Five feeds with an upstream each.
const FIVE: [(&str, &str); 5] = [("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.e", "up.four"), ("feed.f", "up.five")];

fn flat(feeds: &[(&'static str, &'static str)]) -> Held {
    let mut h = Held::new(&custom(Plan { providers: feeds.to_vec(), ..Plan::default() }), NOW);
    let cal = h.subject();
    (cal.divergence_ppm, cal.least_base) = (Some(USUAL), 0.into());
    for (name, _) in feeds {
        let c = h.feed(name);
        (c.move_ppm, c.offset_ppm, c.sufficient) = (Some(USUAL), 0, true);
        (c.silence_ms, c.source_delay_ms, c.index_delay_ms, c.block_lag, c.block_skew_ms) = (Some(FAR), Some(FAR), Some(FAR), Some(FAR), Some(FAR));
        assert_eq!(h.provider(name).slots.last().unwrap().eff, T);
        h.feed(name).models = vec![MODEL_NOW.into()];
        all(&mut h, name, |c| (c.level, c.record.model_revision) = (Some(BASE.into()), Some(MODEL_NOW.into())));
    }
    assert_eq!(h.kinds(), NONE);
    h
}
/// Changes every stored revision of a feed.
fn all(h: &mut Held, name: &str, mut f: impl FnMut(&mut Content)) {
    h.provider(name).slots.iter_mut().flat_map(|s| &mut s.revs).for_each(&mut f);
}
/// The reading so many ticks before the newest one.
fn back<'a>(h: &'a mut Held, name: &str, n: usize) -> &'a mut Content {
    h.provider(name).slots.iter_mut().rev().nth(n).unwrap().revs.last_mut().unwrap()
}
fn set(h: &mut Held, name: &str, n: usize, above: i64) {
    back(h, name, n).level = Some((BASE + above).into());
}
/// The whole feed at another level.
fn shift(h: &mut Held, name: &str, above: i64) {
    all(h, name, |c| c.level = Some((BASE + above).into()));
}
/// The reading is from another time.
fn time(h: &mut Held, name: &str, n: usize, eff: i64) {
    h.provider(name).slots.iter_mut().rev().nth(n).unwrap().eff = eff;
}
/// A model that the calibration does not know.
fn remodel(h: &mut Held, name: &str) {
    all(h, name, |c| c.record.model_revision = Some("model.x".into()));
    h.feed(name).models = vec!["model.old".into()];
}
fn valid(v: &Verdict) -> Option<(&str, i64)> {
    v.valid_now.as_ref().map(|x| (x.provider.as_str(), x.effective_at.ms - T))
}

const AGREE: &str = "legitimate_change/independent_agreement";
#[test]
fn a_move_of_exactly_the_limit_is_usual_and_one_more_in_two_sources_is_a_change() {
    for (n, want) in [(2, Certainty::Limited), (3, Certainty::High)] {
        for (sign, direction) in [(1, Direction::Up), (-1, Direction::Down)] {
            let mut h = flat(&FIVE[..n]);
            FIVE[..n].iter().for_each(|f| set(&mut h, f.0, 0, sign * USUAL));
            assert_eq!(h.kinds(), NONE);
            assert!(h.say().direction.is_none());
            FIVE[..n].iter().for_each(|f| set(&mut h, f.0, 0, sign * (USUAL + 1)));
            let v = h.say();
            assert_eq!((h.kinds(), v.direction), (vec![AGREE.to_owned()], Some(direction)));
            let f = named(&v, AGREE);
            assert_eq!((f.certainty, ids(f, "moved").len(), ids(f, "earlier_level").len()), (Some(want), n, n));
        }
    }
}
#[test]
fn a_level_returns_when_as_many_sources_never_left_it_by_half_a_limit() {
    let mut h = flat(&FIVE[..4]);
    h.subject().divergence_ppm = Some(1_000);
    for (stayed, want) in [(49, NONE[0]), (-49, NONE[0]), (50, AGREE)] {
        ["feed.a", "feed.b"].into_iter().for_each(|f| set(&mut h, f, 0, USUAL + 1));
        ["feed.c", "feed.e"].into_iter().for_each(|f| set(&mut h, f, 0, stayed));
        assert_eq!(h.kinds(), [want], "{stayed}");
    }
}
#[test]
fn more_movers_give_the_direction() {
    let mut h = flat(&FIVE);
    h.subject().divergence_ppm = Some(1_000);
    ["feed.a", "feed.b"].into_iter().for_each(|f| set(&mut h, f, 0, USUAL + 1));
    ["feed.c", "feed.e", "feed.f"].into_iter().for_each(|f| set(&mut h, f, 0, -USUAL - 1));
    assert_eq!(h.say().direction, Some(Direction::Down));
}
#[test]
fn a_move_that_nobody_else_could_see_says_why() {
    let why = |h: &Held| {
        let v = h.say();
        assert_eq!(v.all().count(), 1);
        assert!(v.finding.cause.is_none() || ids(&v.finding, "moved").len() == 1);
        v.finding.cause
    };
    let mut h = flat(&FIVE[..1]);
    set(&mut h, "feed.a", 0, USUAL + 1);
    assert_eq!(why(&h), Some("single_source"));
    // The same upstream twice. The other feed did not move.
    let mut h = flat(&[("feed.a", "up.one"), ("feed.d", "up.one")]);
    set(&mut h, "feed.a", 0, USUAL + 1);
    assert_eq!(why(&h), Some("dependent_observations"));
    // Two groups. The second one has read within half a tick, or not.
    let mut h = flat(&FIVE[..2]);
    set(&mut h, "feed.a", 0, USUAL + 1);
    assert_eq!(why(&h), None);
    time(&mut h, "feed.b", 0, T - TICK / 2);
    assert_eq!(why(&h), None);
    time(&mut h, "feed.b", 0, T - TICK / 2 - 1);
    assert_eq!(why(&h), Some("other_sources_not_current"));
}
#[test]
fn a_feed_that_cannot_be_compared_is_no_second_source() {
    // It names another protocol, so its values count for nothing.
    let mut h = flat(&FIVE[..2]);
    set(&mut h, "feed.a", 0, USUAL + 1);
    all(&mut h, "feed.b", |c| c.record.protocol = Some("protocol.other".into()));
    assert_eq!(h.kinds(), ["provider_incident/identity_conflict", "insufficient_evidence/single_source"]);
    // It reports that nothing happens.
    let mut h = flat(&FIVE[..2]);
    set(&mut h, "feed.a", 0, USUAL + 1);
    silent(&mut h, "feed.b");
    assert_eq!(h.kinds(), ["insufficient_evidence/single_source"]);
}
/// A feed that only ever says that there is no activity.
fn silent(h: &mut Held, name: &str) {
    all(h, name, |c| (c.level, c.record.value, c.record.status) = (None, None, Status::NoActivity));
}
#[test]
fn no_activity_is_an_answer_and_no_value_is_not() {
    let mut h = flat(&FIVE[..2]);
    ["feed.a", "feed.b"].into_iter().for_each(|f| silent(&mut h, f));
    assert_eq!(h.kinds(), NONE);
    ["feed.a", "feed.b"].into_iter().for_each(|f| all(&mut h, f, |c| c.record.status = Status::Observed));
    assert_eq!(h.kinds(), ["insufficient_evidence/no_usable_reading"]);
}

// The time that is compared.

/// `feed.b` reads at T and `second` before it, and `feed.a` last read `first` before T.
fn apart(second: i64, first: i64) -> Held {
    let mut h = flat(&FIVE[..2]);
    time(&mut h, "feed.b", 1, T - second);
    time(&mut h, "feed.a", 0, T - first);
    h
}
#[test]
fn of_two_readings_near_one_time_the_nearer_one_is_compared() {
    // At T nobody else is within half a tick. 20 s before, `feed.b` has a reading of that time and its newest one.
    let mut h = apart(20_000, 35_000);
    assert_eq!((h.kinds(), valid(&h.say())), (vec![NONE[0].to_owned()], Some(("feed.b", -20_000))));
    set(&mut h, "feed.b", 0, 5_000);
    assert_eq!(valid(&h.say()), Some(("feed.b", -20_000)));
}
#[test]
fn an_agreed_level_is_current_for_half_a_tick() {
    let level = |second, moved| {
        let mut h = apart(second, 45_000);
        set(&mut h, "feed.b", 0, moved);
        (h.kinds(), valid(&h.say()).map(|x| x.1))
    };
    // `feed.b` moved alone at T. That is a doubt, and then only a level of now is valid.
    let doubt = vec!["insufficient_evidence/other_sources_not_current".to_owned()];
    assert_eq!(level(30_000, USUAL + 1), (doubt.clone(), Some(-30_000)));
    assert_eq!(level(30_001, USUAL + 1), (doubt, None));
    let none = vec![NONE[0].to_owned()];
    assert_eq!(level(30_001, USUAL), (none, Some(-30_001)), "nothing speaks against it");
}
#[test]
fn of_the_sources_that_agree_the_newest_reading_is_shown() {
    let mut h = flat(&FIVE[..2]);
    assert_eq!(valid(&h.say()), Some(("feed.a", 0)), "the first of two equal ones");
    time(&mut h, "feed.a", 0, T - 20_000);
    assert_eq!(valid(&h.say()), Some(("feed.b", 0)));
}

const CONFLICT: &str = "unknown/conflicting_sources";
#[test]
fn a_conflict_has_to_last_for_more_than_half_a_tick() {
    // The feeds differ at T and two readings before. In between `feed.a` read what `feed.b` shows.
    let between = |ago: i64, middle: i64, last: i64| {
        let mut h = flat(&FIVE[..2]);
        shift(&mut h, "feed.a", 5_000);
        assert_eq!(h.kinds(), [CONFLICT]);
        h.feed("feed.a").move_ppm = Some(FAR);
        time(&mut h, "feed.a", 1, T - ago);
        set(&mut h, "feed.a", 1, middle);
        time(&mut h, "feed.a", 2, T - TICK);
        set(&mut h, "feed.a", 2, last);
        h.kinds()
    };
    assert_eq!(between(30_000, 0, 5_000), [CONFLICT], "too near to T to be the time before");
    assert_eq!(between(30_001, 0, 5_000), NONE);
    assert_eq!(between(40_000, 5_000, 0), [CONFLICT]);
}

// Who agrees with whom.

/// The feeds keep these distances from the base at all times.
fn at_levels(levels: &[i64]) -> Vec<String> {
    let mut h = flat(&FIVE[..levels.len()]);
    FIVE.iter().zip(levels).for_each(|(f, n)| shift(&mut h, f.0, *n));
    h.kinds()
}
#[test]
fn more_than_half_of_the_sources_have_to_agree_on_one_level() {
    const WRONG: &str = "provider_incident/stale_feed"; // off, and at one level for long
    assert_eq!(at_levels(&[0, 0, 5_000]), [WRONG]);
    assert_eq!(at_levels(&[0, 0, 5_000, 9_000]), [CONFLICT], "exactly half");
    assert_eq!(at_levels(&[0, 0, 0, 5_000, 9_000]), [WRONG; 2]);
    assert_eq!(at_levels(&[0, 0, 5_000, 9_000, 13_000]), [CONFLICT]);
}
#[test]
fn two_centers_with_as_many_sources_decide_nothing() {
    // Three are near 100 and three are near 300, and the two are not near each other.
    assert_eq!(at_levels(&[0, 100, 200, 300, 400]), [CONFLICT]);
}
#[test]
fn feeds_of_one_upstream_that_differ_are_no_conflict() {
    let mut h = flat(&[("feed.a", "up.one"), ("feed.d", "up.one")]);
    shift(&mut h, "feed.d", 5_000);
    assert_eq!(h.kinds(), NONE);
}

// Models.

const MODEL: &str = "model_revision/model_revision";
#[test]
fn a_feed_with_a_new_model_has_no_vote_where_two_others_can_decide() {
    let mut h = flat(&FIVE[..4]);
    for f in ["feed.a", "feed.b"] {
        shift(&mut h, f, 5_000);
        remodel(&mut h, f);
    }
    let v = h.say();
    let f = named(&v, MODEL);
    assert_eq!((v.all().count(), &f.providers[..], f.certainty), (1, &["feed.a".to_owned(), "feed.b".to_owned()][..], Some(Certainty::Limited)));
    assert_eq!((ids(f, "new_model").len(), ids(f, "unchanged_model").len()), (2, 2));
}
#[test]
fn every_feed_votes_when_fewer_than_two_kept_their_model() {
    let mut h = flat(&FIVE[..4]);
    shift(&mut h, "feed.a", 5_000);
    ["feed.a", "feed.b", "feed.c"].into_iter().for_each(|f| remodel(&mut h, f));
    assert_eq!(h.kinds(), [MODEL]);
    assert_eq!(h.say().finding.providers, ["feed.a"]);
}
/// `feed.a` answered with another model first at the newest time, `apart` higher.
fn overlapped(apart: i64) -> Held {
    let mut h = flat(&FIVE[..3]);
    let slot = h.provider("feed.a").slots.last_mut().unwrap();
    let mut old = slot.revs[0].clone();
    old.record.model_revision = Some("model.before".into());
    old.level = Some((BASE + apart).into());
    slot.revs[0].record.revision = 1;
    slot.revs[0].record.first_known_at.ms += 1;
    slot.revs.insert(0, old);
    h
}
#[test]
fn two_models_for_one_time_explain_a_level_that_stays_and_not_one_that_moves() {
    let v = overlapped(5_000).say();
    let f = named(&v, MODEL);
    assert_eq!((f.certainty, ids(f, "same_time_old_model").len(), ids(f, "same_time_new_model").len()), (Some(Certainty::High), 1, 1));
    let mut h = overlapped(5_000);
    h.subject().divergence_ppm = Some(1_000);
    set(&mut h, "feed.a", 0, USUAL + 1);
    assert_eq!(named(&h.say(), MODEL).certainty, Some(Certainty::Limited));
}
#[test]
fn another_model_in_an_unused_reading_is_a_change_too() {
    // The reading before has no value, so only its label says that the model is new.
    let mut h = flat(&FIVE[..3]);
    let old = back(&mut h, "feed.a", 1);
    (old.level, old.record.model_revision) = (None, Some("model.before".into()));
    set(&mut h, "feed.a", 0, USUAL + 1);
    h.subject().divergence_ppm = Some(1_000);
    assert_eq!(h.kinds(), [MODEL]);
}
#[test]
fn an_open_question_about_a_model_comes_before_a_conflict() {
    let mut h = flat(&FIVE[..2]);
    shift(&mut h, "feed.a", 5_000);
    remodel(&mut h, "feed.a");
    set(&mut h, "feed.a", 0, 9_000);
    set(&mut h, "feed.b", 0, USUAL + 1);
    assert_eq!(h.kinds(), ["unknown/model_and_level_changed", CONFLICT]);
}

// Faults of one feed.

#[test]
fn a_correction_counts_until_exactly_the_hold_and_when_it_is_larger_than_a_usual_move() {
    let corrected = |known: i64, by: i64| {
        let mut h = flat(&FIVE[..3]);
        let slot = h.provider("feed.a").slots.iter_mut().rev().nth(11).unwrap();
        let mut new = slot.revs[0].clone();
        assert!(new.known() < known);
        (new.record.first_known_at.ms, new.record.revision, new.level) = (known, 1, Some((BASE + by).into()));
        slot.revs.push(new);
        h.kinds()
    };
    const FAULT: [&str; 1] = ["provider_incident/historical_correction"];
    let hold = 10 * TICK;
    assert_eq!(corrected(NOW - hold, USUAL + 1), FAULT);
    assert_eq!(corrected(NOW - hold - 1, USUAL + 1), NONE);
    assert_eq!(corrected(NOW - hold, USUAL), NONE);
}
#[test]
fn an_answer_as_complete_and_as_precise_as_usual_is_no_fault() {
    let mut h = flat(&FIVE[..3]);
    h.feed("feed.a").complete_ppm = Some(990_000);
    for (share, want) in [(990_000, NONE[0]), (989_999, "provider_incident/incomplete")] {
        back(&mut h, "feed.a", 0).complete_ppm = Some(share);
        assert_eq!(h.kinds(), [want]);
    }
    // With 18 decimals one rounding step is 1, and that is one part per million of the level.
    let mut h = flat(&FIVE[..3]);
    back(&mut h, "feed.a", 0).record.decimals = 18;
    for (usual, distance, fault) in [(18, 1, false), (19, 1, true), (19, 2, false)] {
        h.feed("feed.a").decimals = Some(usual);
        h.subject().divergence_ppm = Some(distance);
        assert_eq!(h.kinds().contains(&"provider_incident/precision_change".to_owned()), fault, "{usual} {distance}");
    }
}
fn aside(known: i64, first: i64, height: Option<i64>) -> Aside {
    Aside { cite: Ref { id: "aside".into(), digest: "0".repeat(64) }, known, first, height }
}
#[test]
fn a_wrong_clock_has_to_be_newer_than_the_newest_good_reading() {
    let mut h = flat(&FIVE[..3]);
    let good = back(&mut h, "feed.a", 0).known();
    for (known, want) in [(good, NONE[0]), (good + 1, "provider_incident/timestamp_error")] {
        h.provider("feed.a").suspects = vec![aside(known, known, None)];
        assert_eq!(h.kinds(), [want]);
    }
}
#[test]
fn a_repeat_one_tick_later_from_the_newest_block_is_no_duplicate() {
    let mut h = flat(&FIVE[..3]);
    h.feed("feed.a").repeats = 0;
    let top = h.sources().map(|s| s.head.last().unwrap().top).max().unwrap();
    let n = usize::try_from(h.config.repeat_limit).unwrap();
    const TWICE: &str = "provider_incident/duplicate_delivery";
    for (later, height, copies, want) in [(TICK, top, n, NONE[0]), (TICK - 1, top, n, TWICE), (TICK - 1, top, n - 1, NONE[0]), (TICK, top - 1, n, TWICE)] {
        h.provider("feed.a").repeats = vec![aside(NOW, NOW - later, Some(height)); copies];
        assert_eq!(h.kinds(), [want], "{later} {height} {copies}");
    }
}

// Whose fault it is.

fn other_unit(h: &mut Held, name: &str) {
    back(h, name, 0).record.unit = "unit.other".into();
}
const UNIT: &str = "provider_incident/unit_change";
#[test]
fn one_faulty_feed_without_a_known_upstream_is_still_named() {
    let mut h = flat(&FIVE[..3]);
    h.cal.upstreams.insert("net.synthetic|provider:feed.a".into(), None);
    other_unit(&mut h, "feed.a");
    assert_eq!(h.kinds(), [UNIT]);
    other_unit(&mut h, "feed.b");
    assert_eq!(h.kinds(), ["unknown/lineage_unknown"]);
}
#[test]
fn a_feed_that_reports_no_activity_is_healthy_and_one_that_never_answered_is_not() {
    let sure = |f: &dyn Fn(&mut Held)| {
        let mut h = flat(&FIVE[..3]);
        other_unit(&mut h, "feed.a");
        f(&mut h);
        named(&h.say(), UNIT).certainty
    };
    assert_eq!(sure(&|_| ()), Some(Certainty::High));
    assert_eq!(sure(&|h| silent(h, "feed.b")), Some(Certainty::High));
    // One failed answer and nothing before it is neither a fault nor a sign of health.
    let once = |h: &mut Held| {
        all(h, "feed.b", |c| (c.level, c.record.value, c.record.status) = (None, None, Status::Unavailable));
        let slots = &mut h.provider("feed.b").slots;
        slots.drain(..slots.len() - 1);
    };
    assert_eq!(sure(&once), Some(Certainty::Limited));
}
#[test]
fn a_chain_that_moves_shows_that_both_feeds_of_one_upstream_went_silent() {
    let mut h = flat(&[("feed.a", "up.one"), ("feed.d", "up.one")]);
    ["feed.a", "feed.d"].into_iter().for_each(|f| h.feed(f).silence_ms = Some(0));
    let v = h.say();
    assert_eq!(h.kinds().len(), 1);
    assert_eq!((v.finding.category.to_string().as_str(), v.finding.providers.len()), ("shared_upstream_failure", 2));
    assert_eq!(ids(&v.finding, "chain_head").len(), 2);
}

// What is no longer stored.

#[test]
fn a_verdict_says_when_it_needed_more_than_is_stored() {
    let short = |n: usize, lost: Option<i64>| {
        let mut h = flat(&FIVE[..2]);
        let p = h.provider("feed.a");
        p.slots.drain(..p.slots.len() - n);
        p.lost.slots = lost;
        let (v, evicted) = h.judged(NOW);
        let Features::Present(m) = &v.features["feed.a"] else { panic!("absent") };
        (m.deviation_ppm, evicted)
    };
    // The usual level needs the 12 readings before the newest one.
    assert_eq!([short(13, Some(0)), short(13, None)], [(Some(0), false); 2]);
    assert_eq!([short(12, Some(0)), short(12, None)], [(None, true), (None, false)]);
}
#[test]
fn a_dropped_event_matters_for_exactly_the_hold() {
    let hold = 10 * TICK;
    for (when, want) in [(NOW - hold, true), (NOW - hold - 1, false)] {
        let mut h = flat(&FIVE[..2]);
        h.provider("feed.a").lost.sides = Some(when);
        assert_eq!(h.judged(NOW).1, want);
    }
}
#[test]
fn dropped_heads_and_upstreams_matter_only_when_nothing_newer_is_known() {
    for which in 0..3 {
        let mut h = quiet();
        h.chain().sources.get_mut("node.x").unwrap().lost[which] = Some(0);
        assert!(!h.judged(NOW).1, "list {which}: newer ones are stored");
        let s = h.chain().sources.get_mut("node.x").unwrap();
        match which {
            0 => s.head.clear(),
            1 => s.finalized.clear(),
            _ => s.claims.clear(),
        }
        assert!(h.judged(NOW).1, "list {which}");
        h.chain().sources.get_mut("node.x").unwrap().lost[which] = None;
        assert!(!h.judged(NOW).1, "list {which}: nothing was dropped");
    }
}
#[test]
fn a_final_block_that_an_unrelated_reorganization_replaced_is_not_cited() {
    let mut h = flat(&FIVE[..2]);
    let hash = back(&mut h, "feed.a", 1).record.block.as_ref().unwrap().hash.clone();
    let r = |id: &str, hash: String| Reorg {
        cite: Ref { id: id.into(), digest: "0".repeat(64) },
        known: NOW - 1,
        eff: NOW - 1,
        source: "replay.local".into(),
        upstream: None,
        basis: Basis::Linked,
        orphaned: vec![hash],
    };
    let last = h.sources().next().unwrap().finalized.last().unwrap().hash.clone();
    assert_ne!(last, hash);
    h.chain().reorgs = vec![r("r.reading", hash.clone()), r("r.final", last.clone())];
    assert_eq!(h.kinds(), ["chain_incident/reorganization"]);
    h.chain().reorgs[0].orphaned = vec![hash, last];
    assert_eq!(h.kinds(), ["chain_incident/finalized_block_replaced"]);
}
#[test]
fn without_a_known_distance_nobody_disagrees_and_two_movers_need_no_excuse() {
    const SCALE: [&str; 1] = ["insufficient_evidence/no_comparison_scale"];
    let mut h = flat(&FIVE[..2]);
    h.subject().divergence_ppm = None;
    assert_eq!(h.kinds(), SCALE);
    shift(&mut h, "feed.b", 10 * USUAL);
    assert_eq!(h.kinds(), SCALE);
    // Both moved, and neither has read near the other.
    ["feed.a", "feed.b"].into_iter().for_each(|f| shift(&mut h, f, 0));
    ["feed.a", "feed.b"].into_iter().for_each(|f| set(&mut h, f, 0, USUAL + 1));
    time(&mut h, "feed.b", 0, T - TICK / 2 - 1);
    assert_eq!(h.kinds(), SCALE);
}
#[test]
fn a_source_with_too_little_history_does_not_contradict_one_with_the_same_level() {
    let mut h = flat(&FIVE[..2]);
    h.feed("feed.b").sufficient = false;
    let v = h.say();
    assert_eq!((h.kinds(), valid(&v)), (NONE.map(str::to_owned).to_vec(), Some(("feed.a", 0))));
    // Another level is a contradiction, and then neither value stands.
    shift(&mut h, "feed.b", USUAL + 1);
    assert_eq!(valid(&h.say()), None);
}
