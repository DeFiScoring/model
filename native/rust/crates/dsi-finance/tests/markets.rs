//! Translated from `test/domain/lending/markets.test.mjs`: hand cases, the edge
//! of liquidation, and properties of the Compound III and Morpho Blue modules.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Gen, n};
use dsi_finance::boundary::{Boundary, LowestPrice, fall_ppm, liquidation_price};
use dsi_finance::comet::{self, Absorbed, Asset, Base, Borrower, Curve, INDEX_SCALE, U64_MAX};
use dsi_finance::morpho::{self, Health, Holding, Market, PRICE_SCALE, Part, VIRTUAL_SHARES};
use dsi_finance::morpho_oracle::{self, Feed, Side};
use dsi_finance::u256::WAD;
use dsi_finance::{Result, U256};

const E8: u128 = 100_000_000;
const USDC: u128 = 1_000_000;
const W: u128 = 1_000_000_000_000_000_000;
fn pct(x: u128) -> U256 {
    n(x * W / 100)
}
fn code<T: std::fmt::Debug>(r: Result<T>) -> &'static str {
    r.unwrap_err().code
}
fn ten(e: u32) -> U256 {
    U256::ten_to(e).unwrap()
}
fn asset() -> Asset {
    Asset { balance: WAD, price: Some(n(1000 * E8)), scale: WAD, borrow_factor: pct(80), liquidate_factor: pct(90), liquidation_factor: pct(95) }
}
fn acct(debt: u128, assets: &[Asset]) -> Borrower {
    Borrower { principal: n(debt), borrow_index: INDEX_SCALE, base: Base { price: n(E8), scale: n(USDC) }, assets: assets.to_vec() }
}

