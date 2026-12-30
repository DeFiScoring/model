//! Liquidation calls on Aave v3.3 to v3.7, worked out by hand, and laws for generated calls.
//!
//! The 47 cases of the independent Python oracle run in `dsi-risk/tests/oracle.rs`, and what the published contracts answered
//! in `dsi-domain-tools/tests/contracts.rs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Gen, n};
use dsi_finance::U256;
use dsi_finance::seizure::{Call, Collateral, Debt, Outcome, Seized, seizure};

const ETHER: u128 = 1_000_000_000_000_000_000;
const WAD: u128 = ETHER;
/// Collateral at 2000 and debt at 1, prices with 8 decimals, 10500 basis points for the liquidator and a tenth of the bonus as fee.
fn call(ether: u128, debt: u128, health: u128, offered: u128) -> Call {
    Call {
        release: "aave-v3.3".into(),
        base_decimals: 8,
        collateral: Collateral { balance: n(ether), decimals: 18, price: Some(n(200_000_000_000)), bonus_bps: 10_500, protocol_fee_bps: 1_000 },
        debt: Debt { balance: n(debt * 1_000_000), decimals: 6, price: Some(n(100_000_000)) },
        total_debt_base: n(debt * 100_000_000),
        health_factor_wad: n(health),
        debt_to_cover: n(offered * 1_000_000),
    }
}
fn done(c: &Call) -> Seized {
    match seizure(c).unwrap() {
        Outcome::Liquidated(s) => s,
        other => panic!("{other:?}"),
    }
}
fn code(c: &Call) -> &'static str {
    seizure(c).unwrap_err().code
}

#[test]
fn close_to_one_only_half_of_the_debt_is_repaid() {
    // 7500 of 15000 is worth 3.75 units. With 5 percent on top 3.9375, and a tenth of the 0.1875 on top is the fee.
    let half = Seized {
        repaid: n(7_500_000_000),
        seized: n(3_937_500_000_000_000_000),
        protocol_fee: n(18_750_000_000_000_000),
        to_liquidator: n(3_918_750_000_000_000_000),
        debt_left: n(7_500_000_000),
        collateral_left: n(6_062_500_000_000_000_000),
    };
    assert_eq!(done(&call(10 * ETHER, 15_000, WAD * 97 / 100, 15_000)), half);
    // Half of the whole debt, and not of this one. With as much debt elsewhere, all of this one can be repaid.
    let mut elsewhere = call(10 * ETHER, 15_000, WAD * 97 / 100, 15_000);
    elsewhere.total_debt_base = n(30_000 * 100_000_000);
    assert_eq!(done(&elsewhere).debt_left, U256::ZERO);
    // One step above 0.95 is half, and 0.95 itself is everything.
    let edge = WAD * 95 / 100;
    assert_eq!(done(&call(10 * ETHER, 15_000, edge + 1, 15_000)), half);
    let all = done(&call(10 * ETHER, 15_000, edge, 15_000));
    assert_eq!((all.repaid, all.seized, all.collateral_left), (n(15_000_000_000), n(7_875_000_000_000_000_000), n(2_125_000_000_000_000_000)));
}

#[test]
fn a_small_side_can_be_closed_at_once() {
    let near = WAD * 97 / 100;
    assert_eq!(done(&call(10 * ETHER, 1_999, near, 1_999)).debt_left, U256::ZERO);
    assert_eq!(done(&call(10 * ETHER, 2_000, near, 2_000)).debt_left, n(1_000_000_000), "2000 is not small");
    // One unit at 2000 is not small, and a little less is. The collateral then pays for all it can.
    let short = done(&call(ETHER - 1, 15_000, near, 15_000));
    assert_eq!((short.collateral_left, short.repaid), (U256::ZERO, n(1_904_761_904)));
}

#[test]
fn when_the_collateral_is_not_enough_less_debt_is_repaid() {
    // 2000 / 1.05 = 1904.7619047..., rounded half up to the sixth decimal.
    let s = done(&call(ETHER, 15_000, WAD * 9 / 10, 15_000));
    assert_eq!((s.seized, s.repaid, s.collateral_left, s.debt_left), (n(ETHER), n(1_904_761_905), U256::ZERO, n(13_095_238_095)));
}

#[test]
fn what_is_left_is_worth_a_thousand_or_nothing() {
    let low = WAD * 9 / 10;
    assert_eq!(seizure(&call(10 * ETHER, 15_000, low, 14_001)).unwrap(), Outcome::MustNotLeaveDust);
    assert_eq!(done(&call(10 * ETHER, 15_000, low, 14_000)).debt_left, n(1_000_000_000));
    // 9000 of debt take 4.725 units. Of 5.225 half a unit stays, which is worth exactly 1000.
    let units = 5_225_000_000_000_000_000;
    assert_eq!(done(&call(units, 15_000, low, 9_000)).collateral_left, n(ETHER / 2));
    assert_eq!(seizure(&call(units - 1, 15_000, low, 9_000)).unwrap(), Outcome::MustNotLeaveDust);
}

