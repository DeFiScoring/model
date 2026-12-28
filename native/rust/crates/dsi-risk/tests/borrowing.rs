//! Leverage, the price of liquidation, and a cascade with forced selling: worked out by hand, and laws for generated cases.
//!
//! The cases of the independent Python oracle run in `oracle.rs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{out, rat};
use dsi_replay::prng::{Prng, for_all};
use dsi_replay::rational::Rat;
use dsi_risk::U256;
use dsi_risk::cascade::Oracle;
use dsi_risk::forced_selling::{MAX_ROUNDS, Outcome, Position, Scenario, forced_selling};
use dsi_risk::liquidity::Level;
use dsi_risk::measures::{Leg, Loop, leverage, liquidation_price, recursive};
use serde_json::json;

fn leg(units: &str, decimals: u32, price: &str, threshold_bps: u32) -> Leg {
    Leg { units: U256::parse(units).unwrap(), decimals, price: Some(rat(price)), threshold_bps }
}

#[test]
fn leverage_is_assets_over_equity() {
    let l = |c: &str, d: &str, ltv: &str| leverage(&rat(c), &rat(d), &rat(ltv)).map(|l| out(&l)).map_err(|e| e.code);
    // 300 of assets with 200 borrowed. A loan of four fifths again and again ends at 1 / (1 - 4/5).
    assert_eq!(l("300", "200", "0.8").unwrap(), json!({ "equity": "100", "ltv": "2/3", "leverage": "3", "solvent": true, "max_loop_leverage": "5" }));
    assert_eq!(l("100", "100", "0").unwrap(), json!({ "equity": "0", "ltv": "1", "leverage": null, "solvent": true, "max_loop_leverage": "1" }));
    assert_eq!(l("0", "5", "1").unwrap(), json!({ "equity": "-5", "ltv": null, "leverage": null, "solvent": false, "max_loop_leverage": null }));
    assert_eq!((l("-1", "0", "0").unwrap_err(), l("1", "-1", "0").unwrap_err()), ("negative_value", "negative_value"));
    assert_eq!(l("1", "1", "1.01").unwrap_err(), "fraction_between_0_and_1");
}

#[test]
fn the_price_of_liquidation_leaves_the_other_prices_alone() {
    let ten = || leg("10000000000000000000", 18, "2000", 8_000);
    let at = |legs: &[Leg], debt: &str| liquidation_price(legs, &rat(debt)).map(|l| out(&l)).map_err(|e| e.code);
    // 10 units count for four fifths: 12000 / 8 = 1500, a quarter below 2000.
    assert_eq!(at(&[ten()], "12000").unwrap(), json!({ "outcome": "price", "price": "1500", "fall": "1/4" }));
    // 1000 more count for 900.
    let cash = || leg("1000000000", 6, "1", 9_000);
    assert_eq!(at(&[ten(), cash()], "12000").unwrap()["price"], "2775/2");
    assert_eq!(at(&[ten()], "20000").unwrap()["fall"], "-1/4", "already below the limit");
    let none = |why: &str| json!({ "outcome": why, "price": null, "fall": null });
    assert_eq!(at(&[ten(), cash()], "900").unwrap(), none("others_cover_the_debt"));
    assert_eq!(at(&[ten()], "0").unwrap(), none("others_cover_the_debt"));
    assert_eq!(at(&[Leg { threshold_bps: 0, ..ten() }], "1").unwrap(), none("no_price_is_enough"));
    assert_eq!(at(&[Leg { price: Some(Rat::zero()), ..ten() }], "8").unwrap(), json!({ "outcome": "price", "price": "1", "fall": null }));
    for unread in [vec![Leg { price: None, ..ten() }], vec![ten(), Leg { price: None, ..cash() }]] {
        assert_eq!(at(&unread, "1").unwrap_err(), "missing_price");
    }
    assert_eq!((at(&[], "1").unwrap_err(), at(&[ten()], "-1").unwrap_err()), ("collateral_required", "negative_value"));
    for bad in [leg("1", 0, "-1", 1), leg("1", 37, "1", 1), leg("1", 0, "1", 10_001)] {
        assert_eq!(at(&[ten(), bad], "1").unwrap_err(), "collateral_malformed");
    }
    assert!(at(&[leg("1", 36, "1", 10_000)], "1").is_ok());
}