#[test]
fn comet_liquidation_starts_below_the_threshold_and_not_at_it() {
    let at = |debt| comet::account(&acct(debt, &[asset()])).unwrap();
    // One unit at 1,000 with 90%: the limit is a debt value of 900.
    assert_eq!([at(900 * USDC).liquidatable, at(900 * USDC + 1).liquidatable], [false, true]);
    assert_eq!([at(800 * USDC).collateralized, at(800 * USDC + 1).collateralized], [true, false], "borrowing stops earlier than liquidation starts");
    assert_eq!(at(300 * USDC).capacity, n(500 * USDC));
    let none = comet::account(&acct(0, &[])).unwrap();
    assert!(!none.liquidatable && none.collateralized);
}
#[test]
fn a_comet_debt_below_one_price_unit_is_not_liquidatable() {
    let a = comet::account(&Borrower { base: Base { price: n(E8), scale: WAD }, ..acct(1, &[]) }).unwrap();
    assert_eq!((a.debt, a.debt_value, a.liquidatable), (n(1), n(0), false));
}
#[test]
fn comet_refuses_an_unread_price_and_never_counts_it_as_zero() {
    let with = |a: Asset| code(comet::account(&acct(1, &[asset(), a])));
    assert_eq!(with(Asset { price: None, ..asset() }), "missing_price");
    assert_eq!(with(Asset { price: Some(n(0)), ..asset() }), "missing_price");
    assert_eq!(with(Asset { borrow_factor: pct(95), ..asset() }), "bad_factor");
    assert_eq!(with(Asset { liquidate_factor: pct(200), ..asset() }), "bad_factor");
    assert_eq!(with(Asset { scale: n(0), ..asset() }), "bad_scale");
    let base = |price, scale| code(comet::account(&Borrower { base: Base { price: n(price), scale: n(scale) }, ..acct(1, &[]) }));
    assert_eq!([base(0, USDC), base(E8, 0)], ["missing_price", "bad_scale"]);
    assert!(comet::account(&acct(1, &[asset(), Asset { balance: n(0), price: None, ..asset() }])).is_ok(), "an asset that is not held needs no price");
    for a in [Asset { borrow_factor: pct(90), ..asset() }, Asset { borrow_factor: n(0), ..asset() }, Asset { liquidate_factor: WAD, ..asset() }] {
        assert!(comet::account(&acct(1, &[a])).is_ok());
    }
}
#[test]
fn comet_interest_is_simple_inside_one_accrual_and_compounds_at_each() {
    let flat = Curve { base: n(0), low: n(0), high: n(0), kink: pct(80) };
    let borrow = Curve { base: ten(12), ..flat }; // one millionth for each second
    let m = comet::Market { supply_index: INDEX_SCALE, borrow_index: INDEX_SCALE, supply_base: n(100), borrow_base: n(50), supply: flat, borrow };
    let after = |m: &comet::Market, s| comet::accrue(m, s).unwrap();
    assert_eq!(after(&m, 100_000).borrow_index, n(1_100_000_000_000_000));
    assert_eq!(after(&after(&m, 50_000), 50_000).borrow_index, n(1_102_500_000_000_000));
    assert_eq!(after(&m, 0), m);
    let k = Curve { base: ten(9), low: n(2_000_000_000), high: n(50_000_000_000), kink: pct(80) };
    let rate = |borrowed| comet::rates(&comet::Market { borrow_base: n(borrowed), borrow: k, ..m }).unwrap().2;
    assert_eq!([rate(80), rate(90)], [n(2_600_000_000), n(7_600_000_000)], "the kink belongs to the low slope");
    assert_eq!(comet::rates(&comet::Market { supply_base: n(0), ..m }).unwrap().0, n(0));
    let top = comet::Market { borrow_index: U64_MAX, borrow: flat, ..m };
    assert_eq!(after(&top, 1).borrow_index, U64_MAX);
    assert_eq!(code(comet::accrue(&comet::Market { borrow_index: U64_MAX.plus(n(1)).unwrap(), ..top }, 1)), "u64_overflow");
    assert_eq!(code(comet::rates(&comet::Market { borrow: Curve { base: U64_MAX.plus(n(1)).unwrap(), ..flat }, ..m })), "u64_overflow");
    let three = INDEX_SCALE.times(n(3)).unwrap();
    assert_eq!((comet::principal_of(n(10), three), comet::debt_of(n(4), three)), (Ok(n(4)), Ok(n(12))));
}
#[test]
fn comet_absorb_takes_all_collateral_and_leaves_a_balance_or_a_shortfall() {
    let run = |debt| comet::absorb(&acct(debt, &[asset()])).unwrap();
    // 1,000 x 95% is 950. A debt of 920 leaves 30 to the account, and one of 1,000 leaves 50 to the reserves.
    assert_eq!(run(920 * USDC), Some(Absorbed { credit: n(950 * E8), supplied: n(30 * USDC), shortfall: n(0) }));
    assert_eq!(run(1000 * USDC).unwrap().shortfall, n(50 * USDC));
    assert_eq!(run(900 * USDC), None);
    let base = Base { price: n(E8), scale: n(USDC) };
    // A discount of 60% of 5% is 3%, so 970 of base buys one unit at 1,000.
    assert_eq!(comet::quote(n(970 * USDC), base, &asset(), pct(60)), Ok(WAD));
    assert_eq!(code(comet::quote(n(1), base, &Asset { price: None, ..asset() }, pct(60))), "missing_price");
    assert_eq!(code(comet::quote(n(1), base, &Asset { liquidation_factor: pct(101), ..asset() }, pct(60))), "bad_factor");
    assert_eq!(code(comet::quote(n(1), base, &Asset { liquidation_factor: n(0), ..asset() }, pct(101))), "bad_factor");
    assert_eq!(code(comet::quote(n(1), Base { scale: n(0), ..base }, &asset(), pct(60))), "bad_scale");
    let bare = |liquidation_factor| {
        let a = Asset { balance: n(100), price: Some(n(1)), scale: n(1), borrow_factor: n(0), liquidate_factor: n(0), liquidation_factor };
        comet::absorb(&Borrower { base: Base { price: n(1), scale: n(1) }, ..acct(100, &[a]) }).map(|x| x.unwrap().shortfall)
    };
    assert_eq!((bare(WAD), bare(n(0))), (Ok(n(0)), Ok(n(100))));
    assert_eq!(code(bare(WAD.plus(n(1)).unwrap())), "bad_factor");
}
#[test]
fn what_can_be_borrowed_counts_the_rounding_of_the_new_principal() {
    let at = |principal, index: u128, limit, price| {
        let a = Asset { balance: n(limit), price: Some(n(1)), scale: n(1), borrow_factor: WAD, liquidate_factor: WAD, liquidation_factor: WAD };
        comet::account(&Borrower {
            principal: n(principal),
            borrow_index: INDEX_SCALE.times(n(index)).unwrap(),
            base: Base { price: n(price), scale: n(1) },
            assets: vec![a],
        })
        .unwrap()
        .capacity
    };
    assert_eq!(at(0, 2, 1, 1), n(0), "borrowing one makes a principal of one, which is a debt of two");
    assert_eq!([at(0, 2, 3, 1), at(1, 2, 4, 1), at(0, 1, 7, 2), at(5, 1, 4, 1)], [n(2), n(2), n(3), n(0)]);
    let index = |borrow_index| comet::account(&Borrower { borrow_index, base: Base { price: n(1), scale: n(1) }, ..acct(1, &[]) });
    for bad in [INDEX_SCALE.minus(n(1)).unwrap(), U64_MAX.plus(n(1)).unwrap()] {
        assert_eq!(code(index(bad)), "bad_index");
    }
    assert!(index(U64_MAX).unwrap().liquidatable);
}
#[test]
fn the_limits_of_what_can_be_borrowed_hold_on_the_contract_side() {
    // The largest loan is allowed by the contract's own steps, and one more is not.
    let mut some = 0;
    for i in 0..1000 {
        let mut b = comet_case(&mut Gen::new(31_000 + i));
        b.principal = b.principal.over(n(4)).unwrap();
        let a = comet::account(&b).unwrap();
        let allowed = |more: U256| {
            comet::account(&Borrower { principal: comet::principal_of(a.debt.plus(more).unwrap(), b.borrow_index).unwrap(), ..b.clone() })
                .unwrap()
                .collateralized
        };
        if !a.capacity.is_zero() {
            some += 1;
            assert!(allowed(a.capacity), "case {i}");
        }
        assert!(!allowed(a.capacity.plus(n(1)).unwrap()), "case {i}");
    }
    assert!(some > 300, "{some}");
}

