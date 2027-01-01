//! Translated from `test/domain/lending/observed.test.mjs`: failed, stale and
//! mixed reads. The general test puts possible values in the place of unread
//! ones and asks the full calculation, so it does not repeat the bounds.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Gen, n};
use dsi_finance::comet::{self, Asset, Base, Borrower, INDEX_SCALE, U64_MAX};
use dsi_finance::morpho::{self, Holding, Market, PRICE_SCALE};
use dsi_finance::observed::{
    CometAsset, CometReadings, Context, Lowest, MorphoReadings, Position, Reading, Use, Verdict, change, comet_position, morpho_position, positions,
    reading_problem,
};
use dsi_finance::u256::WAD;
use dsi_finance::{Result, U256};
use dsi_replay::rational::Rat;
use std::collections::BTreeSet;

const CTX: Context = Context { block: 100, as_of: 10_000, max_price_age: 3_600 };
const E8: u128 = 100_000_000;
const USDC: u128 = 1_000_000;
const W: u128 = 1_000_000_000_000_000_000;
fn pct(x: u128) -> U256 {
    n(x * W / 100)
}
fn ten(e: u32) -> U256 {
    U256::ten_to(e).unwrap()
}
fn ok(value: U256) -> Reading {
    Reading::Observed { value, block: 100, updated_at: None }
}
fn timed(value: U256, at: u64) -> Reading {
    Reading::Observed { value, block: 100, updated_at: Some(at) }
}
fn px(value: U256) -> Reading {
    timed(value, 9_000)
}
fn failed() -> Reading {
    Reading::Failed("timeout".into())
}
fn code<T: std::fmt::Debug>(r: Result<T>) -> &'static str {
    r.unwrap_err().code
}
fn asset(id: &str) -> CometAsset {
    CometAsset { id: id.into(), balance: ok(WAD), price: px(n(1000 * E8)), scale: WAD, liquidate_factor: pct(90) }
}
fn comp(debt: u128, assets: &[CometAsset]) -> CometReadings {
    CometReadings {
        id: "comp".into(),
        principal: ok(n(debt)),
        borrow_index: ok(INDEX_SCALE),
        base_price: px(n(E8)),
        base_scale: n(USDC),
        assets: assets.to_vec(),
        assets_listed: true,
    }
}
/// One unit of collateral at 1,000 with 80%: the limit is a debt of 800.
fn blue(debt: u128) -> MorphoReadings {
    MorphoReadings {
        id: "morpho".into(),
        shares: ok(n(debt * USDC * USDC)),
        collateral: ok(WAD),
        price: px(ten(27)),
        lltv: pct(80),
        borrow_assets: ok(n(1000 * USDC)),
        borrow_shares: ok(n(1000 * USDC * USDC)),
        last_update: ok(n(10_000)),
        rate: ok(n(0)),
    }
}
fn c(p: &CometReadings) -> Position {
    comet_position(p, &CTX).unwrap()
}
fn m(p: &MorphoReadings) -> Position {
    morpho_position(p, &CTX).unwrap()
}
fn says(p: &Position) -> [Option<bool>; 2] {
    [p.contract.liquidatable, p.current.liquidatable]
}
fn health(v: &Verdict) -> [Option<String>; 2] {
    [&v.lower, &v.upper].map(|h| h.as_ref().map(ToString::to_string))
}
fn some(x: &str) -> Option<String> {
    Some(x.into())
}
const UNSURE: [Option<bool>; 2] = [None, None];
const SAFE: [Option<bool>; 2] = [Some(false), Some(false)];
const BREACH: [Option<bool>; 2] = [Some(true), Some(true)];