#[test]
fn at_that_price_the_collateral_counts_for_exactly_the_debt() {
    let one = |r: &mut Prng| Leg {
        units: U256::from(u64::try_from(r.int(1, 1_000_000_000).unwrap()).unwrap()),
        decimals: u32::try_from(r.int(0, 18).unwrap()).unwrap(),
        price: Some(Rat::new(r.int(1, 100_000).unwrap(), 100).unwrap()),
        threshold_bps: u32::try_from(r.int(1, 10_000).unwrap()).unwrap(),
    };
    for_all(
        215,
        300,
        |r| ((0..r.int(1, 4).unwrap()).map(|_| one(r)).collect::<Vec<_>>(), Rat::int(r.int(1, 1_000_000).unwrap())),
        |(legs, debt)| {
            let l = liquidation_price(legs, debt).unwrap();
            let counted = |first: &Rat| {
                legs.iter().enumerate().fold(Rat::zero(), |sum, (i, l)| {
                    let price = if i == 0 { first } else { l.price.as_ref().unwrap() };
                    let whole = Rat::int(l.units.big()).div(&Rat::int(num_bigint::BigInt::from(10).pow(l.decimals))).unwrap();
                    &sum + &(&(&whole * price) * &Rat::new(l.threshold_bps, 10_000).unwrap())
                })
            };
            match l.price {
                Some(p) => assert_eq!(counted(&p), *debt),
                None => assert!(counted(&Rat::zero()) >= *debt),
            }
            Ok(())
        },
    );
}

fn scenario(shock: &str, oracle: Oracle, bids: &[(&str, &str)]) -> Scenario {
    let position = Position { units: rat("10"), debt: rat("700"), threshold: rat("0.8"), bonus: rat("0.1"), close_factor: rat("0.5") };
    let bids = bids.iter().map(|(price, size)| Level { price: rat(price), size: rat(size) }).collect();
    Scenario { price: rat("100"), shock: rat(shock), oracle, positions: vec![position], bids, max_rounds: 12 }
}

#[test]
fn liquidators_that_sell_at_a_loss_drive_the_price_down_round_by_round() {
    // At 80, 10 units count for 640 and 700 are owed. 350 are repaid for 385 / 80 = 4.8125 units. They take the 3 bids at 79 and
    // some at 70, so the price is 70. There 175, 87.5, 43.75 and 21.875 follow, for 2.75, 1.375, 0.6875 and 0.34375 units.
    // 0.03125 units are left. They pay for 2.1875 / 1.1 = 175/88 of the last 21.875, and 875/44 stay without collateral.
    let r = forced_selling(&scenario("0.2", Oracle::Live, &[("70", "10"), ("79", "3")])).unwrap();
    assert_eq!(
        out(&r),
        json!({ "status": "settled", "rounds": 6, "units_sold": "10", "units_unsold": "0", "proceeds": "727", "debt_repaid": "29925/44",
            "debt_left": "875/44", "debt_without_collateral": "875/44", "last_price": "70" })
    );
    // One round less is not the end, and says so.
    let short = forced_selling(&Scenario { max_rounds: 5, ..scenario("0.2", Oracle::Live, &[("70", "10"), ("79", "3")]) }).unwrap();
    assert_eq!((short.status, short.rounds, short.debt_without_collateral, short.last_price), ("not_converged", 5, None, Some(rat("70"))));
    assert_eq!(short.debt_left, rat("21.875"));
}

#[test]
fn a_frozen_feed_sees_nothing_and_a_total_loss_leaves_no_collateral() {
    let frozen = forced_selling(&scenario("0.9", Oracle::Frozen, &[("10", "100")])).unwrap();
    assert_eq!((frozen.status, frozen.rounds, frozen.last_price, frozen.debt_left), ("settled", 0, Some(rat("100")), rat("700")));
    let lost = forced_selling(&scenario("1", Oracle::Live, &[("10", "100")])).unwrap();
    assert_eq!((lost.rounds, lost.debt_without_collateral, lost.last_price), (0, Some(rat("700")), Some(Rat::zero())));
    // 640 count for exactly 640 of debt at 80. That is not below.
    let mut edge = scenario("0.2", Oracle::Live, &[("10", "100")]);
    edge.positions[0].debt = rat("640");
    assert_eq!(forced_selling(&edge).unwrap().rounds, 0);
}