#[test]
fn at_a_limit_nothing_is_cut_down_to_it() {
    // 1000 units and the smallest part of one, at 3. Their value is cut to 3000, which is half of the whole debt and not above it.
    let mut c = call(10 * ETHER, 0, WAD * 97 / 100, 0);
    c.debt = Debt { balance: n(1_000 * ETHER + 1), decimals: 18, price: Some(n(300_000_000)) };
    (c.total_debt_base, c.debt_to_cover) = (n(6_000 * 100_000_000), n(2_000 * ETHER));
    assert_eq!(done(&c).debt_left, U256::ZERO);
    // 1000.000001 of debt are worth 0.500000 units of 6 decimals, with 5 percent on top 0.525000. That is all there is, and enough.
    let mut c = call(525_000, 0, WAD * 9 / 10, 0);
    c.collateral.decimals = 6;
    (c.debt.balance, c.debt_to_cover) = (n(1_000_000_001), n(1_000_000_001));
    let s = done(&c);
    assert_eq!((s.repaid, s.seized, s.collateral_left), (n(1_000_000_001), n(525_000), U256::ZERO));
}

#[test]
fn a_call_without_effect_says_why() {
    assert_eq!(seizure(&call(ETHER, 100, WAD, 100)).unwrap(), Outcome::Healthy);
    for (ether, debt, offered) in [(0, 100, 100), (ETHER, 0, 100), (ETHER, 100, 0)] {
        assert_eq!(seizure(&call(ether, debt, WAD - 1, offered)).unwrap(), Outcome::NothingToLiquidate);
    }
}

#[test]
fn what_was_not_read_and_what_cannot_be_gets_no_number() {
    let good = call(10 * ETHER, 15_000, WAD / 2, 15_000);
    let with = |change: fn(&mut Call)| {
        let mut c = good.clone();
        change(&mut c);
        code(&c)
    };
    assert_eq!(code(&Call { release: "aave-v3.8".into(), ..good.clone() }), "unsupported_rounding_profile");
    assert_eq!(with(|c| c.release = "aave-v2".into()), "unsupported_rounding_profile");
    assert_eq!(with(|c| c.collateral.price = None), "missing_price");
    assert_eq!(with(|c| c.collateral.price = Some(U256::ZERO)), "missing_price");
    assert_eq!(with(|c| c.debt.price = None), "missing_price");
    assert_eq!(with(|c| c.collateral.bonus_bps = 9_999), "liquidation_parameters");
    assert_eq!(with(|c| c.collateral.protocol_fee_bps = 10_001), "liquidation_parameters");
    assert_eq!(with(|c| c.debt.price = Some(U256::MAX)), "u256_overflow");
    // The value of the collateral is part of every call, also when all of the debt may be repaid.
    assert_eq!(with(|c| c.collateral.balance = U256::MAX), "u256_overflow");
    assert_eq!(with(|c| c.collateral.bonus_bps = 20_001), "liquidation_parameters");
    let decimals: [fn(&mut Call); 3] = [|c| c.collateral.decimals = 37, |c| c.debt.decimals = 37, |c| c.base_decimals = 37];
    for change in decimals {
        assert_eq!(with(change), "liquidation_parameters");
    }
    // A call that has no effect is still a call with sound parameters and known prices.
    let healthy = Call { health_factor_wad: n(WAD), ..good.clone() };
    assert_eq!(code(&Call { base_decimals: 37, ..healthy.clone() }), "liquidation_parameters");
    assert_eq!(code(&Call { debt: Debt { price: None, ..good.debt }, ..healthy }), "missing_price");
    let mut widest = good.clone();
    (widest.collateral.bonus_bps, widest.collateral.balance) = (20_000, n(100 * ETHER));
    assert_eq!(done(&widest).seized, n(15 * ETHER), "7.5 units and as many on top");
    // The ends of the allowed parameters.
    let mut free = good;
    (free.collateral.bonus_bps, free.collateral.protocol_fee_bps) = (10_000, 10_000);
    let s = done(&free);
    assert_eq!((s.seized, s.protocol_fee), (n(7_500_000_000_000_000_000), U256::ZERO), "without a bonus there is no fee");
}

