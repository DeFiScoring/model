//! Translated from `test/domain/replay/lib.test.mjs`, plus the byte rules of the digest.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_replay::canonical::{canonical, compare, digest, whole, write_str};
use dsi_replay::evidence::{independence, instant, to_text};
use dsi_replay::prng::{Prng, for_all, shrink_list};
use dsi_replay::rational::{Rat, Rounding::*};
use num_bigint::BigInt;
use serde_json::{Value, json};
use std::cmp::Ordering;

fn x(n: i64, d: i64) -> Rat {
    Rat::new(n, d).unwrap()
}
fn p(s: &str) -> Rat {
    Rat::parse(s).unwrap()
}

#[test]
fn rationals_normal_form_parsing_and_refusals() {
    assert_eq!(x(6, -8).to_string(), "-3/4");
    assert_eq!(p("-1.250").to_string(), "-5/4");
    assert_eq!(p("10/4").to_string(), "5/2");
    assert_eq!(p("-10/4").to_string(), "-5/2");
    assert_eq!(x(0, -5).to_string(), "0");
    for bad in ["1e5", "", " 1", ".5", "1.", "+1", "NaN", "1/-2", "--1", "-", "1/", "/2", "1.2.3", "1.5/2", "0x10", "1_000", "١", "1\n"] {
        assert_eq!(Rat::parse(bad).unwrap_err().code, "rational_parse_invalid", "{bad:?}");
    }
    assert_eq!(Rat::parse("1/0").unwrap_err().code, "rational_zero_denominator");
    assert_eq!(Rat::new(1, 0).unwrap_err().code, "rational_zero_denominator");
    assert_eq!(Rat::one().div(&Rat::zero()).unwrap_err().code, "rational_zero_denominator");
}

#[test]
fn rounding_modes_on_both_signs_and_at_ties() {
    let all = |mode, xs: &[(i64, i64)]| xs.iter().map(|(n, d)| x(*n, *d).round(mode)).collect::<Vec<_>>();
    let ints = |xs: &[i64]| xs.iter().map(|n| BigInt::from(*n)).collect::<Vec<_>>();
    assert_eq!(all(Floor, &[(7, 2), (-7, 2), (4, 1)]), ints(&[3, -4, 4]));
    assert_eq!(all(Ceil, &[(7, 2), (-7, 2), (4, 1)]), ints(&[4, -3, 4]));
    assert_eq!(all(HalfUp, &[(1, 2), (-1, 2), (1, 3), (5, 3)]), ints(&[1, -1, 0, 2]));
    assert_eq!(x(-1, 3).to_fixed(2, Floor), "-0.34");
    assert_eq!(x(1, 200).to_fixed(2, HalfUp), "0.01");
    assert_eq!(x(7, 2).to_fixed(0, Ceil), "4");
    assert_eq!(Rat::zero().to_fixed(2, Floor), "0.00");
    assert_eq!(p("-0.001").to_fixed(2, HalfUp), "0.00", "zero has no sign");
    assert_eq!(p("-12.345").to_fixed(2, Ceil), "-12.34");
}

#[test]
fn rationals_obey_field_laws() {
    let generate = |r: &mut Prng| {
        let mut one = || Rat::new(r.int(-1000, 1000).unwrap(), r.int(1, 1000).unwrap()).unwrap();
        [one(), one(), one()]
    };
    for_all(61, 400, generate, |[a, b, c]| {
        let near = |r: &Rat| (r.to_f64() - r.numer().to_string().parse::<f64>().unwrap() / r.denom().to_string().parse::<f64>().unwrap()).abs();
        let laws = [
            a * &(b + c) == a * b + a * c,
            &(a + b) - b == *a,
            b.is_zero() || &a.div(b).unwrap() * b == *a,
            a.cmp(b) == b.cmp(a).reverse(),
            a.clone().min(b.clone()) <= a.clone().max(b.clone()),
            Rat::int(a.round(Floor)) <= *a && a - &Rat::int(a.round(Floor)) < Rat::one(),
            near(a) < 1e-12,
        ];
        laws.iter().position(|ok| !ok).map_or(Ok(()), |i| Err(format!("law {i}")))
    });
}