fn book() -> Market {
    Market { borrow_assets: n(1000 * USDC), borrow_shares: n(1000 * USDC * USDC), lltv: pct(80) }
}
#[test]
fn morpho_debt_rounds_up_with_one_virtual_asset_and_a_million_virtual_shares() {
    let m = Market { borrow_assets: n(999), borrow_shares: n(1_000_000), lltv: pct(80) }; // 1000 for 2,000,000 shares
    assert_eq!((m.assets_up(n(1)), m.assets_down(n(1)), m.assets_up(n(1_000_000)), m.shares_up(n(1))), (Ok(n(1)), Ok(n(0)), Ok(n(500)), Ok(n(2000))));
    assert_eq!(VIRTUAL_SHARES, n(1_000_000));
}
#[test]
fn the_morpho_limit_is_included_and_interest_comes_before_the_check() {
    let price = ten(24).times(n(125)).unwrap();
    let m = Market { borrow_assets: n(100 * USDC - 1), borrow_shares: n(100 * USDC * USDC - USDC), lltv: pct(80) };
    let p = Holding { shares: n(100 * USDC * USDC), collateral: WAD };
    assert_eq!(
        morpho::position(p, &m, price),
        Ok(Health { debt: n(100 * USDC), value: n(125 * USDC), limit: n(100 * USDC), liquidatable: false, headroom: n(0) })
    );
    assert!(morpho::position(p, &m.accrue(ten(9), 3600).unwrap(), price).unwrap().liquidatable);
    assert!(!morpho::position(Holding { shares: n(0), collateral: n(0) }, &m, price).unwrap().liquidatable);
    assert_eq!(m.accrue(n(5), 0), Ok(m));
    assert_eq!(code(morpho::position(p, &Market { lltv: WAD, ..m }, price)), "bad_factor");
}
#[test]
fn the_morpho_incentive_a_partial_liquidation_and_bad_debt() {
    // 1 / (1 - 0.3 x 0.2) is 1.0638297..., and at 38.5% the cap of 1.15 holds.
    assert_eq!(morpho::incentive(pct(80)), Ok(n(1_063_829_787_234_042_553)));
    assert_eq!(morpho::incentive(n(385 * W / 1000)), Ok(pct(115)));
    assert_eq!(code(morpho::incentive(pct(101))), "bad_factor");
    let (m, price) = (book(), ten(24).times(n(90)).unwrap());
    let p = Holding { shares: n(100 * USDC * USDC), collateral: WAD };
    let run = |p, part| morpho::liquidate(p, &m, price, part).map(|l| l.expect("it can be liquidated"));
    let all = run(p, Part::Seize(WAD)).unwrap();
    // The incentive was cut, so 90 / 1.06382... is a little above 84.6 and rounds up.
    assert_eq!((all.repaid, all.bad_debt, all.left), (n(84_600_001), n(15_399_999), Holding { shares: n(0), collateral: n(0) }));
    assert_eq!(all.market.borrow_assets, n(900 * USDC), "what was repaid and what was lost leave together");
    assert_eq!(run(p, Part::Seize(WAD.over(n(2)).unwrap())).unwrap().bad_debt, n(0), "collateral is left, so nothing is written off");
    // By shares: one share is one millionth of a unit.
    let half = run(p, Part::Repay(n(50 * USDC * USDC))).unwrap();
    let seized = n(50 * USDC * 1_063_829_787_234_042_553 / W).times(PRICE_SCALE).unwrap().over(price).unwrap();
    assert_eq!((half.repaid, half.seized, half.bad_debt, half.left.shares), (n(50 * USDC), seized, n(0), n(50 * USDC * USDC)));
    assert_eq!((half.market.borrow_assets, half.left.collateral), (n(950 * USDC), WAD.minus(seized).unwrap()));
    assert_eq!(code(run(p, Part::Repay(p.shares))), "exceeds_position", "more collateral than there is");
    assert_eq!(code(run(p, Part::Seize(n(2 * W)))), "exceeds_position");
    let rich = Holding { collateral: n(13 * W / 10), ..p };
    assert_eq!(run(rich, Part::Repay(p.shares)).unwrap().left.shares, n(0), "every share can be repaid");
    assert_eq!(code(run(rich, Part::Repay(p.shares.plus(n(1)).unwrap()))), "exceeds_position");
    for none in [Part::Seize(n(0)), Part::Repay(n(0))] {
        assert_eq!(code(morpho::liquidate(p, &m, price, none)), "one_amount_required");
    }
    assert_eq!(morpho::liquidate(p, &m, ten(24).times(n(126)).unwrap(), Part::Seize(n(1))), Ok(None));
}
#[test]
fn a_morpho_price_of_zero_is_an_answer() {
    let m = Market { borrow_assets: n(100), borrow_shares: n(100_000_000), lltv: pct(50) };
    let p = Holding { shares: n(100_000_000), collateral: n(200) };
    let at_zero = |p| morpho::position(p, &m, n(0)).unwrap();
    assert_eq!((at_zero(p).limit, at_zero(p).liquidatable, at_zero(Holding { shares: n(0), ..p }).liquidatable), (n(0), true, false));
    // Collateral that is worth nothing repays nothing, so the suppliers carry all of it.
    let r = morpho::liquidate(p, &m, n(0), Part::Seize(n(200))).unwrap().unwrap();
    assert_eq!((r.repaid, r.repaid_shares, r.bad_debt, r.left.shares), (n(0), n(0), n(100), n(0)));
    assert_eq!((r.market.borrow_assets, r.market.borrow_shares), (n(0), n(0)));
    assert_eq!(code(morpho::liquidate(p, &m, n(0), Part::Repay(n(1)))), "division_by_zero", "the contract divides by the price here and stops");
    assert_eq!(code(morpho::liquidate(Holding { shares: n(100_000_001), ..p }, &m, n(0), Part::Seize(n(1)))), "inconsistent_market");
}