#[test]
fn complete_reads_give_the_verdict_of_the_full_calculation() {
    let a = c(&comp(900 * USDC, &[asset("weth")]));
    assert_eq!((a.unread.len(), a.current.liquidatable, health(&a.current)), (0, Some(false), [some("1"), some("1")]));
    assert_eq!(says(&c(&comp(900 * USDC + 1, &[asset("weth")]))), BREACH);
    let b = m(&blue(400));
    assert_eq!((b.unread.len(), b.current.liquidatable, health(&b.current)), (0, Some(false), [some("2"), some("2")]));
    assert_eq!(says(&m(&blue(801))), BREACH);
    assert_eq!((a.method, b.method), (comet::METHOD, morpho::METHOD));
}
#[test]
fn unread_comet_collateral_is_neither_zero_nor_enough() {
    let second = CometAsset { balance: failed(), ..asset("wbtc") };
    let low = c(&comp(950 * USDC, &[asset("weth"), second.clone()]));
    assert_eq!((says(&low), health(&low.current)), (UNSURE, [some("18/19"), None]));
    assert_eq!(low.unread, [("wbtc.balance".into(), "timeout".into())]);
    assert_eq!(says(&c(&comp(900 * USDC, &[asset("weth"), second.clone()]))), SAFE, "the collateral that was read is enough alone");
    let unlisted = c(&CometReadings { assets_listed: false, ..comp(950 * USDC, &[asset("weth")]) });
    assert_eq!((says(&unlisted), unlisted.unread), (UNSURE, vec![("assets".into(), "list_not_read".into())]));
    let useless = CometAsset { liquidate_factor: n(0), ..second };
    assert_eq!(says(&c(&comp(950 * USDC, &[asset("weth"), useless]))), BREACH, "it could not back the debt anyway");
    let empty = CometAsset { balance: ok(n(0)), price: failed(), ..asset("none") };
    assert_eq!(says(&c(&comp(950 * USDC, &[asset("weth"), empty]))), BREACH, "an asset that is not held needs no price");
}
#[test]
fn an_unread_comet_debt_index_or_base_price() {
    assert_eq!(says(&c(&CometReadings { principal: failed(), ..comp(1, &[asset("weth")]) })), UNSURE);
    let none = CometReadings { borrow_index: failed(), base_price: failed(), ..comp(0, &[CometAsset { balance: failed(), ..asset("weth") }]) };
    assert_eq!(says(&c(&none)), SAFE, "no debt, whatever else failed");
    let no_index = |debt| says(&c(&CometReadings { borrow_index: failed(), ..comp(debt, &[asset("weth")]) }));
    assert_eq!(no_index(901 * USDC), BREACH, "an index is at least one");
    assert_eq!(no_index(899 * USDC), UNSURE);
    assert_eq!(no_index(1), SAFE, "even the largest index keeps this debt small");
    assert_eq!(says(&c(&CometReadings { base_price: failed(), ..comp(1, &[asset("weth")]) })), UNSURE);
    assert_eq!(c(&CometReadings { base_price: px(n(0)), ..comp(1, &[asset("weth")]) }).unread, [("base.price".into(), "not_positive".into())]);
}
#[test]
fn an_unread_morpho_rate_leaves_the_debt_without_an_upper_end() {
    let old = |debt, rate| says(&m(&MorphoReadings { last_update: ok(n(9_000)), rate, ..blue(debt) }));
    assert_eq!(old(400, failed()), UNSURE);
    assert_eq!(old(801, failed()), BREACH, "too much debt before any interest");
    assert_eq!(says(&m(&MorphoReadings { rate: failed(), ..blue(400) })), SAFE, "no time has passed");
    assert_eq!(says(&m(&MorphoReadings { last_update: failed(), rate: ok(n(1)), ..blue(400) })), UNSURE);
    assert_eq!(says(&m(&MorphoReadings { last_update: failed(), ..blue(400) })), SAFE, "a rate of zero needs no time");
    assert_eq!([old(799, ok(ten(12))), old(800, ok(ten(12))), says(&m(&blue(800)))], [SAFE, BREACH, SAFE], "0.1% of interest");
}
#[test]
fn a_morpho_price_of_zero_is_a_reading_and_an_unread_price_can_be_zero() {
    let rich = MorphoReadings { shares: ok(n(1)), collateral: ok(ten(37)), lltv: pct(50), ..blue(1) };
    let at = |price| says(&m(&MorphoReadings { price, ..rich.clone() }));
    assert_eq!(at(px(n(1))), SAFE, "the smallest price above zero is enough for this much collateral");
    assert_eq!(at(failed()), UNSURE, "so an unread price decides, because it can be zero");
    assert_eq!(at(px(n(0))), BREACH);
    assert_eq!(at(ok(n(0))), UNSURE, "without its time it is not a usable reading");
    assert_eq!(says(&m(&MorphoReadings { price: px(n(0)), collateral: failed(), ..rich })), BREACH, "no amount of worthless collateral covers a debt");
    assert_eq!(
        says(&c(&comp(1, &[CometAsset { price: px(n(0)), ..asset("weth") }]))),
        UNSURE,
        "the feed of Compound never gives zero, so there it counts as unread"
    );
}
#[test]
fn unread_morpho_collateral_shares_and_totals() {
    assert_eq!(says(&m(&MorphoReadings { collateral: failed(), ..blue(1) })), UNSURE);
    assert_eq!(says(&m(&MorphoReadings { collateral: ok(n(0)), price: failed(), borrow_assets: failed(), ..blue(1) })), BREACH, "a debt with no collateral");
    assert_eq!(says(&m(&MorphoReadings { shares: failed(), ..blue(1) })), UNSURE);
    assert_eq!(says(&m(&MorphoReadings { shares: failed(), collateral: ok(n(0)), ..blue(1) })), UNSURE, "perhaps there is no debt");
    assert_eq!(says(&m(&MorphoReadings { collateral: failed(), price: failed(), ..blue(0) })), SAFE);
    assert_eq!(says(&m(&MorphoReadings { borrow_shares: failed(), ..blue(801) })), UNSURE);
}
#[test]
fn the_contract_uses_an_old_price_and_the_current_verdict_does_not() {
    let at = |t| c(&comp(950 * USDC, &[CometAsset { price: timed(n(1000 * E8), t), ..asset("weth") }]));
    assert_eq!((says(&at(6_399)), at(6_399).unread), ([Some(true), None], vec![("weth.price".into(), "stale".into())]));
    assert_eq!(says(&at(6_400)), BREACH, "exactly at the limit is in time");
    assert_eq!(says(&m(&MorphoReadings { price: timed(ten(27), 0), ..blue(400) })), [Some(false), None]);
}
#[test]
fn a_reading_says_why_it_cannot_be_used() {
    let other = Reading::Observed { value: n(1), block: 99, updated_at: Some(9_000) };
    let cases = [
        (Reading::Failed(String::new()), Use::Amount, Some("missing")),
        (failed(), Use::Amount, Some("timeout")),
        (other, Use::Amount, Some("other_block")),
        (ok(n(0)), Use::Amount, None),
        (px(n(0)), Use::Price, Some("not_positive")),
        (px(n(0)), Use::PriceOrZero, None),
        (ok(n(1)), Use::Price, Some("malformed")),
        (timed(n(1), 10_001), Use::Price, Some("future")),
        (timed(n(1), 10_000), Use::Price, None),
        (timed(n(1), 1), Use::Amount, None),
    ];
    for (r, used, want) in cases {
        assert_eq!(reading_problem(&r, &CTX, used), want, "{r:?}");
    }
    let mixed = CometAsset { balance: Reading::Observed { value: WAD, block: 101, updated_at: None }, ..asset("weth") };
    assert_eq!(says(&c(&comp(950 * USDC, &[mixed]))), UNSURE, "a balance of another block belongs to another state");
}
#[test]
fn ambiguous_input_is_refused() {
    let c = |p: CometReadings| code(comet_position(&p, &CTX));
    let m = |p: MorphoReadings| code(morpho_position(&p, &CTX));
    let above = |x: U256| x.plus(n(1)).unwrap();
    assert_eq!(c(comp(1, &[asset("a"), asset("a")])), "asset_listed_twice");
    assert_eq!(c(comp(1, &[CometAsset { scale: n(0), ..asset("a") }])), "bad_scale");
    assert_eq!(c(CometReadings { base_scale: n(0), ..comp(1, &[]) }), "bad_scale");
    assert_eq!(c(comp(1, &[CometAsset { liquidate_factor: above(WAD), ..asset("a") }])), "bad_factor");
    for i in [n(1), INDEX_SCALE.minus(n(1)).unwrap(), above(U64_MAX)] {
        assert_eq!(c(CometReadings { borrow_index: ok(i), ..comp(1, &[]) }), "bad_index");
    }
    assert!(comet_position(&CometReadings { borrow_index: ok(U64_MAX), ..comp(1, &[]) }, &CTX).is_ok());
    for lltv in [n(0), WAD] {
        assert_eq!(m(MorphoReadings { lltv, ..blue(1) }), "bad_factor");
    }
    assert_eq!(m(MorphoReadings { last_update: ok(n(10_001)), ..blue(1) }), "time_reversed");
    let full = CometAsset { liquidate_factor: WAD, ..asset("a") };
    assert_eq!(health(&comet_position(&comp(1000 * USDC, &[full]), &CTX).unwrap().current), [some("1"), some("1")]);
    let zero = Context { block: 0, as_of: 0, max_price_age: 0 };
    let at = |value, updated_at| Reading::Observed { value, block: 0, updated_at };
    let first = CometReadings { principal: at(n(1), None), borrow_index: at(INDEX_SCALE, None), base_price: at(n(E8), Some(0)), ..comp(1, &[]) };
    assert_eq!(comet_position(&first, &zero).unwrap().unread, [], "block, time and age zero are numbers like others");
}

