//! The Aave rate curve, worked out by hand, and laws for generated reserves.
//!
//! What the published contracts answered is in `dsi-domain-tools/tests/contracts.rs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Gen, n};
use dsi_finance::U256;
use dsi_finance::aave_rates::{Curve, Rates, Reserve, rates};

const PERCENT: u128 = 10_000_000_000_000_000_000_000_000;
/// Optimal usage 80 percent, base 1, first slope 4, second slope 60, and a tenth for the protocol.
fn reserve(free: u128, debt: u128) -> Reserve {
    Reserve {
        release: "aave-v3.6".into(),
        curve: Curve { optimal_usage_bps: 8_000, base_bps: 100, slope_1_bps: 400, slope_2_bps: 6_000 },
        available_liquidity: n(free),
        total_debt: n(debt),
        deficit: U256::ZERO,
        reserve_factor_bps: 1_000,
    }
}
fn code(change: impl FnOnce(&mut Reserve)) -> &'static str {
    let mut r = reserve(20, 80);
    change(&mut r);
    rates(&r).unwrap_err().code
}

#[test]
fn both_slopes_meet_at_the_optimal_usage() {
    let at = |free, debt| {
        let v36 = reserve(free, debt);
        let old = rates(&v36).unwrap();
        assert_eq!(rates(&Reserve { release: "aave-v3.7".into(), ..v36 }).unwrap(), old);
        old
    };
    // Half of the way: 1 + 4/2 = 3 percent at a usage of 40, so suppliers get 3 * 0.4 * 0.9 = 1.08 percent.
    let r = at(60, 40);
    assert_eq!((r.borrow_usage, r.borrow_rate, r.supply_rate), (n(40 * PERCENT), n(3 * PERCENT), n(108 * PERCENT / 100)));
    assert_eq!(at(20, 80).borrow_rate, n(5 * PERCENT));
    // Half of the way above: 1 + 4 + 60/2 = 35 percent at a usage of 90.
    let r = at(10, 90);
    assert_eq!((r.borrow_rate, r.supply_rate), (n(35 * PERCENT), n(2_835 * PERCENT / 100)));
    assert_eq!(at(0, 100).borrow_rate, n(65 * PERCENT), "everything is lent out");
    assert_eq!(at(100, 0), Rates { borrow_usage: U256::ZERO, supply_usage: U256::ZERO, borrow_rate: n(PERCENT), supply_rate: U256::ZERO });
}

#[test]
fn a_deficit_costs_the_suppliers_and_not_the_borrowers() {
    let mut r = reserve(60, 40);
    r.deficit = n(100);
    r.release = "aave-v3.7".into();
    let with = rates(&r).unwrap();
    assert_eq!((with.borrow_usage, with.supply_usage), (n(40 * PERCENT), n(20 * PERCENT)));
    assert_eq!((with.borrow_rate, with.supply_rate), (n(3 * PERCENT), n(54 * PERCENT / 100)));
}

#[test]
fn what_no_reserve_accepts_has_no_rate() {
    assert_eq!(code(|r| r.release = "aave-v3.8".into()), "unsupported_rounding_profile");
    assert_eq!(code(|r| r.release = "aave-v2".into()), "unsupported_rounding_profile");
    let changes: [fn(&mut Reserve); 5] = [
        |r| r.curve.optimal_usage_bps = 99,
        |r| r.curve.optimal_usage_bps = 9_901,
        |r| r.curve.slope_1_bps = 6_001,
        |r| r.curve.slope_2_bps = 99_501,
        |r| r.reserve_factor_bps = 10_001,
    ];
    for change in changes {
        assert_eq!(code(change), "rate_parameters");
    }
    assert_eq!(code(|r| r.curve.base_bps = u32::MAX), "rate_parameters");
    assert_eq!(code(|r| r.total_debt = U256::MAX), "u256_overflow");
    // The ends are allowed.
    for (optimal, high) in [(100, 6_000), (9_900, 6_000), (8_000, 99_500)] {
        let mut r = reserve(20, 80);
        (r.curve.optimal_usage_bps, r.curve.slope_2_bps, r.reserve_factor_bps) = (optimal, high, 10_000);
        assert_eq!(rates(&r).unwrap().supply_rate, U256::ZERO, "the protocol keeps everything");
    }
    let mut straight = reserve(0, 100);
    (straight.curve.slope_1_bps, straight.curve.slope_2_bps) = (400, 400);
    assert_eq!(rates(&straight).unwrap().borrow_rate, n(9 * PERCENT));
}

#[test]
fn more_debt_never_lowers_a_rate_and_suppliers_never_get_more_than_borrowers_pay() {
    let mut g = Gen::new(8);
    for _ in 0..3_000 {
        let low = g.num(0, 2_000).small().unwrap();
        let mut r = reserve(g.num(0, 1_000_000_000).small().unwrap(), g.num(1, 1_000_000_000).small().unwrap());
        r.curve.slope_1_bps = u32::try_from(low).unwrap();
        r.curve.optimal_usage_bps = g.pick(&[100, 4_500, 8_000, 9_200, 9_900]);
        r.deficit = g.num(0, 1_000);
        let a = rates(&r).unwrap();
        r.total_debt = r.total_debt.plus(g.num(1, 1_000_000)).unwrap();
        let b = rates(&r).unwrap();
        assert!(a.borrow_rate <= b.borrow_rate && a.supply_rate <= a.borrow_rate && a.supply_usage <= a.borrow_usage, "{r:?}");
    }
}
