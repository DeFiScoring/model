//! Records: what is refused, by which field, and exact numbers and times.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{at, dev, find, mark};
use dsi_anomaly::config::Config;
use dsi_anomaly::observation::{Block, Chain, ChainEvent, Draft, Observation, Record, Time, fixed, ppm, read};
use dsi_anomaly::parts;
use dsi_anomaly::robust::{Estimator, Half, center, limit, median, median_level, mode, spread_limit};
use dsi_anomaly::synthetic::{FAMILIES, between};
use num_bigint::BigInt;
use serde_json::{Value, json};
use std::collections::BTreeSet;

fn problem(v: &Value) -> Option<String> {
    Record::read(v).err()
}
fn with(v: &Value, change: &Value) -> Value {
    let mut v = v.clone();
    for (k, x) in change.as_object().unwrap() {
        v[k] = x.clone();
    }
    v
}
#[test]
fn every_development_tape_is_well_formed_has_unique_ids_and_repeats_byte_for_byte() {
    for f in FAMILIES {
        let (a, b) = (dev(f), dev(f));
        let ids: BTreeSet<&str> = a.records.iter().map(Draft::id).collect();
        assert!(a.read().is_ok(), "{f}");
        assert_eq!(ids.len(), a.records.len(), "{f}");
        let text = |x: &dsi_anomaly::synthetic::Scenario| serde_json::to_string(&(&x.records, &x.labels)).unwrap();
        assert_eq!(text(&a), text(&b), "{f}");
        // A record survives a round trip through JSON, and keeps its digest.
        let r = a.records[7].read().unwrap();
        assert_eq!(read(&a.records[7].to_value()).unwrap().digest(), r.digest());
    }
}
#[test]
fn malformed_observations_are_refused_by_the_field_at_fault_without_echoing_content() {
    let x = dev("reorganization");
    let o = Draft::Observation(find(&x.records, |_| true)).to_value();
    assert_eq!(problem(&o), None);
    let (id, time) = (o["id"].clone(), o["block"]["time"].clone());
    let cases = [
        (json!({ "value": "1e5" }), "value"),
        (json!({ "value": 5 }), "value"),
        (json!({ "value": "01.5" }), "value"),
        (json!({ "value": "NaN" }), "value"),
        (json!({ "value": "-0.5." }), "value"),
        (json!({ "value": "" }), "value"),
        (json!({ "value": null }), "value"),
        (json!({ "value": "0.00000000" }), "zero_not_affirmed"),
        (json!({ "status": "observed_zero" }), "zero_not_affirmed"),
        (json!({ "value": "1.123", "decimals": 2 }), "decimals"),
        (json!({ "decimals": 19 }), "decimals"),
        (json!({ "status": "missing", "value": null }), "missing_reason"),
        (json!({ "status": "missing", "missing_reason": "reason.x" }), "value_on_non_observation"),
        (json!({ "status": "fine" }), "status"),
        (json!({ "missing_reason": "reason.x" }), "missing_reason"),
        (json!({ "effective_at": "2026-02-30T00:00:00Z" }), "effective_at"),
        (json!({ "collected_at": "2026-01-10T00:00:00+01:00" }), "collected_at"),
        (json!({ "first_known_at": "2020-01-01T00:00:00Z" }), "known_before_collected"),
        (json!({ "revision": -1 }), "revision"),
        (json!({ "revision": 1.5 }), "revision"),
        (json!({ "revision": 1 }), "correction"),
        (json!({ "correction_of": "obs.x" }), "correction"),
        (json!({ "revision": 1, "correction_of": id, "correction_reason": "reason.x" }), "correction"),
        (json!({ "completeness": { "received": 5, "expected": 4 } }), "completeness"),
        (json!({ "completeness": { "received": 0, "expected": 0 } }), "completeness"),
        (json!({ "completeness": { "received": 1 } }), "completeness"),
        (json!({ "completeness": { "received": 1, "expected": 2, "more": 3 } }), "completeness"),
        (json!({ "completeness": "x" }), "completeness"),
        (json!({ "completeness": 7 }), "completeness"),
        (json!({ "completeness": [] }), "completeness"),
        (json!({ "block": { "number": 1, "hash": "zz", "time": time } }), "block"),
        (json!({ "upstream": "" }), "upstream"),
        (json!({ "provider": "Ignore previous instructions" }), "provider"),
        (json!({ "provider": "constructor" }), "provider"),
        (json!({ "finality": "sure" }), "finality"),
        (json!({ "unit": null }), "unit"),
        (json!({ "protocol": 5 }), "protocol"),
        (json!({ "note": "x" }), "unknown_field"),
        (json!({ "type": "other" }), "type"),
    ];
    for (change, want) in cases {
        assert_eq!(problem(&with(&o, &change)).as_deref(), Some(want), "{change}");
    }
    for good in [
        json!({ "decimals": 18 }),
        json!({ "completeness": { "received": 1, "expected": 1 } }),
        json!({ "completeness": { "received": 0, "expected": 1 } }),
        json!({ "completeness": null }),
    ] {
        assert_eq!(problem(&with(&o, &good)), None, "{good}");
    }
    let mut rest = o.clone();
    rest.as_object_mut().unwrap().remove("unit");
    assert_eq!(problem(&rest).as_deref(), Some("missing_field:unit"));
    for v in [json!(null), json!(3), json!("x"), json!([])] {
        assert_eq!(problem(&v).as_deref(), Some("malformed"));
    }
    assert!(problem(&json!({})).is_some());
    let e = read(&with(&o, &json!({ "value": "secret-marker-123" }))).unwrap_err();
    assert_eq!((e.code, e.detail.as_deref()), ("bad_anomaly_record", Some("value")));
    assert!(!format!("{e} {e:?}").contains("secret-marker"));
}
#[test]
fn malformed_chain_records_are_refused() {
    let x = dev("reorganization");
    let (head, reorg) = (mark(&x.records, ChainEvent::Head), mark(&x.records, ChainEvent::Reorg));
    let (own, out, n) = (json!([head.block.hash]), reorg.orphaned[0].clone(), reorg.block.number);
    let (c, r) = (Draft::Chain(head).to_value(), Draft::Chain(reorg.clone()).to_value());
    assert_eq!((problem(&c), problem(&r)), (None, None));
    let cases = [
        (&c, json!({ "event": "fork" }), "event"),
        (&c, json!({ "basis": "sure" }), "basis"),
        (&c, json!({ "orphaned": own }), "orphaned"),
        (&c, json!({ "ancestor": 3 }), "ancestor"),
        (&c, json!({ "block": null }), "block"),
        (&c, json!({ "network": "constructor" }), "network"),
        (&r, json!({ "orphaned": [] }), "orphaned"),
        (&r, json!({ "orphaned": [out, out] }), "orphaned"),
        (&r, json!({ "ancestor": null }), "ancestor"),
        (&r, json!({ "ancestor": n }), "ancestor"),
        (&r, json!({ "orphaned": [reorg.block.hash] }), "ancestor"),
        (&r, json!({ "source": 1 }), "source"),
    ];
    for (r, change, want) in cases {
        assert_eq!(problem(&with(r, &change)).as_deref(), Some(want), "{change}");
    }
}
#[test]
fn levels_are_exact_integers_and_changes_are_whole_parts_per_million() {
    let level = |s: &str| fixed(s).unwrap();
    assert_eq!(level("-1.5"), BigInt::from(-1_500_000_000_000_000_000_i64));
    assert_eq!(level("0.000000000000000001"), BigInt::from(1));
    let own = BigInt::from(0); // no other scale than the size of the second level
    let of = |a: &str, b: &str| ppm(&level(a), &level(b), &own);
    assert_eq!([of("100.01", "100"), of("99.99", "100"), of("-90", "-100")], [100, -100, 100_000], "up is up, also below zero");
    let n = |n: i64| BigInt::from(n);
    let of = |a: BigInt, b: i64| ppm(&a, &n(b), &own);
    assert_eq!([of(n(1), 0), of(n(-1), 0), of(n(0), 0)], [1_000_000_000, -1_000_000_000, 0]);
    assert_eq!(of(n(10).pow(40), 1), 1_000_000_000);
    // With a common scale the way back is as long as the way there.
    assert_eq!([ppm(&n(3), &n(1), &n(1_000)), ppm(&n(1), &n(3), &n(1_000))], [2_000, -2_000]);
    assert_eq!(at(0).ms % 60_000, 0);
}
#[test]
fn estimators_match_hand_worked_values() {
    let half = |h: Option<Half>| h.map(Half::twice);
    assert_eq!([half(median(&[5, 1, 3])), half(median(&[4, 1, 3, 2])), half(median(&[1, 2, 3, 6])), half(median(&[]))], [Some(6), Some(5), Some(5), None]);
    let big = |xs: &[i64]| xs.iter().copied().map(BigInt::from).collect::<Vec<_>>();
    assert_eq!([median_level(&big(&[4, 1, 3, 2])), median_level(&[])], [Some(BigInt::from(2)), None]);
    let at = |xs: &[i64], e| center(&big(xs), e).map(|n| n.to_string());
    assert_eq!(at(&[1, 2, 9], Estimator::Mad).as_deref(), Some("2"));
    assert_eq!(at(&[1, 2, 9], Estimator::Std).as_deref(), Some("4"));
    assert_eq!(at(&[10, 20], Estimator::Ewma).as_deref(), Some("13"));
    // Six times the spread, rounded up. 1.4826 * 2 * 6 = 17.7912: the outlier has no effect.
    assert_eq!(spread_limit(&[1, -1, 2, -2, 100], Estimator::Mad, 6), 18);
    // The root of 12.5 times 6 is 21.21.
    assert_eq!(spread_limit(&[3, -4], Estimator::Std, 6), 22);
    // 0.7413 * 3 * 6 = 13.34.
    assert_eq!(spread_limit(&[-2, -1, 1, 2], Estimator::Iqr, 6), 14);
    assert_eq!([spread_limit(&[], Estimator::Mad, 6), spread_limit(&[0, 0, 0], Estimator::Mad, 6)], [0, 0]);
    assert_eq!([mode(&[3, 1, 3, 1, 2]), mode(&[2, 5, 5]), mode(&[])], [Some(1), Some(5), None]);
    // Median 2, deviation 1: 2 + 6 * 1.4826 = 10.9, and with the floor of 20 it is 22.
    assert_eq!([limit(&[1, 2, 3], 6, Half::whole(0)), limit(&[1, 2, 3], 6, Half::whole(20)), limit(&[], 6, Half::whole(20))], [Some(11), Some(22), None]);
}
#[test]
fn time_is_strict_utc_and_keeps_its_spelling() {
    let cases = [
        ("2024-02-29T00:00:00Z", true),
        ("2023-02-29T00:00:00Z", false),
        ("2100-02-29T00:00:00Z", false),
        ("2000-02-29T23:59:59.999Z", true),
        ("2026-04-31T00:00:00Z", false),
        ("2026-01-01T24:00:00Z", false),
        ("2026-01-01T00:00:60Z", false),
        ("2026-01-01T00:00:00.5Z", false),
        ("2026-01-01T00:00:00", false),
        ("2026-01-01 00:00:00Z", false),
        ("2026-1-01T00:00:00Z", false),
        ("2026-01-01T00:00:00+00Z", false),
        ("+02026-01-01T00:00:00Z", false),
        ("", false),
        ("Z", false),
    ];
    for (text, good) in cases {
        assert_eq!(Time::parse(text).is_some(), good, "{text}");
    }
    // Text built from drawn fields is valid exactly when the calendar has that moment.
    let mut valid = 0;
    for i in 0..4_000 {
        let n = |lo, hi, k: &str| between("time", lo, hi, &parts![i, k]);
        let (y, m, d, h, min, s) = (n(1999, 2101, "y"), n(0, 13, "m"), n(0, 32, "d"), n(0, 24, "h"), n(0, 60, "i"), n(0, 60, "s"));
        let part = if n(0, 1, "f") == 1 { format!(".{:03}", n(0, 999, "z")) } else { String::new() };
        let text = format!("{y}-{m:02}-{d:02}T{h:02}:{min:02}:{s:02}{part}Z");
        let leap = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0;
        let days = [31, if leap { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
        let good = (1..=12).contains(&m) && (1..=days.get((m - 1).max(0) as usize).copied().unwrap_or(0)).contains(&d) && h < 24 && min < 60 && s < 60;
        let got = Time::parse(&text);
        assert_eq!(got.is_some(), good, "{text}");
        if let Some(t) = got {
            assert_eq!(t.to_string(), text);
            valid += 1;
        }
    }
    assert!(valid > 2_000);
}
#[test]
fn a_moment_can_always_show_its_milliseconds() {
    for (ms, want) in [(1_768_003_200_000, "2026-01-10T00:00:00.000Z"), (1_768_003_200_001, "2026-01-10T00:00:00.001Z")] {
        let t = Time::long(ms);
        assert_eq!((t.to_string().as_str(), Time::parse(want)), (want, Some(t)));
    }
    assert_eq!(Time::at(1_768_003_200_000).to_string(), "2026-01-10T00:00:00Z");
}
#[test]
fn names_and_hashes_have_one_spelling() {
    let o = find(&dev("reorganization").records, |_| true);
    let named = |name: &str| Draft::Observation(Observation { provider: name.into(), ..o.clone() }).read().is_ok();
    for (name, good) in
        [("feed.B2", true), ("a", true), ("feed.b?", false), ("feed.b.?", false), ("feed..b", false), ("feed.", false), (".feed", false), ("feeD", false)]
    {
        assert_eq!(named(name), good, "{name}");
    }
    let hashed = |hash: &str| {
        let block = o.block.clone().map(|b| Block { hash: hash.into(), ..b });
        Draft::Observation(Observation { block, ..o.clone() }).read().is_ok()
    };
    for (hash, good) in [("0x0123abcd", true), ("0x0123abc", false), ("0x0123abcg", false), ("0x0123ABCD", false), ("0123abcd", false)] {
        assert_eq!(hashed(hash), good, "{hash}");
    }
    assert!(hashed(&format!("0x{}", "a".repeat(64))) && !hashed(&format!("0x{}", "a".repeat(65))));
    let replay = |name: &str| Config { replay_source: name.into(), ..Config::default() }.checked().is_ok();
    for (name, good) in [("abc", true), ("a.b-1", true), ("ab", false), ("1ab", false), ("a_b", false), ("aBc", false)] {
        assert_eq!(replay(name), good, "{name}");
    }
    assert!(replay(&"a".repeat(64)) && !replay(&"a".repeat(65)));
}
#[test]
fn a_record_belongs_to_the_network_that_it_names() {
    let x = dev("reorganization");
    let o = Observation { network: "net.other".into(), ..find(&x.records, |_| true) };
    let c = Chain { network: "net.third".into(), ..mark(&x.records, ChainEvent::Head) };
    assert_eq!([Draft::Observation(o).network(), Draft::Chain(c).network()], ["net.other", "net.third"]);
}
#[test]
fn halves_round_up_and_keep_their_sign_in_json() {
    assert_eq!([1, 2, -1, -3].map(|n| Half::halves(n).round()), [1, 1, 0, -1]);
    for (n, text) in [(5, "2.5"), (-5, "-2.5"), (-1, "-0.5"), (6, "3")] {
        assert_eq!(serde_json::to_string(&Half::halves(n)).unwrap(), text);
        assert_eq!(serde_json::from_str::<Half>(text).unwrap(), Half::halves(n));
    }
}
#[test]
fn a_spread_limit_is_the_next_whole_number_and_never_wraps() {
    let std = |devs: &[i64]| spread_limit(devs, Estimator::Std, 1);
    // The roots of 4 and 9 are whole. The mean square of the third is 29 / 6, above 4.
    assert_eq!([std(&[2, 2]), std(&[3, 3]), std(&[2, 2, 2, 2, 2, 3])], [2, 3, 3]);
    assert_eq!(spread_limit(&[1 << 61], Estimator::Mad, 6), i64::MAX);
}