/// A borrower within a few units of liquidation.
fn comet_case(g: &mut Gen) -> Borrower {
    let assets = (0..g.int(1, 5)).map(|_| {
        let mut f = [g.int(1, 99), g.int(1, 99), g.int(1, 99)];
        f.sort_unstable();
        let [a, b, c] = f.map(|x| pct(u128::try_from(x).unwrap()));
        let (balance, price) = (ten(u32::try_from(g.int(1, 14)).unwrap()), ten(u32::try_from(g.int(1, 13)).unwrap()));
        Asset {
            balance: g.big(n(0), balance),
            price: Some(g.big(n(1), price)),
            scale: ten(g.pick(&[0, 6, 8, 18])),
            borrow_factor: a,
            liquidate_factor: b,
            liquidation_factor: c,
        }
    });
    let assets = assets.collect();
    let base = Base { price: g.num(90_000_000, 110_000_000), scale: ten(g.pick(&[6, 18])) };
    let mut b = Borrower { principal: n(1), borrow_index: INDEX_SCALE.plus(g.big(n(0), INDEX_SCALE)).unwrap(), base, assets };
    let limit = comet::account(&b).unwrap().liquidation;
    let debt = limit.times(base.scale).unwrap().over(base.price).unwrap().plus(g.num(0, 6)).unwrap().minus_or_zero(n(3));
    b.principal = comet::principal_of(debt, b.borrow_index).unwrap().max(n(1));
    b
}
/// A position within a few units of liquidation, with its accrued market and a price.
fn morpho_case(g: &mut Gen) -> (Holding, Market, U256) {
    let borrow_assets = g.num(1, 1 << 45);
    let m = Market { borrow_assets, borrow_shares: borrow_assets.times(g.num(900_000, 1_000_000)).unwrap(), lltv: pct(u128::try_from(g.int(1, 99)).unwrap()) };
    let shares = m.borrow_shares.over(g.num(1, 9)).unwrap().plus(n(1)).unwrap().min(m.borrow_shares);
    let price = g.num(1, 1_000_000_000).times(ten(u32::try_from(g.int(20, 34)).unwrap())).unwrap();
    let m = m.accrue(g.num(0, 10_000_000_000), u64::try_from(g.int(0, 1_000_000)).unwrap()).unwrap();
    let value = m.assets_up(shares).unwrap().times(WAD).unwrap().over(m.lltv).unwrap();
    let collateral = value.times(PRICE_SCALE).unwrap().over(price).unwrap().plus(g.num(0, 4)).unwrap().minus_or_zero(n(2)).max(n(1));
    (Holding { shares, collateral }, m, price)
}
#[test]
fn the_liquidation_price_is_exact() {
    let mut found = 0;
    for i in 0..600 {
        let mut g = Gen::new(41_000 + i);
        let b = comet_case(&mut g);
        let at = |price| {
            let mut b = b.clone();
            b.assets[0].price = Some(price);
            comet::account(&b).map(|a| a.liquidatable)
        };
        let now = b.assets[0].price.unwrap();
        match liquidation_price(at, now, LowestPrice::One).unwrap() {
            Boundary::Already => assert!(at(now).unwrap()),
            Boundary::Never => assert!(!at(n(1)).unwrap()),
            Boundary::At(x) => {
                found += 1;
                assert!(at(x).unwrap() && !at(x.plus(n(1)).unwrap()).unwrap());
            }
        }
        let (p, m, price) = morpho_case(&mut g);
        let at = |price| morpho::position(p, &m, price).map(|h| h.liquidatable);
        match liquidation_price(at, price.times(n(2)).unwrap(), LowestPrice::Zero).unwrap() {
            Boundary::Already => {}
            Boundary::Never => assert!(!at(n(0)).unwrap()),
            Boundary::At(x) => {
                found += 1;
                assert!(at(x).unwrap() && !at(x.plus(n(1)).unwrap()).unwrap());
            }
        }
    }
    assert!(found > 400, "{found}");
    let only_zero = |p: U256| Ok(p.is_zero());
    assert_eq!(liquidation_price(only_zero, n(9), LowestPrice::Zero), Ok(Boundary::At(n(0))), "safe at 1 and not at 0");
    assert_eq!(liquidation_price(only_zero, n(9), LowestPrice::One), Ok(Boundary::Never));
    assert_eq!(liquidation_price(|_| Ok(true), n(1), LowestPrice::One), Ok(Boundary::Already));
    assert_eq!(liquidation_price(|x| Ok(x < n(2)), n(2), LowestPrice::One), Ok(Boundary::At(n(1))));
    assert_eq!(liquidation_price(|x| Ok(x < U256::MAX), U256::MAX, LowestPrice::One), U256::MAX.minus(n(1)).map(Boundary::At));
    assert_eq!(code(liquidation_price(|_| Ok(false), n(0), LowestPrice::Zero)), "missing_price");
    assert_eq!(code(liquidation_price(|_| n(0).minus(n(1)).map(|_| true), n(1), LowestPrice::Zero)), "u256_underflow");
    assert_eq!(fall_ppm(n(1000 * E8), n(750 * E8)), Ok(n(250_000)));
    assert_eq!(fall_ppm(n(3), n(1)), Ok(n(666_666)), "never overstated");
}
#[test]
fn more_collateral_a_higher_price_or_less_debt_never_makes_a_position_worse() {
    let mut safe = 0;
    for i in 0..1500 {
        let mut g = Gen::new(51_000 + i);
        let b = comet_case(&mut g);
        if !comet::account(&b).unwrap().liquidatable {
            safe += 1;
            let one = n(1);
            let change = |f: &dyn Fn(&mut Borrower)| {
                let mut b = b.clone();
                f(&mut b);
                comet::account(&b).unwrap().liquidatable
            };
            assert!(!change(&|b| b.assets[0].balance = b.assets[0].balance.plus(one).unwrap()));
            assert!(!change(&|b| b.assets[0].price = Some(b.assets[0].price.unwrap().plus(one).unwrap())));
            assert!(!change(&|b| b.principal = b.principal.minus(one).unwrap()));
        }
        let (p, m, price) = morpho_case(&mut g);
        if !morpho::position(p, &m, price).unwrap().liquidatable {
            safe += 1;
            let one = n(1);
            for (p, price) in [
                (Holding { collateral: p.collateral.plus(one).unwrap(), ..p }, price),
                (p, price.plus(one).unwrap()),
                (Holding { shares: p.shares.minus(one).unwrap(), ..p }, price),
            ] {
                assert!(!morpho::position(p, &m, price).unwrap().liquidatable);
            }
        }
    }
    assert!(safe > 500, "{safe}");
}
#[test]
fn a_liquidation_conserves_shares_and_never_loses_debt() {
    let mut done = 0;
    for i in 0..2000 {
        let mut g = Gen::new(61_000 + i);
        let (p, m, price) = morpho_case(&mut g);
        let part = Part::Seize(p.collateral.over(g.num(1, 4)).unwrap().max(n(1)));
        let Ok(Some(l)) = morpho::liquidate(p, &m, price, part) else { continue };
        done += 1;
        assert_eq!(l.left.collateral.plus(l.seized), Ok(p.collateral));
        let others = m.borrow_shares.minus(p.shares).unwrap();
        assert_eq!(l.market.borrow_shares, others.plus(l.left.shares).unwrap());
        assert_eq!(l.market.borrow_assets, m.borrow_assets.minus_or_zero(l.repaid).minus(l.bad_debt).unwrap());
        assert!(l.bad_debt.is_zero() || l.left.collateral.is_zero());
    }
    assert!(done > 300, "{done}");
}