#[test]
fn display_doubles_are_close_at_extreme_sizes() {
    let ten = |e| BigInt::from(10).pow(e);
    assert_eq!(Rat::new(ten(400) * 3, ten(400)).unwrap().to_f64(), 3.0);
    assert!((Rat::new(1, ten(30)).unwrap().to_f64() / 1e-30 - 1.0).abs() < 1e-12);
    assert_eq!(Rat::int(BigInt::from(-3) << 200).to_f64(), -3.0 * f64::from(2).powi(200), "a large number that a double holds exactly");
    assert_eq!(Rat::int(ten(400)).to_f64(), f64::INFINITY);
    assert_eq!(Rat::new(1, ten(400)).unwrap().to_f64(), 0.0);
    assert!((Rat::new(-1, ten(310)).unwrap().to_f64() / -1e-310 - 1.0).abs() < 1e-12, "below the smallest normal double");
    assert_eq!(x(-1, 2).to_f64(), -0.5);
}

#[test]
fn equal_values_compare_equal() {
    let (a, b) = (p("1/2"), p("0.50"));
    assert_eq!((a.cmp(&b), a < b, a == b, a == p("1/3"), a == p("3/2")), (Ordering::Equal, false, true, false, false));
}

#[test]
fn generator_matches_the_published_vectors_and_stays_in_range() {
    let mut r = Prng::new(1_234_567);
    assert_eq!([r.next_u64(), r.next_u64(), r.next_u64()], [6_457_827_717_110_365_317, 3_203_168_211_198_807_973, 9_817_491_932_198_370_423]);
    let mut q = Prng::new(5);
    let seen: std::collections::BTreeSet<i64> = (0..300).map(|_| q.int(-1, 2).unwrap()).collect();
    assert_eq!(seen.into_iter().collect::<Vec<_>>(), [-1, 0, 1, 2]);
    assert_eq!(q.int(2, 1).unwrap_err().code, "empty_range");
    assert_eq!(q.big(&2.into(), &1.into()).unwrap_err().code, "empty_range");
    let xs: Vec<f64> = (0..20_000).map(|_| q.normal()).collect();
    assert!((xs.iter().sum::<f64>() / 20_000.0).abs() < 0.03);
    assert!((xs.iter().map(|x| x * x).sum::<f64>() / 20_000.0 - 1.0).abs() < 0.05);
    let mut four = [1, 2, 3, 4];
    q.shuffle(&mut four);
    four.sort_unstable();
    assert_eq!(four, [1, 2, 3, 4]);
    let (mut a, mut b) = (Prng::new(9), Prng::new(9));
    for (lo, hi) in [(0, 0), (-5, 5), (0, i64::MAX), (i64::MIN, i64::MAX), (7, 1 << 40)] {
        assert_eq!(BigInt::from(a.int(lo, hi).unwrap()), b.big(&lo.into(), &hi.into()).unwrap(), "both ways give one sequence");
    }
    let wide = BigInt::from(1) << 200u32;
    assert!((0..50).all(|_| {
        let v = a.big(&-&wide, &wide).unwrap();
        v >= -&wide && v <= wide
    }));
}

#[test]
fn shrinking_removes_blocks_and_single_items() {
    assert_eq!(shrink_list(&[1, 9, 2, 7, 3, 4], |v| v.contains(&9) && v.contains(&4)), [9, 4]);
    assert_eq!(shrink_list(&[1], |_| true), [0; 0]);
    assert!(shrink_list(&[1, 2, 3, 4], |v| v.len() % 2 == 0).is_empty(), "no single item can go");
    let mut runs = 0;
    for_all(
        1,
        7,
        |_| 1,
        |_| {
            runs += 1;
            Ok(())
        },
    );
    assert_eq!(runs, 7);
}

#[test]
#[should_panic(expected = "property failed: seed=1 case=")]
fn a_property_that_fails_names_its_seed_and_case() {
    for_all(1, 50, |r| r.int(0, 9).unwrap(), |x| if *x < 9 { Ok(()) } else { Err("nine".into()) });
}

#[test]
fn times_are_strict_utc() {
    let ms = |s| instant(s).unwrap();
    assert_eq!(ms("2026-01-01T00:00:00.5Z") - ms("2026-01-01T00:00:00Z"), 500);
    assert_eq!(ms("2026-01-01T00:00:00.05Z") - ms("2026-01-01T00:00:00Z"), 50);
    assert_eq!(ms("2026-01-01T00:00:00Z"), ms("2026-01-01T00:00:00.000Z"));
    assert_eq!((ms("1970-01-01T00:00:00Z"), ms("2024-02-29T23:59:59.999Z"), ms("1969-12-31T23:59:59Z")), (0, 1_709_251_199_999, -1000));
    let bad = [
        "2026-02-30T00:00:00Z",
        "2025-02-29T00:00:00Z",
        "1900-02-29T00:00:00Z",
        "2026-01-01",
        "2026-01-01T00:00:00+01:00",
        "2026-01-01T00:00:00+00:00",
        "5",
        "",
        "2026-01-01T24:00:00Z",
        "2026-01-01T00:00:00",
        "2026-13-01T00:00:00Z",
        "2026-00-01T00:00:00Z",
        "2026-01-00T00:00:00Z",
        "2026-01-01T00:60:00Z",
        "2026-01-01T00:00:60Z",
        "2026-01-01T00:00:00.Z",
        "2026-01-01T00:00:00.1234Z",
        "2026-01-01t00:00:00Z",
        "2026-01-01T00:00:00z",
        " 2026-01-01T00:00:00Z",
        "2026-01-01T00:00:0 Z",
        "+026-01-01T00:00:00Z",
        "2026-01-01T00:00:00,5Z",
        "２026-01-01T00:00Z",
    ];
    for s in bad {
        assert_eq!(instant(s).unwrap_err().code, "invalid_instant", "{s:?}");
    }
}