fn verdict(liquidatable: Option<bool>, lower: Option<&str>, upper: Option<&str>) -> Verdict {
    let r = |x: Option<&str>| x.map(|x| Rat::parse(x).unwrap());
    Verdict { liquidatable, lower: r(lower), upper: r(upper) }
}
fn good(h: &str) -> Verdict {
    verdict(Some(false), Some(h), Some(h))
}
const ALL: [(&str, bool); 2] = [("comp", true), ("morpho", true)];
fn lowest(l: &Lowest) -> [Option<String>; 2] {
    [&l.exact, &l.at_most].map(|x| x.as_ref().map(ToString::to_string))
}
#[test]
fn positions_are_never_pooled_and_a_silent_market_is_not_an_empty_one() {
    let (three, low) = (good("3"), good("3/2"));
    let open = verdict(None, Some("1/2"), None);
    let safe = positions(&[("a", &three), ("b", &low)], &ALL).unwrap();
    assert_eq!((safe.state, lowest(&safe.lowest_health)), ("no_breach", [some("3/2"), some("3/2")]));
    let half = positions(&[("a", &three)], &[("comp", true), ("morpho", false)]).unwrap();
    assert_eq!(
        (half.state, half.unanswered, lowest(&half.lowest_health)),
        ("undetermined", vec!["morpho".to_string()], [None, some("3")]),
        "3 is the lowest that was seen, not the lowest"
    );
    let p = positions(&[("a", &three), ("b", &open)], &ALL).unwrap();
    assert_eq!((p.undetermined, p.lowest_health.exact), (vec!["b".to_string()], None));
    let bad = positions(&[("a", &three), ("b", &open), ("c", &verdict(Some(true), Some("1/2"), Some("1/2")))], &[("comp", false)]).unwrap();
    assert_eq!((bad.state, bad.breached), ("breach", vec!["c".to_string()]), "a certain breach stays one");
    let none = positions(&[("d", &verdict(Some(false), None, None))], &ALL).unwrap();
    assert_eq!((none.state, lowest(&none.lowest_health)), ("no_breach", [None, None]), "no debt has no health factor");
    assert_eq!(code(positions(&[("a", &three), ("a", &three)], &ALL)), "position_listed_twice");
    assert_eq!(code(positions(&[], &[])), "search_result_required");
}
#[test]
fn the_lowest_health_when_one_position_has_no_number() {
    let three = good("3");
    let with = |v: &Verdict| {
        let p = positions(&[("a", &three), ("x", v)], &ALL).unwrap();
        (p.state, lowest(&p.lowest_health))
    };
    // A certain breach whose debt has no upper end: below 1/2, and nobody knows how far.
    assert_eq!(with(&verdict(Some(true), None, Some("1/2"))), ("breach", [None, some("1/2")]));
    assert_eq!(with(&verdict(Some(true), None, None)), ("breach", [None, some("3")]));
    assert_eq!(with(&verdict(None, None, None)), ("undetermined", [None, some("3")]));
    assert_eq!(with(&verdict(Some(false), Some("2"), None)), ("no_breach", [None, some("3")]), "2 is possible for this one");
}