fn usd(x: u128) -> Feed {
    Feed { answer: Some(n(x * E8)), decimals: 8 }
}
fn token(decimals: u32, feeds: &[Feed]) -> Side {
    Side { decimals, feeds: feeds.to_vec(), vault: None }
}
#[test]
fn the_morpho_oracle_by_hand() {
    let price = |b: &Side, q: &Side| morpho_oracle::price(b, q).unwrap();
    let times = |k, e| ten(e).times(n(k)).unwrap();
    // 2,000 loan tokens of 6 decimals for one collateral token of 18.
    let p = price(&token(18, &[usd(2000)]), &token(6, &[]));
    assert_eq!((p.price, p.scale_factor, p.exact.to_string(), p.lost_ppb.to_string()), (times(2000, 24), ten(16), times(2000, 24).to_string(), "0".into()));
    assert_eq!(price(&token(18, &[usd(2000)]), &token(8, &[usd(50_000)])).price, times(4, 24), "2,000 against 50,000 is 0.04");
    let share = |sample, assets, base: Side| Side { vault: Some((sample, assets)), ..base };
    assert_eq!(price(&share(WAD, n(11 * W / 10), token(18, &[usd(2000)])), &token(6, &[usd(1)])).price, times(2200, 24), "a vault share worth 1.1");
    assert_eq!(
        price(&share(WAD, WAD, token(18, &[usd(2000)])), &token(6, &[])).price,
        n(0),
        "without a quote feed this sample is larger than the scale, and the contract answers zero"
    );
    assert_eq!(price(&token(6, &[]), &token(6, &[])).price, ten(36));
    // 36 + 0 - 18 - 18 leaves a scale of one, so a price of 2/3 becomes nothing.
    let thin = price(&token(18, &[Feed { answer: Some(n(2)), decimals: 18 }]), &token(0, &[Feed { answer: Some(n(3)), decimals: 0 }]));
    assert_eq!((thin.price, thin.scale_factor, thin.exact.to_string(), thin.lost_ppb.to_string()), (n(0), n(1), "2/3".into(), "1000000000".into()));
    let zero = price(&token(18, &[Feed { answer: Some(n(0)), decimals: 8 }]), &token(6, &[]));
    assert_eq!((zero.price, zero.lost_ppb.to_string()), (n(0), "0".into()), "a zero answer is passed on");
    // 10^35 x 1 / 3 is cut before the rate comes in, and 10 / 3 becomes 3.
    assert_eq!(price(&share(n(3), n(9), token(36, &[])), &token(0, &[])).price, n(0));
    assert_eq!(price(&share(n(3), n(9), token(35, &[])), &token(0, &[])).price, n(27), "the exact price is 30");
    assert_eq!(price(&token(77, &[]), &token(77, &[])).price, ten(36));
    assert_eq!(price(&token(0, &[Feed { answer: Some(ten(76)), decimals: 76 }]), &token(40, &[])).price, ten(76));
    assert_eq!(price(&share(n(1), n(0), token(0, &[])), &token(0, &[])).price, n(0));
}
#[test]
fn the_morpho_oracle_refuses_what_the_contract_cannot_hold() {
    let one = Feed { answer: Some(n(1)), decimals: 0 };
    let (none, negative) = (Feed { answer: None, ..one }, Feed { answer: Some(U256::MAX_SIGNED.plus(n(1)).unwrap()), ..one });
    let b = token(18, &[]);
    let vault = |sample, assets| Side { vault: Some((sample, assets)), ..b.clone() };
    let cases = [
        (token(37, &[]), token(0, &[]), "scale_below_one"),
        (b.clone(), token(18, &[Feed { answer: Some(n(0)), decimals: 8 }]), "quote_is_zero"),
        (token(18, &[one; 3]), b.clone(), "at_most_two_feeds"),
        (vault(n(0), n(1)), b.clone(), "bad_vault_rate"),
        (token(78, &[]), b.clone(), "bad_decimals"),
        (token(0, &[Feed { decimals: 78, ..one }]), b.clone(), "bad_decimals"),
        (token(0, &[Feed { answer: Some(ten(41)), decimals: 0 }]), token(1, &[]), "u256_overflow"),
        (token(0, &[]), token(42, &[]), "u256_overflow"),
        (token(0, &[none]), b.clone(), "missing_price"),
        (b.clone(), token(18, &[negative]), "invalid_price"),
        // The feeds are asked first, so nothing else hides a negative answer.
        (token(0, &[none, negative]), token(18, &[Feed { answer: Some(n(0)), decimals: 0 }]), "invalid_price"),
        (token(0, &[none]), token(78, &[negative]), "invalid_price"),
    ];
    for (base, quote, want) in cases {
        assert_eq!(code(morpho_oracle::price(&base, &quote)), want);
    }
    let largest = Side { feeds: vec![Feed { answer: Some(U256::MAX_SIGNED), decimals: 36 }], ..token(0, &[]) };
    assert_eq!(morpho_oracle::price(&largest, &token(0, &[])).unwrap().price, U256::MAX_SIGNED);
    assert_eq!(U256::MAX_SIGNED.big(), (num_bigint::BigInt::from(1) << 255) - 1);
}

