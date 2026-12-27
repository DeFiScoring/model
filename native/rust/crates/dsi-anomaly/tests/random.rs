//! Random damage to a tape: nothing crashes, every record is accounted for, a
//! restart changes nothing, and memory stays inside the limits.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Started, listener, live, seeded, started_with};
use dsi_anomaly::engine::{Engine, Pushed};
use dsi_anomaly::observation::Record;
use dsi_anomaly::state::LIMITS;
use dsi_anomaly::synthetic::{FAMILIES, TICK};
use dsi_replay::prng::Prng;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

fn pick<'a, T>(g: &mut Prng, xs: &'a [T]) -> &'a T {
    &xs[usize::try_from(g.int(0, i64::try_from(xs.len()).unwrap() - 1).unwrap()).unwrap()]
}
/// Changes one field to something that is wrong, hostile or only unusual.
fn damage(g: &mut Prng, r: &Value, other: &Value) -> Value {
    let mut r = r.clone();
    let keys: Vec<String> = r.as_object().unwrap().keys().cloned().collect();
    let key = pick(g, &keys).clone();
    let odd = [
        json!(null),
        json!(0),
        json!(-1),
        json!(1.5),
        json!(i64::MAX),
        json!(""),
        json!("0"),
        json!("constructor"),
        json!("999999999999999999999999999999.99999999"),
        json!("-0.00000001"),
        json!("1970-01-01T00:00:00Z"),
        json!("9999-12-31T23:59:59.999Z"),
        json!([]),
        json!({}),
        other[&key].clone(),
    ];
    r[&key] = pick(g, &odd).clone();
    r
}
fn damaged(family: &str, seed: u64) {
    let mut g = Prng::new(seed);
    let x = seeded(family, "test-1");
    let rows: Vec<Value> = live(&x).iter().map(|r| r.to_value()).collect();
    let mut order: Vec<Value> = vec![];
    for r in &rows {
        match g.int(0, 19).unwrap() {
            0 => {}
            1 => order.extend([r.clone(), r.clone()]),
            2..=4 => {
                let other = pick(&mut g, &rows).clone();
                order.push(damage(&mut g, r, &other));
            }
            5 => {
                let i = usize::try_from(g.int(0, i64::try_from(order.len()).unwrap()).unwrap()).unwrap();
                order.insert(i, r.clone());
            }
            _ => order.push(r.clone()),
        }
    }
    let over = json!({ "max_buffer": 400, "max_subjects": 4 });
    // The same input twice: once in one go, once with restarts at random points.
    let restarts: BTreeSet<usize> = (0..4).map(|_| usize::try_from(g.int(0, i64::try_from(order.len()).unwrap() - 1).unwrap()).unwrap()).collect();
    let go = |restarts: &BTreeSet<usize>| {
        let mut s = started_with(&x, &over);
        let mut answers: BTreeMap<String, u64> = BTreeMap::new();
        for (i, r) in order.iter().enumerate() {
            if restarts.contains(&i) {
                let saved = s.engine.snapshot().unwrap();
                let Started { heard, calibration, config, .. } = s;
                let engine = Engine::restore(calibration.clone(), config.clone(), &saved, listener(&heard)).unwrap();
                s = Started { engine, heard, calibration, config };
            }
            let answer = match s.engine.push_value(r).unwrap() {
                Pushed::Refused(why) => why,
                Pushed::Accepted => "accepted".into(),
                Pushed::Repeat => "repeat".into(),
            };
            assert_eq!(Record::read(r).is_err(), answer.starts_with("malformed:"), "{answer}");
            *answers.entry(answer).or_default() += 1;
            let size = s.engine.size();
            assert!(size.buffer <= 400 && size.subjects <= 4 && size.slots <= 4 * LIMITS.providers * LIMITS.slots);
        }
        // A record with a wrong time may have moved the clock beyond the end of the tape.
        let end = x.end.ms.max(s.engine.decided().ms) + 5 * TICK;
        s.engine.advance(dsi_anomaly::observation::Time::at(end)).unwrap();
        assert_eq!(s.engine.size().buffer, 0);
        let stats = s.engine.stats().clone();
        let refused: u64 = stats.refused.values().sum();
        assert_eq!(stats.received, u64::try_from(order.len()).unwrap());
        let waiting = answers.get("repeat").copied().unwrap_or(0);
        assert_eq!(stats.received, stats.applied + waiting + refused, "every record is accounted for");
        (s.engine.digest().to_owned(), stats, answers, s.heard.take())
    };
    let (whole, cut) = (go(&BTreeSet::new()), go(&restarts));
    assert!(whole == cut, "{family} {seed}: a restart at {restarts:?} changed the result");
    assert!(whole.2.keys().any(|k| k.starts_with("malformed:")) && !whole.3.is_empty());
}
#[test]
fn random_damage_crashes_nothing_loses_no_record_and_restarts_give_the_same_result() {
    for (seed, family) in (0..).zip(FAMILIES.iter().step_by(4)) {
        damaged(family, seed);
    }
}