#[test]
fn only_named_and_unique_searches_can_attest_portfolio_completeness() {
    assert_eq!(code(positions(&[], &[("", true)])), "search_place_required");
    assert_eq!(code(positions(&[], &[("morpho", true), ("morpho", false)])), "search_place_listed_twice");
    assert_eq!(code(positions(&[], &[("morpho", true), ("morpho", true)])), "search_place_listed_twice");
}
#[test]
fn a_failed_read_never_looks_like_a_fall_of_the_health_factor() {
    let both = |second| {
        let p = c(&comp(1_000 * USDC, &[asset("weth"), CometAsset { balance: second, ..asset("wbtc") }]));
        positions(&[("comp", &p.current)], &ALL).unwrap()
    };
    let (first, second) = (both(ok(WAD)), both(failed()));
    assert_eq!(lowest(&first.lowest_health)[0], some("9/5"));
    assert_eq!((change(&first, &second), change(&second, &first)), (Err("later_not_exact"), Err("earlier_not_exact")));
    assert_eq!(change(&first, &both(ok(n(W / 2)))).unwrap().to_string(), "-9/20");
}

/// Every combination: a value that was read has itself only, an unread one all of its extremes.
fn each(fields: &[(&Reading, Vec<U256>)], mut f: impl FnMut(&[U256])) {
    let choices: Vec<Vec<U256>> = fields
        .iter()
        .map(|(r, xs)| match r {
            Reading::Observed { value, .. } => vec![*value],
            Reading::Failed(_) => xs.clone(),
        })
        .collect();
    let mut at = vec![0; choices.len()];
    loop {
        f(&at.iter().zip(&choices).map(|(i, xs)| xs[*i]).collect::<Vec<_>>());
        let Some(k) = (0..at.len()).find(|k| at[*k] + 1 < choices[*k].len()) else { return };
        at[k] += 1;
        at[..k].fill(0);
    }
}
fn hide(g: &mut Gen, r: Reading) -> Reading {
    if g.one_in(4) { failed() } else { r }
}
#[test]
fn a_comet_verdict_holds_for_every_value_of_the_unread_fields_and_none_is_withheld_without_need() {
    let (mut sure, mut open) = (0, 0);
    for i in 0..1500 {
        let mut g = Gen::new(71_000 + i);
        let mut assets = vec![];
        for id in ["x", "y"] {
            let (balance, price) = (ok(n(W / 2).times(g.num(0, 2)).unwrap()), px(n(E8).times(g.num(1, 1000)).unwrap()));
            assets.push(CometAsset {
                balance: hide(&mut g, balance),
                price: hide(&mut g, price),
                liquidate_factor: g.pick(&[n(0), pct(50), pct(90)]),
                ..asset(id)
            });
        }
        let debt = g.num(0, 3).times(g.num(1, 900)).unwrap().times(n(USDC)).unwrap();
        let index = INDEX_SCALE.plus(g.num(0, 1_000_000_000)).unwrap();
        let p =
            CometReadings { principal: hide(&mut g, ok(debt)), borrow_index: hide(&mut g, ok(index)), base_price: hide(&mut g, px(n(E8))), ..comp(0, &assets) };
        let balances = || vec![n(0), WAD, ten(43)];
        let prices = || vec![n(1), n(E8), ten(30)];
        let fields = [
            (&p.principal, vec![n(0), n(1), ten(9), ten(25)]),
            (&p.borrow_index, vec![INDEX_SCALE, INDEX_SCALE.times(n(2)).unwrap(), U64_MAX]),
            (&p.base_price, vec![n(1), n(E8), ten(20)]),
            (&p.assets[0].balance, balances()),
            (&p.assets[0].price, prices()),
            (&p.assets[1].balance, balances()),
            (&p.assets[1].price, prices()),
        ];
        let mut found = BTreeSet::new();
        each(&fields, |x| {
            let leg = |k: usize, balance, price| Asset {
                balance,
                price: Some(price),
                scale: WAD,
                borrow_factor: n(0),
                liquidate_factor: p.assets[k].liquidate_factor,
                liquidation_factor: WAD,
            };
            let b = Borrower {
                principal: x[0],
                borrow_index: x[1],
                base: Base { price: x[2], scale: n(USDC) },
                assets: vec![leg(0, x[3], x[4]), leg(1, x[5], x[6])],
            };
            found.insert(comet::account(&b).unwrap().liquidatable);
        });
        match c(&p).current.liquidatable {
            None => {
                open += 1;
                assert_eq!(found.len(), 2, "case {i}: withheld, but only one verdict is possible");
            }
            Some(v) => {
                sure += 1;
                assert_eq!(found, BTreeSet::from([v]), "case {i}");
            }
        }
    }
    assert!(sure > 300 && open > 300, "{sure} {open}");
}
#[test]
fn the_same_for_morpho() {
    const NOW: u64 = 1_700_000_000;
    let late = Context { block: 100, as_of: NOW, max_price_age: NOW };
    let (mut sure, mut open) = (0, 0);
    for i in 0..1500 {
        let mut g = Gen::new(81_000 + i);
        let shares = g.num(0, 2).times(g.num(1, 900)).unwrap().times(ten(12)).unwrap();
        let price = if g.one_in(10) { n(0) } else { g.num(1, 1500).times(ten(24)).unwrap() };
        let last = U256::from(NOW - 5_000 * u64::try_from(g.int(0, 1)).unwrap());
        let collateral = n(W / 2).times(g.num(0, 2)).unwrap();
        let rate = g.num(0, 1_000_000_000_000);
        let t = blue(1);
        let p = MorphoReadings {
            shares: hide(&mut g, ok(shares)),
            collateral: hide(&mut g, ok(collateral)),
            price: hide(&mut g, px(price)),
            borrow_assets: hide(&mut g, t.borrow_assets.clone()),
            borrow_shares: hide(&mut g, t.borrow_shares.clone()),
            last_update: hide(&mut g, ok(last)),
            rate: hide(&mut g, ok(rate)),
            ..t
        };
        let fields = [
            (&p.borrow_assets, vec![n(0), ten(9), ten(25)]),
            (&p.borrow_shares, vec![n(0), ten(15), ten(32)]),
            (&p.rate, vec![n(0), ten(11), WAD]),
            (&p.last_update, vec![NOW.into(), (NOW - 1).into(), n(0)]),
            (&p.shares, vec![n(0), n(1), ten(22)]),
            (&p.collateral, vec![n(0), WAD, ten(35)]),
            (&p.price, vec![n(0), n(1), ten(27), ten(40)]),
        ];
        let mut found = BTreeSet::new();
        each(&fields, |x| {
            let seconds = NOW - u64::try_from(x[3].small().unwrap()).unwrap();
            let market = Market { borrow_assets: x[0], borrow_shares: x[1], lltv: p.lltv }.accrue(x[2], seconds).unwrap();
            found.insert(morpho::position(Holding { shares: x[4], collateral: x[5] }, &market, x[6]).unwrap().liquidatable);
        });
        match morpho_position(&p, &late).unwrap().current.liquidatable {
            None => {
                open += 1;
                assert_eq!(found.len(), 2, "case {i}: withheld, but only one verdict is possible");
            }
            Some(v) => {
                sure += 1;
                assert_eq!(found, BTreeSet::from([v]), "case {i}");
            }
        }
    }
    assert!(sure > 300 && open > 300, "{sure} {open}");
}
#[test]
fn amounts_of_a_few_units_give_the_exact_health_of_the_full_calculation() {
    // Here every rounding step shows.
    let (factor, mut near) = (n(5 * W / 7), 0);
    let ratio = |a: U256, b: U256| Rat::new(a.big(), b.big()).ok().map(|r| r.to_string());
    for i in 0..6000 {
        let mut g = Gen::new(91_000 + i);
        let legs: Vec<CometAsset> =
            ["x", "y"].map(|id| CometAsset { balance: ok(g.num(1, 97)), price: px(g.num(1, 97)), scale: n(7), liquidate_factor: factor, ..asset(id) }).into();
        let (principal, index, base) =
            (g.num(1, 97).times(n(9)).unwrap(), INDEX_SCALE.plus(g.num(0, 1_000_000_000).times(n(USDC)).unwrap()).unwrap(), g.num(1, 97));
        let p = CometReadings { principal: ok(principal), borrow_index: ok(index), base_price: px(base), base_scale: n(13), ..comp(0, &legs) };
        let value = |r: &Reading| match r {
            Reading::Observed { value, .. } => *value,
            Reading::Failed(_) => panic!("read"),
        };
        let assets = legs
            .iter()
            .map(|a| Asset {
                balance: value(&a.balance),
                price: Some(value(&a.price)),
                scale: n(7),
                borrow_factor: n(0),
                liquidate_factor: factor,
                liquidation_factor: WAD,
            })
            .collect();
        let want = comet::account(&Borrower { principal, borrow_index: index, base: Base { price: base, scale: n(13) }, assets }).unwrap();
        let (h, v) = (ratio(want.liquidation, want.debt_value), c(&p).current);
        assert_eq!((v.liquidatable, health(&v)), (Some(want.liquidatable), [h.clone(), h]), "comet {i}");
        near += usize::from(want.liquidation.max(want.debt_value).minus(want.liquidation.min(want.debt_value)).unwrap() < n(5));

        let thousand = |g: &mut Gen, k: u128| g.num(1, 97).times(n(k)).unwrap();
        let (held, market) = (
            Holding { shares: thousand(&mut g, 1_000_000), collateral: thousand(&mut g, 1000) },
            Market { borrow_assets: thousand(&mut g, 1000), borrow_shares: thousand(&mut g, 1_000_000), lltv: factor },
        );
        let price = PRICE_SCALE.times(g.num(1, 97)).unwrap().over(n(7)).unwrap();
        let q = MorphoReadings {
            shares: ok(held.shares),
            collateral: ok(held.collateral),
            price: px(price),
            lltv: factor,
            borrow_assets: ok(market.borrow_assets),
            borrow_shares: ok(market.borrow_shares),
            ..blue(1)
        };
        let want = morpho::position(held, &market, price).unwrap();
        let (h, v) = (ratio(want.limit, want.debt), m(&q).current);
        assert_eq!((v.liquidatable, health(&v)), (Some(want.liquidatable), [h.clone(), h]), "morpho {i}");
    }
    assert!(near > 10, "{near} close to the limit");
}