#[test]
fn no_price_is_made_up_when_the_bids_are_used_up() {
    let r = forced_selling(&scenario("0.2", Oracle::Live, &[("79", "3")])).unwrap();
    assert_eq!((r.status, &r.units_sold, &r.units_unsold, &r.proceeds), ("book_exhausted", &rat("3"), &rat("1.8125"), &rat("237")));
    assert_eq!((&r.last_price, &r.debt_without_collateral), (&None, &None));
    // Every unit was sold, and no bid is left for the feed to follow.
    let exact = forced_selling(&scenario("0.2", Oracle::Live, &[("79", "4.8125")])).unwrap();
    assert_eq!((exact.status, exact.units_unsold, exact.last_price), ("book_exhausted", Rat::zero(), None));
    // A frozen feed follows no bid, so there the same sale is enough.
    let mut frozen = scenario("0", Oracle::Frozen, &[("79", "5.5")]);
    frozen.positions[0] = Position { debt: rat("1000"), close_factor: rat("0.5"), ..frozen.positions[0].clone() };
    frozen.max_rounds = 1;
    let r = forced_selling(&frozen).unwrap();
    assert_eq!((r.status, r.units_unsold, r.last_price), ("not_converged", Rat::zero(), Some(rat("100"))));
    // Half a unit that nobody buys ends it there too.
    frozen.bids[0].size = rat("5");
    let r = forced_selling(&frozen).unwrap();
    assert_eq!((r.status, r.units_unsold), ("book_exhausted", rat("0.5")));
}

#[test]
fn a_scenario_that_cannot_be_is_refused() {
    let good = scenario("0.2", Oracle::Live, &[("70", "10")]);
    let code = |change: fn(&mut Scenario)| {
        let mut s = good.clone();
        change(&mut s);
        forced_selling(&s).unwrap_err().code
    };
    assert_eq!((code(|s| s.max_rounds = 0), code(|s| s.max_rounds = MAX_ROUNDS + 1)), ("max_rounds_required", "max_rounds_required"));
    let empty: [fn(&mut Scenario); 3] = [|s| s.price = rat("0"), |s| s.bids[0].price = rat("0"), |s| s.bids[0].size = rat("-1")];
    for change in empty {
        assert_eq!(code(change), "positive_inputs_required");
    }
    let bad: [fn(&mut Scenario); 8] = [
        |s| s.shock = rat("1.1"),
        |s| s.positions[0].units = rat("-1"),
        |s| s.positions[0].debt = rat("-1"),
        |s| s.positions[0].bonus = rat("-0.1"),
        |s| s.positions[0].bonus = rat("1.1"),
        |s| s.positions[0].threshold = rat("1.1"),
        |s| s.positions[0].close_factor = rat("1.1"),
        |s| s.positions[0].close_factor = rat("0"),
    ];
    for change in bad {
        assert_eq!(code(change), "position_malformed");
    }
}

fn generated(r: &mut Prng) -> Scenario {
    let positions = (0..r.int(1, 6).unwrap()).map(|_| Position {
        units: Rat::int(r.int(0, 200).unwrap()),
        debt: Rat::int(r.int(0, 15_000).unwrap()),
        threshold: Rat::new(r.int(0, 100).unwrap(), 100).unwrap(),
        bonus: Rat::new(r.int(0, 20).unwrap(), 100).unwrap(),
        close_factor: Rat::new(r.int(1, 4).unwrap(), 4).unwrap(),
    });
    let positions = positions.collect();
    let bids = (0..r.int(0, 6).unwrap()).map(|_| Level { price: Rat::int(r.int(1, 100).unwrap()), size: Rat::int(r.int(0, 200).unwrap()) });
    let bids = bids.collect();
    let oracle = if r.int(0, 1).unwrap() == 0 { Oracle::Live } else { Oracle::Frozen };
    Scenario { price: Rat::int(100), shock: Rat::new(r.int(0, 100).unwrap(), 100).unwrap(), oracle, positions, bids, max_rounds: 8 }
}
#[test]
fn a_cascade_loses_no_debt_and_no_unit_and_the_order_of_the_borrowers_is_no_input() {
    for_all(2_150, 400, generated, |s| {
        let r: Outcome = forced_selling(s).unwrap();
        let sum = |f: fn(&Position) -> &Rat| s.positions.iter().fold(Rat::zero(), |a, p| &a + f(p));
        assert_eq!(&r.debt_repaid + &r.debt_left, sum(|p| &p.debt));
        assert!(&r.units_sold + &r.units_unsold <= sum(|p| &p.units));
        let depth = s.bids.iter().fold(Rat::zero(), |a, b| &a + &b.size);
        let best = s.bids.iter().map(|b| b.price.clone()).fold(Rat::zero(), Rat::max);
        assert!(r.units_sold <= depth && r.proceeds <= &r.units_sold * &best);
        let mut turned = s.clone();
        turned.positions.reverse();
        turned.bids.reverse();
        assert_eq!(forced_selling(&turned).unwrap(), r);
        Ok(())
    });
}