#[test]
fn a_market_with_a_limit_of_zero_is_idle_and_lends_nothing() {
    let m = morpho::Market { borrow_assets: n(0), borrow_shares: n(0), lltv: n(0) };
    let p = Holding { shares: n(0), collateral: n(5) };
    let h = morpho::position(p, &m, morpho::PRICE_SCALE).unwrap();
    assert_eq!((h.value, h.limit, h.liquidatable, morpho::borrowable(p, &m, morpho::PRICE_SCALE).unwrap()), (n(5), n(0), false, n(0)));
    let bad = morpho::Market { lltv: WAD, ..m };
    assert_eq!(code(morpho::position(p, &bad, n(1))), "bad_factor");
    assert_eq!(code(morpho::liquidate(p, &bad, n(1), morpho::Part::Seize(n(0)))), "bad_factor");
}
/// The old code called the headroom the capacity, and the contract refuses a loan of that size.
#[test]
fn the_largest_morpho_loan_can_be_below_the_headroom() {
    let (mut some, mut below) = (0, 0);
    for i in 0..1000 {
        let mut g = Gen::new(77_000 + i);
        let mut small = |top: i64| g.num(0, top - 1);
        let (others, own) = (small(1000), small(500));
        let m = morpho::Market { borrow_assets: small(1_000_000_000), borrow_shares: others.plus(own).unwrap(), lltv: WAD.over(n(2)).unwrap() };
        let p = Holding { shares: own, collateral: small(90_000_000) };
        let h = morpho::position(p, &m, morpho::PRICE_SCALE).unwrap();
        let most = morpho::borrowable(p, &m, morpho::PRICE_SCALE).unwrap();
        let after = |loan: U256| {
            let new = m.shares_up(loan).unwrap();
            let next = morpho::Market { borrow_assets: m.borrow_assets.plus(loan).unwrap(), borrow_shares: m.borrow_shares.plus(new).unwrap(), ..m };
            next.assets_up(p.shares.plus(new).unwrap()).unwrap() <= h.limit
        };
        assert!(most <= h.headroom && !after(most.plus(n(1)).unwrap()), "case {i}");
        if !most.is_zero() {
            some += 1;
            assert!(after(most), "case {i}");
        }
        below += i32::from(most < h.headroom);
    }
    assert!(some > 300 && below > 20, "{some} {below}");
}
#[test]
fn comet_checks_every_factor_before_it_adds_and_sells_nothing_at_a_base_price_of_zero() {
    let over = Asset { liquidate_factor: WAD.plus(n(1)).unwrap(), ..asset() };
    let huge = Asset { balance: U256::MAX, price: Some(U256::MAX), scale: n(1), ..asset() };
    assert_eq!(code(comet::account(&acct(1, &[huge, over]))), "bad_factor");
    assert_eq!(code(comet::quote(n(5), Base { price: n(0), scale: n(1) }, &asset(), n(0))), "missing_price");
}
