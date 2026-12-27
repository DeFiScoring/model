//! 256-bit integers against a library without a limit, and the change of decimals.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Gen, n, narrow};
use dsi_finance::interest::{Compounding, compound, linear};
use dsi_finance::u256::{Direction, RAY, WAD, YEAR_SECONDS, down, mul_div};
use dsi_finance::units::{from_units, rescale, to_units};
use dsi_finance::{Result, U256};
use dsi_replay::rational::Rat;
use num_bigint::BigInt;
use std::cmp::Ordering;

fn code<T: std::fmt::Debug>(r: Result<T>) -> &'static str {
    r.unwrap_err().code
}
/// Numbers around every limb boundary, where carries go wrong.
fn odd(g: &mut Gen) -> U256 {
    let edge = U256::new(2).big().pow(u32::try_from(g.int(0, 255)).unwrap());
    let near = edge + BigInt::from(g.int(-2, 2));
    match g.int(0, 4) {
        0 => g.big(U256::ZERO, U256::MAX),
        1 => U256::MAX.minus(g.num(0, 3)).unwrap(),
        2 => g.num(0, 5),
        3 => {
            let top = narrow(&near.clone().max(BigInt::from(0)));
            g.big(U256::ZERO, top)
        }
        _ => narrow(&near.max(BigInt::from(0))),
    }
}
#[test]
fn every_operation_agrees_with_integers_that_have_no_limit() {
    let mut g = Gen::new(1);
    let limit = BigInt::from(2).pow(256);
    let (mut refused, mut fits) = (0, 0);
    for _ in 0..60_000 {
        let (a, b) = (odd(&mut g), odd(&mut g));
        let (x, y) = (a.big(), b.big());
        let mut check = |got: Result<U256>, want: BigInt, name: &str, code: &str| {
            if want >= limit || want < BigInt::from(0) {
                assert_eq!(got.unwrap_err().code, code, "{a} {name} {b}");
                refused += 1;
            } else {
                assert_eq!(got.unwrap().big(), want, "{a} {name} {b}");
                fits += 1;
            }
        };
        check(a.plus(b), &x + &y, "+", "u256_overflow");
        check(a.minus(b), &x - &y, "-", "u256_underflow");
        check(a.times(b), &x * &y, "x", "u256_overflow");
        if !b.is_zero() {
            let (q, r) = a.div_rem(b).unwrap();
            assert_eq!((q.big(), r.big()), (&x / &y, &x % &y), "{a} / {b}");
            assert_eq!(a.over(b).unwrap(), q);
        }
        assert_eq!(a.cmp(&b), x.cmp(&y));
        assert_eq!(a.minus_or_zero(b).big(), (&x - &y).max(BigInt::from(0)));
        assert_eq!(a.to_string(), x.to_string());
        assert_eq!(U256::parse(&a.to_string()), Ok(a));
        assert_eq!(a.small().is_some(), x < BigInt::from(2).pow(128));
    }
    assert!(refused > 20_000 && fits > 60_000, "{refused} {fits}");
}
#[test]
fn directions_ties_and_the_limit_of_256_bits() {
    let three = |a, b, c| [Direction::Floor, Direction::HalfUp, Direction::Ceil].map(|d| mul_div(n(a), n(b), n(c), d).unwrap());
    assert_eq!(three(5, 1, 2), [n(2), n(3), n(3)]);
    assert_eq!(three(4, 1, 3), [n(1), n(1), n(2)]);
    assert_eq!(three(6, 1, 3), [n(2); 3]);
    // Half up adds floor(c / 2), so with an odd divisor it is the nearest.
    assert_eq!(three(3, 1, 7), [n(0), n(0), n(1)]);
    assert_eq!(three(4, 1, 7), [n(0), n(1), n(1)]);
    assert_eq!(code(down(U256::MAX, n(2), n(1))), "u256_overflow");
    assert_eq!(code(mul_div(U256::MAX, n(1), n(3), Direction::HalfUp)), "u256_overflow", "the half is added before the division");
    assert_eq!(down(U256::MAX, n(1), n(1)), Ok(U256::MAX));
    assert_eq!(mul_div(U256::MAX, n(1), n(1), Direction::Ceil), Ok(U256::MAX));
    for d in [Direction::Floor, Direction::Ceil, Direction::HalfUp] {
        assert_eq!(code(mul_div(U256::MAX, U256::MAX, U256::ZERO, d)), "division_by_zero");
    }
    assert_eq!(code(n(1).div_rem(U256::ZERO)), "division_by_zero");
    assert_eq!(U256::MAX.to_string(), (BigInt::from(2).pow(256) - BigInt::from(1)).to_string());
}
#[test]
fn text_and_powers_of_ten() {
    for bad in ["", "01", "00", "-1", "+1", "1.0", "0x10", " 1", "1e3", "１"] {
        assert_eq!(code(U256::parse(bad)), "expected_uint_string", "{bad}");
    }
    assert_eq!(U256::parse("0"), Ok(U256::ZERO));
    assert_eq!(code(U256::parse(&BigInt::from(2).pow(256).to_string())), "u256_overflow");
    for e in 0..=77 {
        assert_eq!(U256::ten_to(e).unwrap().big(), BigInt::from(10).pow(e));
    }
    assert_eq!(code(U256::ten_to(78)), "u256_overflow");
    assert_eq!(format!("{:>5}|{:03}|{:?}", n(7), n(7), U256::MAX.over(n(1)).unwrap() == U256::MAX), "    7|007|true");
    assert_eq!(format!("{:0>42}", U256::new(1 << 127).times(n(4)).unwrap()), format!("{:0>42}", BigInt::from(2).pow(129)));
    assert_eq!((WAD.big(), RAY.big()), (BigInt::from(10).pow(18), BigInt::from(10).pow(27)));
    assert!(n(1).partial_cmp(&n(2)) == Some(Ordering::Less));
}
#[test]
fn every_change_of_decimals_is_exact_or_names_its_direction() {
    let (floor, ceil) = (Some(Direction::Floor), Some(Direction::Ceil));
    assert_eq!(to_units("1.5", 6, None), Ok(n(1_500_000)));
    assert_eq!(from_units(n(1_500_000), 6).unwrap(), "1.5");
    assert_eq!(from_units(n(5), 0).unwrap(), "5");
    assert_eq!(from_units(n(5), 6).unwrap(), "0.000005");
    assert_eq!(to_units("0.0000019", 6, floor), Ok(n(1)));
    assert_eq!(to_units("0.0000011", 6, ceil), Ok(n(2)));
    assert_eq!(code(to_units("0.0000011", 6, None)), "inexact_amount");
    assert_eq!(to_units("1.50000000", 6, None), Ok(n(1_500_000)));
    assert_eq!(to_units(&format!("1.5{}", "0".repeat(200)), 6, None), Ok(n(1_500_000)), "zeros at the end say nothing");
    for bad in ["-1", "1e3", "01", ".5", "", "1,0", "1.", "1.2.3"] {
        assert_eq!(code(to_units(bad, 6, None)), "bad_amount", "{bad}");
    }
    assert_eq!(rescale(n(1), 6, 18, None), U256::ten_to(12));
    assert_eq!(code(rescale(n(1), 18, 6, None)), "inexact_amount");
    assert_eq!((rescale(n(1), 18, 6, floor), rescale(n(1), 18, 6, ceil)), (Ok(n(0)), Ok(n(1))));
    assert_eq!(rescale(n(1), 0, 77, None), U256::ten_to(77));
    for bad in [to_units("1", 78, None), rescale(n(1), 78, 0, None), rescale(n(1), 0, 78, None), from_units(n(1), 78).map(|_| n(0))] {
        assert_eq!(code(bad), "bad_decimals");
    }
    assert_eq!(code(to_units(&format!("0.{}1", "0".repeat(100)), 6, floor)), "u256_overflow", "too many places are refused and not cut");
    let mut g = Gen::new(2);
    for _ in 0..2000 {
        let (d, x) = (u32::try_from(g.int(0, 18)).unwrap(), g.num(0, 1 << 40));
        assert_eq!(to_units(&from_units(x, d).unwrap(), d, None), Ok(x));
        assert_eq!(rescale(rescale(x, d, d + 6, None).unwrap(), d + 6, d, None), Ok(x));
    }
}
#[test]
fn ten_percent_for_a_year_against_the_exact_series() {
    let (rate, year) = (RAY.over(n(10)).unwrap(), 31_536_000);
    assert_eq!(linear(rate, year).unwrap(), RAY.plus(rate).unwrap());
    // 1 + 0.1 + 0.005 + 0.000166..
    assert_eq!(compound(rate, year, Compounding::Taylor3), Ok(n(1_105_166_666_666_666_666_666_666_667)));
    for method in [Compounding::Taylor3, Compounding::Binomial3] {
        assert_eq!(compound(rate, 0, method), Ok(RAY));
        let second = RAY.plus(rate.over(YEAR_SECONDS).unwrap()).unwrap();
        assert!(compound(rate, 1, method).unwrap().minus(second).unwrap() < n(1_000_000_000_000));
    }
    // The three-term binomial expansion as a fraction.
    let r = Rat::new(1, 10 * i64::try_from(year).unwrap()).unwrap();
    let count = |x: i128| Rat::int(x);
    let y = i128::from(year);
    let want =
        Rat::one() + count(y) * r.clone() + count(y * (y - 1) / 2) * r.clone() * r.clone() + count(y * (y - 1) / 2 * (y - 2) / 3) * r.clone() * r.clone() * r;
    let got = Rat::new(compound(rate, year, Compounding::Binomial3).unwrap().big(), RAY.big()).unwrap();
    // The third power of the rate for a second keeps two digits only, so this
    // method pays about 4.6e-6 too little in a year. That belongs to the release.
    let gap = want - got;
    assert!(gap > Rat::new(4, 1_000_000).unwrap() && gap < Rat::new(5, 1_000_000).unwrap(), "{gap}");
}
#[test]
fn compound_interest_by_hand_at_one_hundred_percent_a_second() {
    let rate = RAY.times(YEAR_SECONDS).unwrap();
    let times = |k| RAY.times(n(k)).unwrap();
    for (seconds, want) in [(1, 2), (2, 4), (3, 8), (5, 26)] {
        assert_eq!(compound(rate, seconds, Compounding::Binomial3), Ok(times(want)), "{seconds}"); // 26 is 1 + 5 + 10 + 10
    }
    assert_eq!(code(compound(U256::MAX, 2, Compounding::Taylor3)), "u256_overflow");
    assert_eq!(code(linear(U256::MAX, 2)), "u256_overflow");
}
/// Limbs that are equal cancel out under an exclusive or, which must not read as zero or as small.
#[test]
fn equal_limbs_are_neither_zero_nor_small() {
    let limb = U256::new(1 << 64);
    let (low, high) = (limb.plus(n(1)).unwrap(), limb.times(limb).unwrap());
    let top = high.times(limb).unwrap();
    let pairs = [low, high.plus(n(1)).unwrap(), high.plus(limb).unwrap(), top.plus(n(1)).unwrap(), top.plus(limb).unwrap(), top.plus(high).unwrap()];
    for x in pairs {
        assert!(!x.is_zero(), "{x}");
        assert_eq!(x.over(x).unwrap(), n(1));
    }
    assert_eq!((low.small(), top.plus(high).unwrap().small()), (Some((1 << 64) + 1), None));
    assert_eq!(top.plus(high).unwrap().to_string(), "6277101735386680764176071790128604879565730051895802724352");
}
#[test]
fn a_number_is_the_same_in_debug_text_and_json() {
    let x = U256::from(u128::MAX);
    assert_eq!((format!("{x:?}"), x.to_string()), ("340282366920938463463374607431768211455".into(), u128::MAX.to_string()));
    let text = serde_json::to_string(&x).unwrap();
    assert_eq!(text, "\"340282366920938463463374607431768211455\"");
    assert_eq!(serde_json::from_str::<U256>(&text).unwrap(), x);
    for bad in ["1", "\"-1\"", "\"01\"", "\"\"", "null"] {
        assert!(serde_json::from_str::<U256>(bad).is_err(), "{bad}");
    }
}