#[test]
fn a_loop_is_a_geometric_sum_and_its_limits_agree_with_the_other_measures() {
    let part = |r: &mut Prng, top: i64| Rat::new(r.int(0, top).unwrap(), 1_000).unwrap();
    for_all(
        228,
        300,
        |r| Loop {
            equity: Rat::int(r.int(1, 1_000_000).unwrap()),
            borrow_fraction: part(r, 950),
            rounds: u32::try_from(r.int(0, 12).unwrap()).unwrap(),
            conversion_loss: part(r, 50),
            liquidation_threshold: Rat::new(r.int(1, 1_000).unwrap(), 1_000).unwrap(),
        },
        |l| {
            let x = recursive(l).unwrap();
            // 1 + q + ... + q^n = (1 - q^(n+1)) / (1 - q), with q as what is deposited again of one unit.
            let one = Rat::one();
            let q = &l.borrow_fraction * &(&one - &l.conversion_loss);
            let power = |n: u32| (0..n).fold(Rat::one(), |a, _| &a * &q);
            let sum = |n: u32| (&one - &power(n)).div(&(&one - &q)).unwrap();
            assert_eq!(x.collateral, &l.equity * &sum(l.rounds + 1));
            assert_eq!(x.debt, &(&l.equity * &l.borrow_fraction) * &sum(l.rounds));
            assert_eq!(x.equity, &l.equity - &x.lost, "only the conversions cost something");
            let m = leverage(&x.collateral, &x.debt, &l.borrow_fraction).unwrap();
            assert_eq!((m.leverage, m.max_loop_leverage), (Some(x.leverage.clone()), Some(x.leverage_limit.clone())));
            assert!(x.leverage <= x.leverage_limit);
            // At the fallen price the collateral counts for exactly the debt.
            if let Some(fall) = &x.price_fall_to_liquidation {
                assert_eq!(&(&x.collateral * &(&one - fall)) * &l.liquidation_threshold, x.debt);
            } else {
                assert!(x.debt.is_zero() && x.health_factor.is_none());
            }
            Ok(())
        },
    );
}

#[test]
fn a_loop_needs_equity_and_ends() {
    let good = || Loop { equity: rat("1"), borrow_fraction: rat("0.9"), rounds: 64, conversion_loss: rat("0"), liquidation_threshold: rat("1") };
    let code = |l: &Loop| recursive(l).unwrap_err().code;
    assert!(recursive(&good()).is_ok());
    assert_eq!(code(&Loop { rounds: 65, ..good() }), "too_many_rounds");
    assert_eq!(code(&Loop { equity: rat("0"), ..good() }), "equity_required");
    assert_eq!(code(&Loop { equity: rat("-1"), ..good() }), "equity_required");
    for bad in ["1", "-0.1"] {
        assert_eq!(code(&Loop { borrow_fraction: rat(bad), ..good() }), "fraction_below_one");
        assert_eq!(code(&Loop { conversion_loss: rat(bad), ..good() }), "fraction_below_one");
    }
    for bad in ["0", "1.1"] {
        assert_eq!(code(&Loop { liquidation_threshold: rat(bad), ..good() }), "fraction_between_0_and_1");
    }
}