#[test]
fn a_moment_has_one_spelling() {
    assert_eq!(to_text(instant("2026-01-01T00:00:00.000Z").unwrap()), "2026-01-01T00:00:00Z");
    assert_eq!(to_text(instant("2026-01-01T00:00:00.5Z").unwrap()), "2026-01-01T00:00:00.500Z");
    for day in ["0000-02-29", "1600-02-29", "2000-02-29", "2000-03-01", "2399-12-31", "9999-12-31"] {
        assert_eq!(to_text(instant(&format!("{day}T00:00:00Z")).unwrap()), format!("{day}T00:00:00Z"));
    }
    for_all(
        3,
        2000,
        |r| r.int(-62_167_219_200_000, 253_402_300_799_999).unwrap(),
        |ms| {
            if instant(&to_text(*ms)) == Ok(*ms) { Ok(()) } else { Err(to_text(*ms)) }
        },
    );
}

#[test]
fn independence_never_counts_an_unknown_upstream() {
    let i = independence([("a", Some("u")), ("b", Some("u")), ("c", None), ("d", Some(""))]);
    assert_eq!((i.independent_groups, i.groups, i.unknown_upstream), (1, vec!["u".into()], vec!["c".into(), "d".into()]));
}

#[test]
fn canonical_numbers_print_as_in_ecmascript() {
    // Expected texts are examples of Number::toString in ECMA-262, not output of this code.
    for (x, want) in [
        (0.0, "0"),
        (-0.0, "0"),
        (1.0, "1"),
        (-1.5, "-1.5"),
        (0.1, "0.1"),
        (100.0, "100"),
        (1e20, "100000000000000000000"),
        (1e21, "1e+21"),
        (1.25e21, "1.25e+21"),
        (123_456_789_012_345_680_000.0, "123456789012345680000"),
        (0.000_001, "0.000001"),
        (0.000_001_5, "0.0000015"),
        (1e-7, "1e-7"),
        (1.5e-7, "1.5e-7"),
        (5e-324, "5e-324"),
        (f64::MAX, "1.7976931348623157e+308"),
        (0.1 + 0.2, "0.30000000000000004"),
        (123.456, "123.456"),
        (4.35, "4.35"),
    ] {
        assert_eq!(canonical(&json!(x)).unwrap(), want);
        assert_eq!(canonical(&json!(x)).unwrap().parse::<f64>().unwrap(), x, "reads back as the same number");
    }
}