#[test]
fn a_call_makes_no_token_and_never_takes_more_than_there_is() {
    let mut g = Gen::new(215);
    let mut reached = 0;
    for _ in 0..3_000 {
        let mut c = call(1, 1, 1, 1);
        c.release = g.pick(&["aave-v3.3", "aave-v3.4", "aave-v3.5", "aave-v3.6", "aave-v3.7"]).into();
        c.collateral = Collateral {
            balance: g.big(n(1), n(1_000 * ETHER)),
            decimals: g.pick(&[6, 8, 18]),
            price: Some(g.num(1, 1_000_000_000_000)),
            bonus_bps: g.pick(&[10_000, 10_500, 11_500]),
            protocol_fee_bps: g.pick(&[0, 1_000, 10_000]),
        };
        c.debt = Debt { balance: g.big(n(1), n(1_000 * ETHER)), decimals: g.pick(&[6, 8, 18]), price: Some(g.num(1, 1_000_000_000_000)) };
        c.health_factor_wad = g.big(n(0), n(WAD - 1));
        c.debt_to_cover = g.big(n(1), n(1_000 * ETHER));
        let Ok(Outcome::Liquidated(s)) = seizure(&c) else { continue };
        reached += 1;
        assert!(s.repaid <= c.debt_to_cover && s.repaid <= c.debt.balance && s.seized <= c.collateral.balance, "{c:?}");
        assert_eq!(s.repaid.plus(s.debt_left).unwrap(), c.debt.balance);
        assert_eq!(s.seized.plus(s.collateral_left).unwrap(), c.collateral.balance);
        assert_eq!(s.protocol_fee.plus(s.to_liquidator).unwrap(), s.seized);
    }
    assert!(reached > 500, "{reached}");
}

#[test]
fn from_v3_5_a_debt_is_rounded_up() {
    // 1 unit at 2000 pays for 2000 / 1.05 = 1904.761904(76). The older releases round it half up, which is up here, so take
    // a bonus of 10 percent: 2000 / 1.1 = 1818.181818(18).
    let mut c = call(ETHER, 5_000, WAD / 2, 5_000);
    c.collateral.bonus_bps = 11_000;
    let repaid = |release: &str| done(&Call { release: release.into(), ..c.clone() }).repaid;
    for (release, want) in [("aave-v3.3", 1_818_181_818), ("aave-v3.4", 1_818_181_818), ("aave-v3.5", 1_818_181_819), ("aave-v3.6", 1_818_181_819)] {
        assert_eq!(repaid(release), n(want), "{release}");
    }
    // A debt of 1999.999999995 is worth 2000 when it is rounded up. Then only one half can be repaid, and before all of it.
    let mut c = call(10 * ETHER, 1, WAD * 97 / 100, 1);
    (c.debt.balance, c.debt.decimals, c.total_debt_base) = (n(1_999_999_999_995), 9, n(200_000_000_000));
    c.debt_to_cover = c.debt.balance;
    let repaid = |release: &str| done(&Call { release: release.into(), ..c.clone() }).repaid;
    assert_eq!((repaid("aave-v3.4"), repaid("aave-v3.5")), (n(1_999_999_999_995), n(1_000_000_000_000)));
    // What is left is worth 999.999999995, which is 1000 when it is rounded up.
    let mut c = call(10 * ETHER, 1, WAD / 2, 1);
    (c.debt.balance, c.debt.decimals, c.total_debt_base) = (n(1_999_999_999_995), 9, n(200_000_000_000));
    c.debt_to_cover = n(1_000_000_000_000);
    let outcome = |release: &str| seizure(&Call { release: release.into(), ..c.clone() }).unwrap();
    assert_eq!(outcome("aave-v3.4"), Outcome::MustNotLeaveDust);
    assert!(matches!(outcome("aave-v3.5"), Outcome::Liquidated(_)));
}

#[test]
fn v3_7_rounds_collateral_down_and_the_protocol_fee_up_in_token_units() {
    // At matching prices, two debt units buy two collateral units before the 25% bonus.
    // v3.7 floors 2.5 to 2. Of these, floor(2/1.25) is principal and ceil(1/4) is the fee.
    let mut c = call(10, 0, WAD / 2, 0);
    c.collateral = Collateral { balance: n(10), decimals: 0, price: Some(n(100_000_000)), bonus_bps: 12_500, protocol_fee_bps: 2_500 };
    c.debt = Debt { balance: n(2), decimals: 0, price: Some(n(100_000_000)) };
    c.total_debt_base = n(200_000_000);
    c.debt_to_cover = n(2);
    c.release = "aave-v3.6".into();
    let older = done(&c);
    assert_eq!((older.repaid, older.seized, older.protocol_fee), (n(2), n(3), n(0)));

    c.release = "aave-v3.7".into();
    let latest = done(&c);
    assert_eq!(latest, Seized { repaid: n(2), seized: n(2), protocol_fee: n(1), to_liquidator: n(1), debt_left: n(0), collateral_left: n(8) });

    // In the inverse branch, all two collateral units cover ceil(2/1.25) debt units.
    (c.collateral.balance, c.debt.balance, c.debt_to_cover) = (n(2), n(5), n(5));
    c.total_debt_base = n(500_000_000);
    let capped = done(&c);
    assert_eq!((capped.repaid, capped.seized, capped.debt_left), (n(2), n(2), n(3)));

    let overflow = Call { collateral: Collateral { balance: U256::MAX, ..c.collateral }, ..c.clone() };
    assert_eq!(code(&overflow), "u256_overflow");
    c.base_decimals = 6;
    assert_eq!(code(&c), "liquidation_parameters");
}