#[test]
fn canonical_bytes_do_not_depend_on_layout() {
    let a: Value = serde_json::from_str(r#"{ "b": [1, 2.0, null, true], "a": "x \u0041/\u0007\u001f\"\\\n" }"#).unwrap();
    assert_eq!(canonical(&a).unwrap(), r#"{"a":"x A/\u0007\u001f\"\\\n","b":[1,2,null,true]}"#);
    assert_eq!(digest(&json!({})).unwrap(), "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a");
}

#[test]
fn keys_sort_by_utf16_units() {
    // U+1F600 is above U+FF5E as a character, and below it as UTF-16.
    assert_eq!(compare("\u{1f600}", "\u{ff5e}"), Ordering::Less);
    assert!("\u{1f600}" > "\u{ff5e}");
    assert_eq!(canonical(&json!({"\u{ff5e}": 1, "\u{1f600}": 2})).unwrap(), "{\"\u{1f600}\":2,\"\u{ff5e}\":1}");
}

#[test]
fn an_integer_that_a_reader_would_round_is_refused() {
    for ok in [9_007_199_254_740_991_i64, -9_007_199_254_740_991] {
        assert_eq!(canonical(&json!(ok)).unwrap(), ok.to_string());
    }
    for bad in ["9007199254740992", "-9007199254740992", "18446744073709551615", "-9223372036854775808"] {
        assert_eq!(canonical(&serde_json::from_str(bad).unwrap()).unwrap_err().code, "number_not_canonical", "{bad}");
    }
}

#[test]
fn a_parsed_number_is_the_nearest_double() {
    let v: Value = serde_json::from_str("0.2167543095209936").unwrap();
    assert_eq!(canonical(&v).unwrap(), "0.2167543095209936");
    for_all(4, 2000, Prng::next_u64, |bits| {
        let x = f64::from_bits(*bits);
        if !x.is_finite() {
            return Ok(());
        }
        let text = canonical(&json!(x)).unwrap();
        let back: Value = serde_json::from_str(&text).unwrap();
        if canonical(&back).is_ok_and(|t| t == text) || x.fract() == 0.0 { Ok(()) } else { Err(text) }
    });
}

#[test]
fn rational_arithmetic_known_answers() {
    let r = |n: i64, d: i64| Rat::new(n, d).unwrap();
    assert_eq!((r(1, 2) + r(1, 3), r(1, 2) - r(1, 3), r(1, 2) * r(2, 3)), (r(5, 6), r(1, 6), r(1, 3)));
    let xs = [r(1, 2), r(1, 3), r(-1, 4)];
    assert_eq!((xs.iter().sum::<Rat>(), xs.into_iter().sum::<Rat>()), (r(7, 12), r(7, 12)));
    for (x, below, above) in [(r(-1, 3), true, false), (Rat::zero(), false, false), (r(1, 3), false, true)] {
        assert_eq!((x.is_negative(), x.is_positive()), (below, above), "{x}");
    }
    assert_eq!((r(1, 2).min(r(1, 3)), r(1, 3).min(r(1, 2)), r(1, 2).max(r(1, 3))), (r(1, 3), r(1, 3), r(1, 2)));
}

#[test]
fn text_that_is_built_in_pieces_has_the_canonical_form() {
    for s in ["", "abc", "a\"b", "a\\b", "\u{1f}", "\n\t\u{8}\u{c}\r", " ", "é\u{2028}😀", "\u{7f}"] {
        let mut out = String::new();
        write_str(&mut out, s);
        assert_eq!(out, canonical(&json!(s)).unwrap());
    }
}

#[test]
fn a_whole_number_has_one_value_for_every_reader() {
    for (v, want) in [
        (json!(5), Some(5)),
        (json!(5.0), Some(5)),
        (json!(-0.0), Some(0)),
        (json!(9_007_199_254_740_991_i64), Some(9_007_199_254_740_991)),
        (json!(-9_007_199_254_740_991.0), Some(-9_007_199_254_740_991)),
    ] {
        assert_eq!(whole(&v), want, "{v}");
    }
    for v in [json!(9_007_199_254_740_992_i64), json!(9_007_199_254_740_992.0), json!(1e300), json!(0.5), json!(u64::MAX), json!("5"), json!(null)] {
        assert_eq!(whole(&v), None, "{v}");
    }
}

#[test]
fn a_refusal_becomes_a_shared_error_without_what_was_sent() {
    let e = dsi_replay::Error::refused("some_rule").with("SYNTHETIC-SECRET");
    let shared = dsi_contracts::DsiError::from(e);
    assert_eq!((shared.kind.exit(), shared.code.as_str(), shared.detail.as_str()), (dsi_contracts::Kind::Refused.exit(), "some_rule", ""));
    assert_ne!(dsi_contracts::Kind::Refused.exit(), 0);
}

#[test]
fn fractions_with_one_denominator_add_and_subtract() {
    assert_eq!((&x(1, 5) + &x(3, 5), &x(1, 5) - &x(3, 5)), (x(4, 5), x(-2, 5)));
    assert_eq!((&x(1, 6) + &x(1, 6), &x(1, 6) - &x(1, 6)), (x(1, 3), Rat::zero()));
}
#[test]
fn text_of_special_characters_alone_is_escaped() {
    for s in ["\"", "\\", "\"\"", "\\\\", "\n", "", "a"] {
        let mut out = String::new();
        write_str(&mut out, s);
        assert_eq!(serde_json::from_str::<Value>(&out).unwrap(), json!(s), "{out}");
    }
}
/// A range just above 2^63 refuses almost half of all draws, so a wrong limit shows at once.
#[test]
fn both_ways_to_draw_refuse_the_same_numbers() {
    let (lo, hi) = (-(1i64 << 62), 1i64 << 62);
    let (mut a, mut b) = (Prng::new(5), Prng::new(5));
    for _ in 0..200 {
        assert_eq!(BigInt::from(a.int(lo, hi).unwrap()), b.big(&lo.into(), &hi.into()).unwrap());
    }
}
