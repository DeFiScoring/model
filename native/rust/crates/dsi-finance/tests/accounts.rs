//! Translated from `test/domain/lending/properties.test.mjs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::{Gen, n};
use dsi_finance::events::{Balances, Event, Kind, scaled_balances};
use dsi_finance::interest::Compounding;
use dsi_finance::position::{Account, Leg, Side, fixed_account, price_problem, reconstruct};
use dsi_finance::release::{AAVE, aave, method_for};
use dsi_finance::u256::{Direction, RAY, WAD, down, mul_div, up};
use dsi_finance::{Result, U256};
use dsi_replay::rational::Rat;
use num_bigint::BigInt;
use serde_json::{Value, json};

const AS_OF: &str = "2026-01-01T00:00:00Z";
const SEEN: &str = "2025-12-31T23:59:00Z";
fn price(value: impl ToString) -> Value {
    json!({"status": "observed", "value": value.to_string(), "observed_at": SEEN, "known_at": SEEN, "source_id": "synthetic:oracle"})
}
fn dark() -> Value {
    json!({"status": "unavailable", "reason": "provider_timeout"})
}
fn set(v: &mut Value, key: &str, to: impl Into<Value>) {
    v[key] = to.into();
}
fn leg_of(g: &mut Gen, i: i64, side: &str) -> Value {
    let decimals = g.pick(&[0_u32, 2, 6, 8, 18]);
    let most = U256::ten_to(decimals + u32::try_from(g.int(0, 7)).unwrap()).unwrap();
    let any = g.big(RAY, RAY.times(n(4)).unwrap());
    let index = g.pick(&[RAY, any, RAY.plus(RAY.over(n(2)).unwrap()).unwrap(), RAY.plus(n(1)).unwrap()]);
    let top = U256::ten_to(u32::try_from(g.int(1, 13)).unwrap()).unwrap();
    let mut l = json!({"leg_id": format!("{side}-{i}"), "asset": format!("synthetic:{i}"), "side": side, "decimals": decimals,
        "scaled_balance": g.big(U256::ZERO, most).to_string(), "index_ray": index.to_string(), "price": price(g.big(n(1), top))});
    if side == "collateral" {
        let any = g.int(1, 9999);
        let threshold = g.pick(&[0, 8000, 8001, any]);
        set(&mut l, "liquidation_threshold_bps", threshold);
        set(&mut l, "ltv_bps", g.int(0, threshold));
        set(&mut l, "enabled_as_collateral", !g.one_in(10));
    }
    l
}
fn snapshot(legs: Vec<Vec<Value>>) -> Value {
    let accounts: Vec<_> = legs.into_iter().enumerate().map(|(i, legs)| json!({"account_id": format!("acct-{i}"), "legs": legs})).collect();
    json!({"schema": "dsi-lending-snapshot/1", "as_of": AS_OF, "base_currency": {"symbol": "SYNTH", "decimals": 8}, "max_price_age_seconds": 3600, "accounts": accounts})
}
fn legs(g: &mut Gen) -> Vec<Value> {
    let (c, d) = (g.int(0, 4), g.int(0, 3));
    let mut out: Vec<Value> = (0..c).map(|i| leg_of(g, i, "collateral")).collect();
    out.extend((0..d).map(|i| leg_of(g, i, "debt")));
    out
}
fn account(legs: Vec<Value>, release: &str) -> Account {
    reconstruct(&snapshot(vec![legs]), release).unwrap().accounts.remove(0)
}
fn exact(a: &Account, k: &str) -> Rat {
    Rat::parse(a.to_value()["exact"][k].as_str().unwrap()).unwrap()
}
fn plain(side: &str, units: u64) -> Value {
    let mut l = json!({"leg_id": side, "asset": format!("synthetic:{side}"), "side": side, "decimals": 0, "scaled_balance": units.to_string(), "index_ray": RAY.to_string(), "price": price(1)});
    if side == "collateral" {
        for (k, v) in [("liquidation_threshold_bps", json!(8000)), ("ltv_bps", json!(5000)), ("enabled_as_collateral", json!(true))] {
            set(&mut l, k, v);
        }
    }
    l
}
fn with(mut l: Value, k: &str, v: impl Into<Value>) -> Value {
    set(&mut l, k, v);
    l
}
fn code<T: std::fmt::Debug>(r: Result<T>) -> &'static str {
    r.unwrap_err().code
}

#[test]
fn the_order_of_accounts_and_legs_does_not_matter() {
    for i in 0..300 {
        let mut g = Gen::new(11_000 + i);
        let s = snapshot(vec![legs(&mut g), legs(&mut g)]);
        let mut other = s.clone();
        let accounts = other["accounts"].as_array_mut().unwrap();
        g.shuffle(accounts);
        accounts.iter_mut().for_each(|a| g.shuffle(a["legs"].as_array_mut().unwrap()));
        for p in &AAVE {
            assert_eq!(reconstruct(&s, p.id).unwrap().accounts, reconstruct(&other, p.id).unwrap().accounts);
        }
    }
}
#[test]
fn more_token_decimals_leave_the_exact_values_unchanged() {
    for i in 0..300 {
        let mut g = Gen::new(12_000 + i);
        let (s, more) = (legs(&mut g), g.int(1, 12));
        let mut scaled = s.clone();
        for l in &mut scaled {
            let decimals = l["decimals"].as_i64().unwrap() + more;
            let balance = format!("{}{}", l["scaled_balance"].as_str().unwrap(), "0".repeat(usize::try_from(more).unwrap()));
            set(l, "decimals", decimals);
            set(l, "scaled_balance", if l["scaled_balance"] == "0" { "0".into() } else { balance });
        }
        assert_eq!(account(s, "aave-v3.5").to_value()["exact"], account(scaled, "aave-v3.5").to_value()["exact"]);
    }
}
#[test]
fn a_higher_collateral_price_never_hurts_and_a_higher_debt_price_never_helps() {
    let mut moved = [0; 2];
    for i in 0..600 {
        let mut g = Gen::new(13_000 + i);
        let (s, side) = (legs(&mut g), g.pick(&["collateral", "debt"]));
        let mut other = s.clone();
        for l in other.iter_mut().filter(|l| l["side"] == side) {
            let twice = common::u(&l["price"]["value"]).times(n(2)).unwrap();
            l["price"]["value"] = twice.to_string().into();
        }
        if let (Some(a), Some(b)) = (account(s, "aave-v3.5").health, account(other, "aave-v3.5").health) {
            assert!(if side == "debt" { b <= a } else { b >= a }, "{side} {a} {b}");
            moved[usize::from(side == "debt")] += usize::from(a != b);
        }
    }
    assert!(moved.iter().all(|m| *m > 100), "{moved:?}");
}
#[test]
fn the_directed_releases_never_state_a_better_position_than_the_exact_one() {
    for i in 0..400 {
        let s = legs(&mut Gen::new(14_000 + i));
        for release in ["aave-v3.5", "aave-v3.7"] {
            let a = account(s.clone(), release);
            let f = a.fixed.unwrap();
            let value = |x: U256| Rat::new(x.big(), 100_000_000).unwrap();
            assert!(value(f.debt) >= exact(&a, "debt_value"), "debt understated");
            assert!(value(f.collateral) <= exact(&a, "collateral_value"), "collateral overstated");
            if let Some(h) = &a.health {
                assert!(!f.debt.is_zero(), "the debt vanished");
                assert!(Rat::new(f.health.unwrap().big(), WAD.big()).unwrap() <= h + &Rat::new(1, WAD.big()).unwrap(), "health overstated");
            }
        }
    }
}
#[test]
fn bounds_from_a_missing_price_hold_when_the_price_arrives() {
    let mut tested = 0;
    for i in 0..800 {
        let mut g = Gen::new(15_000 + i);
        let mut s = legs(&mut g);
        let Some(h) = account(s.clone(), "aave-v3.5").health else { continue };
        let k = usize::try_from(g.int(0, 20)).unwrap() % s.len();
        set(&mut s[k], "price", dark());
        let a = account(s, "aave-v3.5");
        if a.determined {
            continue; // the leg was empty or not enabled
        }
        tested += 1;
        assert_eq!((&a.health, a.fixed), (&None, None));
        let bound = |k: &str| a.to_value()["bounds"][k].as_str().map(|s| Rat::parse(s).unwrap());
        assert!(bound("lower").is_none_or(|b| b <= h) && bound("upper").is_none_or(|b| b >= h));
        assert!(a.liquidation_eligible.is_none_or(|e| e == (h < Rat::one())));
    }
    assert!(tested > 200, "{tested} informative cases");
}
#[test]
fn a_verdict_from_bounds_never_contradicts_the_integers_of_the_release() {
    let mut settled = [0; 2];
    for i in 0..12_000 {
        // Accounts within a few units of the line, where rounding decides.
        let mut g = Gen::new(16_000_000 + i);
        let decimals = g.pick(&[0_u32, 2, 6]);
        let one = U256::ten_to(decimals).unwrap();
        let quarter = RAY.plus(RAY.over(n(4)).unwrap()).unwrap();
        let leg = |g: &mut Gen, id: &str, side: &str, units: U256, threshold: i64| {
            let mut l = json!({"leg_id": id, "asset": id, "side": side, "decimals": decimals, "scaled_balance": units.to_string(),
                "index_ray": g.pick(&[RAY, quarter, RAY.plus(n(1)).unwrap()]).to_string(), "price": price(g.pick(&[1_u32, 7, 100_000_000]))});
            if side == "collateral" {
                set(&mut l, "liquidation_threshold_bps", threshold);
                set(&mut l, "ltv_bps", 0);
                set(&mut l, "enabled_as_collateral", true);
            }
            l
        };
        let units = g.num(1, 5000).times(one).unwrap();
        let c = leg(&mut g, "c", "collateral", units, 8000);
        let mut d = leg(&mut g, "d", "debt", n(1), 0);
        let value = |l: &Value| common::u(&l["scaled_balance"]).big() * common::u(&l["index_ray"]).big() * common::u(&l["price"]["value"]).big();
        let owed: BigInt = value(&c) * 8 / 10 / value(&d) + g.int(-3, 3);
        set(&mut d, "scaled_balance", owed.max(1.into()).to_string());
        let (few, threshold) = (g.num(1, 20), g.pick(&[1, 7999, 8000]));
        let side = g.pick(&["collateral", "debt"]);
        let hidden = leg(&mut g, "x", side, few, threshold);
        let release = g.pick(&AAVE.map(|p| p.id));
        let sure = account(vec![c.clone(), d.clone(), hidden.clone()], release).liquidation_eligible.unwrap();
        if let Some(v) = account(vec![c, with(hidden, "price", dark()), d], release).liquidation_eligible {
            assert_eq!(v, sure, "case {i} {release}");
            settled[usize::from(v)] += 1;
        }
    }
    assert!(settled.iter().all(|s| *s > 200), "{settled:?}");
}
#[test]
fn directed_changes_never_leave_a_balance_below_zero_or_a_rest_of_debt() {
    for i in 0..2000 {
        let mut g = Gen::new(17_000 + i);
        let (s, index) = (g.big(n(1), U256::ten_to(24).unwrap()), g.big(RAY, RAY.times(n(9)).unwrap()));
        assert!(up(down(s, index, RAY).unwrap(), RAY, index).unwrap() <= s, "withdrawing everything burns more than was held");
        assert!(down(up(s, index, RAY).unwrap(), RAY, index).unwrap() >= s, "repaying everything leaves a rest");
    }
}

fn ev(at: [i64; 3], kind: Kind, amount: u128) -> Event {
    Event { chain: "synthetic:1".into(), at, block_hash: format!("h{}", at[0]), kind, account: "a".into(), asset: "x".into(), amount: n(amount), index: RAY }
}
fn left(b: &Balances) -> Vec<(String, &'static str, String)> {
    b.balances.iter().map(|(account, side, _, x)| (account.clone(), *side, x.to_string())).collect()
}
#[test]
fn the_order_of_arrival_and_repeated_events_have_no_effect() {
    use Kind::{Borrow, Repay, Supply, Withdraw};
    let tape = [ev([1, 0, 0], Supply, 100), ev([1, 0, 1], Borrow, 40), ev([2, 3, 0], Repay, 10), ev([3, 0, 0], Withdraw, 25), ev([3, 0, 4], Supply, 5)];
    let want = scaled_balances(&tape, "aave-v3.5").unwrap();
    assert_eq!(left(&want), [("a".into(), "collateral", "80".into()), ("a".into(), "debt", "30".into())]);
    assert_eq!(want.to_value()["balances"][1], json!({"account_id": "a", "side": "debt", "asset": "x", "scaled_balance": "30"}));
    for i in 0..200 {
        let mut g = Gen::new(i);
        let mut other = tape.to_vec();
        other.extend([g.pick(&tape), g.pick(&tape)]);
        g.shuffle(&mut other);
        let got = scaled_balances(&other, "aave-v3.5").unwrap();
        assert_eq!((got.applied, got.duplicates, got.balances), (5, 2, want.balances.clone()));
    }
    assert_eq!(scaled_balances(&[], "aave-v3.5").unwrap().balances, []);
}
#[test]
fn events_that_contradict_each_other_are_refused() {
    use Kind::{Supply, Withdraw};
    let first = ev([1, 0, 0], Supply, 1);
    let refused = |second: Event| code(scaled_balances(&[first.clone(), second], "aave-v3.5"));
    assert_eq!(refused(Event { amount: n(2), ..first.clone() }), "conflicting_duplicate");
    assert_eq!(refused(Event { block_hash: "other".into(), ..ev([1, 0, 1], Supply, 1) }), "two_hashes_at_height");
    assert_eq!(refused(Event { chain: "synthetic:2".into(), ..ev([2, 0, 0], Supply, 1) }), "mixed_chains");
    assert_eq!(refused(ev([2, 0, 0], Withdraw, 2)), "negative_scaled_balance");
    assert!(scaled_balances(&[first.clone(), ev([1, 0, 1], Supply, 1)], "aave-v3.5").is_ok());
}
#[test]
fn an_event_has_every_field_in_its_only_form() {
    let good = json!({"chain": "c", "block": 1, "block_hash": "h", "tx_index": 0, "log_index": 2, "kind": "repay", "account_id": "a", "asset": "x", "amount": "7", "index_ray": RAY.to_string()});
    let e = Event::from_json(&good).unwrap();
    assert_eq!((e.at, e.kind, e.amount, e.index), ([1, 0, 2], Kind::Repay, n(7), RAY));
    let cases = [
        ("kind", json!("flashloan"), "unknown_event_kind"),
        ("kind", json!(null), "unknown_event_kind"),
        ("block", json!(-1), "bad_ordinal"),
        ("tx_index", json!(0.5), "bad_ordinal"),
        ("log_index", json!("0"), "bad_ordinal"),
        ("amount", json!(""), "expected_uint_string"),
        ("amount", json!("0x10"), "expected_uint_string"),
        ("amount", json!("-1"), "expected_uint_string"),
        ("amount", json!("01"), "expected_uint_string"),
        ("amount", json!(5), "expected_uint_string"),
        ("amount", json!(null), "expected_uint_string"),
        ("index_ray", json!("0"), "index_below_one"),
        ("index_ray", json!("999999999999999999999999999"), "index_below_one"),
        ("account_id", json!(""), "bad_name"),
        ("asset", json!(5), "bad_name"),
        ("chain", json!(null), "bad_name"),
        ("block_hash", json!(""), "bad_name"),
        ("note", json!("x"), "unknown_field"),
    ];
    for (k, v, want) in cases {
        assert_eq!(code(Event::from_json(&with(good.clone(), k, v))), want, "{k}");
    }
    assert_eq!(code(Event::from_json(&json!(null))), "unknown_event_kind");
}
#[test]
fn the_rounding_of_a_change_follows_the_release() {
    use Kind::{Borrow, Repay, Supply, Withdraw};
    let at = |k, kind, amount| Event { index: RAY.times(n(3)).unwrap(), ..ev([k, 0, 0], kind, amount) };
    let one = |tape: &[Event], p| left(&scaled_balances(tape, p).unwrap())[0].2.clone();
    // 5 / 3 is 1.67.
    for (p, supply, borrow, withdraw, repay) in [("aave-v3.5", "1", "2", "8", "9"), ("aave-v3.4", "2", "2", "8", "8")] {
        assert_eq!(one(&[at(1, Supply, 5)], p), supply);
        assert_eq!(one(&[at(1, Borrow, 5)], p), borrow);
        assert_eq!(one(&[at(1, Supply, 30), at(2, Withdraw, 5)], p), withdraw);
        assert_eq!(one(&[at(1, Borrow, 30), at(2, Repay, 5)], p), repay);
    }
}
#[test]
fn a_withdrawal_needs_an_earlier_supply_by_block_transaction_and_log() {
    use Kind::{Borrow, Supply, Withdraw};
    for (a, b) in [([1, 9, 9], [2, 0, 0]), ([1, 1, 9], [1, 2, 0]), ([1, 1, 1], [1, 1, 2])] {
        let run = |a, b| scaled_balances(&[ev(b, Withdraw, 5), ev(a, Supply, 5)], "aave-v3.7");
        assert_eq!(left(&run(a, b).unwrap())[0].2, "0");
        assert_eq!(code(run(b, a)), "negative_scaled_balance");
    }
    let of = |at, account: &str, kind| Event { account: account.into(), ..ev(at, kind, 1) };
    let two = scaled_balances(&[of([1, 0, 0], "b", Supply), of([1, 0, 1], "a", Supply), of([1, 0, 2], "a", Borrow)], "aave-v3.7").unwrap();
    assert_eq!(left(&two), [("a".into(), "collateral", "1".into()), ("a".into(), "debt", "1".into()), ("b".into(), "collateral", "1".into())]);
}

#[test]
fn a_price_is_judged_at_the_exact_limits() {
    let p = |seen: &str, known: &str, v: Value| json!({"status": "observed", "value": v, "observed_at": seen, "known_at": known});
    let why = |p: &Value| price_problem(p, AS_OF, 3600).unwrap();
    let one = || json!("1");
    assert_eq!(why(&p("2025-12-31T23:00:00Z", "2025-12-31T23:00:00Z", one())), None);
    assert_eq!(why(&p(AS_OF, AS_OF, one())), None);
    let cases = [
        (p("2025-12-31T22:59:59Z", "2025-12-31T22:59:59Z", one()), "stale"),
        (p("2025-12-31T23:59:59Z", "2026-01-01T00:00:01Z", one()), "not_yet_known"),
        (p(AS_OF, SEEN, one()), "observed_after_known"),
        (p(SEEN, SEEN, json!("0")), "non_positive"),
        (p(SEEN, SEEN, json!("-5")), "malformed"),
        (p(SEEN, SEEN, json!("05")), "malformed"),
        (p(SEEN, SEEN, json!("")), "malformed"),
        (p(SEEN, SEEN, json!(5)), "malformed"),
        (p("yesterday", SEEN, one()), "malformed"),
        (p(SEEN, "", one()), "malformed"),
        (json!({"status": "withheld", "reason": "licence"}), "withheld"),
        (json!({"status": "unavailable", "reason": "timeout"}), "timeout"),
        (json!({"status": "disputed"}), "disputed"),
        (json!({}), "missing"),
        (json!(null), "missing"),
        (json!(5), "missing"),
        (json!("5"), "missing"),
    ];
    for (price, want) in cases {
        assert_eq!(why(&price).as_deref(), Some(want), "{price}");
    }
    assert!(price_problem(&json!({}), "today", 1).is_err());
}
#[test]
fn ambiguous_snapshots_are_refused() {
    let run = |change: &dyn Fn(&mut Value)| {
        let mut s = snapshot(vec![vec![plain("collateral", 1), plain("debt", 1)]]);
        change(&mut s);
        reconstruct(&s, "aave-v3.7").map(|r| r.accounts.len())
    };
    let leg = |k: &'static str, v: Value| run(&move |s| s["accounts"][0]["legs"][0][k] = v.clone());
    for (k, v) in [("decimals", json!(36)), ("liquidation_threshold_bps", json!(10_000)), ("decimals", json!(6.0))] {
        assert_eq!(leg(k, v), Ok(1), "{k}");
    }
    let refused = [
        ("scaled_balance", json!(100), "expected_uint_string"),
        ("scaled_balance", json!("1e18"), "expected_uint_string"),
        ("index_ray", json!("1"), "index_below_one"),
        ("index_ray", json!(null), "expected_uint_string"),
        ("ltv_bps", json!(8001), "ltv_above_threshold"),
        ("ltv_bps", json!(0.5), "expected_bps"),
        ("ltv_bps", json!(-1), "expected_bps"),
        ("liquidation_threshold_bps", json!(10_001), "expected_bps"),
        ("side", json!("other"), "bad_side"),
        ("side", json!(null), "bad_side"),
        ("decimals", json!(-1), "bad_decimals"),
        ("decimals", json!(37), "bad_decimals"),
        ("decimals", json!(1.5), "bad_decimals"),
        ("enabled_as_collateral", json!(null), "bad_collateral_flag"),
        ("enabled_as_collateral", json!("yes"), "bad_collateral_flag"),
        ("leg_id", json!(""), "duplicate_or_missing_leg"),
        ("leg_id", json!(5), "duplicate_or_missing_leg"),
        ("leg_id", json!("debt"), "duplicate_or_missing_leg"),
    ];
    for (k, v, want) in refused {
        assert_eq!(code(leg(k, v.clone())), want, "{k} {v}");
    }
    let top = |k: &'static str, v: Value| run(&move |s| s[k] = v.clone());
    assert_eq!(top("max_price_age_seconds", json!(0)), Ok(1));
    for d in [0, 36] {
        assert_eq!(top("base_currency", json!({"decimals": d})), Ok(1));
    }
    let twice = json!([{"account_id": "a", "legs": []}, {"account_id": "a", "legs": []}]);
    let refused = [
        ("schema", json!("x"), "unsupported_schema"),
        ("as_of", json!("today"), "invalid_instant"),
        ("as_of", json!(5), "invalid_instant"),
        ("max_price_age_seconds", json!(-1), "bad_max_price_age"),
        ("max_price_age_seconds", json!(1.5), "bad_max_price_age"),
        ("base_currency", json!({}), "bad_base_currency"),
        ("base_currency", json!({"decimals": 37}), "bad_base_currency"),
        ("base_currency", json!({"decimals": -1}), "bad_base_currency"),
        ("accounts", json!({}), "bad_accounts"),
        ("accounts", twice, "duplicate_account"),
        ("accounts", json!([{"account_id": "", "legs": []}]), "bad_account_id"),
        ("accounts", json!([{"account_id": 5, "legs": []}]), "bad_account_id"),
        ("accounts", json!([{"account_id": "a"}]), "bad_legs"),
    ];
    for (k, v, want) in refused {
        assert_eq!(code(top(k, v.clone())), want, "{k} {v}");
    }
    let huge = |s: &mut Value| s["accounts"][0]["legs"][0]["scaled_balance"] = U256::MAX.to_string().into();
    assert_eq!(code(run(&huge)), "u256_overflow", "a contract would revert here");
}
#[test]
fn unknown_debt_without_collateral_is_a_breach_and_no_debt_is_safe() {
    let hide = |l| with(l, "price", dark());
    let (c, d) = (|| plain("collateral", 5), || plain("debt", 5));
    let eligible = |legs, p| account(legs, p).liquidation_eligible;
    assert_eq!(eligible(vec![hide(d())], "aave-v3.5"), Some(true));
    assert_eq!(eligible(vec![hide(d())], "aave-v3.4"), None, "there a debt can round down to nothing");
    assert_eq!(eligible(vec![hide(c())], "aave-v3.5"), Some(false));
    let both = reconstruct(&snapshot(vec![vec![hide(c()), hide(d())]]), "aave-v3.5").unwrap();
    assert_eq!((both.accounts[0].liquidation_eligible, both.state), (None, "undetermined"));
    let basis = |legs| account(legs, "aave-v3.7").to_value()["eligibility_basis"].clone();
    assert_eq!([basis(vec![c(), d()]), basis(vec![hide(d())]), basis(vec![hide(c()), d()])], ["fixed", "bound", "undetermined"]);
}
#[test]
fn collateral_without_a_threshold_counts_from_release_3_6() {
    let zero = with(with(with(plain("collateral", 100), "leg_id", "zero"), "liquidation_threshold_bps", 0), "ltv_bps", 0);
    let f = |p| account(vec![plain("collateral", 100), zero.clone(), plain("debt", 80)], p).fixed.unwrap();
    assert_eq!((f("aave-v3.5").collateral, f("aave-v3.6").collateral), (n(100), n(200)));
    assert_eq!(f("aave-v3.5").health, f("aave-v3.6").health);
}
#[test]
fn the_worst_health_is_unknown_while_one_account_is_undetermined() {
    let unread = with(with(plain("debt", 5), "leg_id", "dark"), "price", dark());
    let s = snapshot(vec![
        vec![plain("collateral", 1000), plain("debt", 1000), unread],
        vec![plain("collateral", 1000), plain("debt", 100)],
        vec![plain("collateral", 1000), plain("debt", 400)],
    ]);
    let r = reconstruct(&s, "aave-v3.7").unwrap().to_value();
    assert_eq!([&r["portfolio"]["worst_health_factor"], &r["portfolio"]["worst_known_health_factor"]], [&json!(null), &json!("2")]);
    assert_eq!(r["portfolio"]["state"], "breach", "more debt cannot repair a breach");
    let mut s = snapshot(vec![vec![plain("collateral", 1000), plain("debt", 400)], vec![plain("collateral", 1000), plain("debt", 100)]]);
    s["accounts"][0]["account_id"] = "z".into();
    let r = reconstruct(&s, "aave-v3.7").unwrap();
    assert_eq!(r.accounts.iter().map(|a| a.id.as_str()).collect::<Vec<_>>(), ["acct-1", "z"]);
    let v = r.to_value();
    assert_eq!([&v["portfolio"]["worst_health_factor"], &v["portfolio"]["state"]], ["2", "no_breach"]);
}
#[test]
fn the_uniform_price_drop_is_exact_and_absent_beyond_the_threshold() {
    let at = |debt| account(if debt == 0 { vec![plain("collateral", 1000)] } else { vec![plain("collateral", 1000), plain("debt", debt)] }, "aave-v3.7");
    let drop = |debt| at(debt).to_value()["exact"]["uniform_price_drop_to_threshold"].clone();
    assert_eq!([drop(600), drop(800), drop(801), drop(0)], [json!("1/4"), json!("0"), json!(null), json!(null)]);
    let free = |debt| at(debt).fixed.unwrap().available;
    assert_eq!([free(400), free(500), free(600)], [n(100), n(0), n(0)]);
}

#[test]
fn mixed_decimal_collateral_preserves_a_correlated_shock_and_the_borrow_limit() {
    let assess = |a_price: u64, b_price: u64, owed: u64| {
        let a = with(with(plain("collateral", 2_000_000), "decimals", 6), "price", price(a_price));
        let mut b = plain("collateral", 4_000_000_000_000_000_000);
        set(&mut b, "asset", "synthetic:b");
        set(&mut b, "leg_id", "collateral-b");
        set(&mut b, "decimals", 18);
        set(&mut b, "liquidation_threshold_bps", 6000);
        set(&mut b, "ltv_bps", 3000);
        set(&mut b, "price", price(b_price));
        let debt = with(plain("debt", owed * 1_000_000), "decimals", 6);
        account(vec![a, b, debt], "aave-v3.7")
    };
    // Weighted LTV is floor((250 * 5000 + 200 * 3000) / 450) = 4111 bps.
    assert_eq!(assess(125, 50, 180).fixed.unwrap().available, n(4));
    assert_eq!(assess(120, 50, 300).liquidation_eligible, Some(false));
    assert_eq!(assess(125, 44, 300).liquidation_eligible, Some(false));
    // At 120 and 45, 80% of 240 and 60% of 180 cover 300 exactly.
    assert_eq!(assess(120, 45, 300).fixed.unwrap().health, Some(WAD));
    // Both drops together leave an exact adjusted value of 297.6 against 300 debt.
    let breached = assess(120, 44, 300);
    assert_eq!(breached.health, Some(Rat::parse("124/125").unwrap()));
    assert_eq!(breached.liquidation_eligible, Some(true));
}
#[test]
fn half_up_at_the_finer_scale_can_carry_into_the_last_unit() {
    let leg = |side, v| Leg { side, scaled: n(v), index: RAY, unit: n(1), price: n(1) };
    let health = |debt| {
        let legs = [leg(Side::Collateral { enabled: true, threshold: n(1), ltv: n(0) }, 1), leg(Side::Debt, debt)];
        fixed_account(&legs, aave("aave-v3.7").unwrap()).unwrap().health
    };
    // 10^18 / 100003000090002 is 9999.7, which rounds up to 10000 before the division by 10000.
    assert_eq!(health(100_003_000_090_002), Some(n(1)));
    assert_eq!(health(100_006_000_360_021), Some(n(0)));
}
#[test]
fn disabled_collateral_never_repairs_the_fixed_health_boundary() {
    let active = Leg { side: Side::Collateral { enabled: true, threshold: n(8_000), ltv: n(5_000) }, scaled: n(100), index: RAY, unit: n(1), price: n(1) };
    let inactive = Leg { side: Side::Collateral { enabled: false, threshold: n(8_000), ltv: n(5_000) }, scaled: U256::MAX, ..active };
    let debt = Leg { side: Side::Debt, scaled: n(80), ..active };
    for profile in &AAVE {
        let boundary = fixed_account(&[active, debt, inactive], profile).unwrap();
        assert_eq!((boundary.collateral, boundary.debt, boundary.health), (n(100), n(80), Some(WAD)));
        let lower = fixed_account(&[Leg { scaled: n(99), ..active }, debt, inactive], profile).unwrap();
        assert!(lower.health.unwrap() < WAD);
        assert_eq!(fixed_account(&[active, inactive], profile).unwrap().health, None);
        assert_eq!(code(fixed_account(&[active, Leg { price: U256::ZERO, ..debt }], profile)), "missing_price");
    }
}

#[test]
fn fixed_calculations_refuse_unverified_scales_indices_and_borrow_limits() {
    let valid = Leg { side: Side::Collateral { enabled: true, threshold: n(8_000), ltv: n(5_000) }, scaled: n(100), index: RAY, unit: n(1), price: n(1) };
    for (leg, why) in [
        (Leg { unit: n(3), ..valid }, "bad_decimals"),
        (Leg { unit: U256::ten_to(37).unwrap(), ..valid }, "bad_decimals"),
        (Leg { index: RAY.minus(n(1)).unwrap(), ..valid }, "index_below_one"),
        (Leg { side: Side::Collateral { enabled: true, threshold: n(10_001), ltv: n(5_000) }, ..valid }, "expected_bps"),
        (Leg { side: Side::Collateral { enabled: true, threshold: n(5_000), ltv: n(5_001) }, ..valid }, "ltv_above_threshold"),
    ] {
        assert_eq!(code(fixed_account(&[leg], aave("aave-v3.7").unwrap())), why);
    }
}
#[test]
fn only_a_release_whose_source_was_read_has_a_method() {
    for (id, want) in [("aave-v3.7", "reconstruct"), ("morpho-blue@1.0.0", "morpho-market"), ("compound-v3@extended-asset-list", "comet-account")] {
        assert_eq!(method_for(id), Ok(want));
    }
    for id in ["aave-v2", "aave-v4", "compound-v2"] {
        assert_eq!(method_for(id), Err("source_not_read"));
    }
    assert_eq!(method_for("compound-v3@asset-list-of-15"), Err("not_compared_with_the_release_read"));
    for id in ["aave-v9", "constructor", ""] {
        assert_eq!((method_for(id), code(aave(id))), (Err("unknown_release"), "unsupported_rounding_profile"));
    }
    assert_eq!(
        AAVE.each_ref().map(|p| (p.compounding, p.collateral_index)),
        [
            (Compounding::Binomial3, Direction::HalfUp),
            (Compounding::Taylor3, Direction::HalfUp),
            (Compounding::Taylor3, Direction::Floor),
            (Compounding::Taylor3, Direction::Floor),
            (Compounding::Taylor3, Direction::Floor)
        ]
    );
    assert!(mul_div(n(1), n(1), n(2), Direction::HalfUp) == Ok(n(1)));
}
#[test]
fn a_refusal_names_its_reason_and_never_repeats_the_input() {
    const MARK: &str = "SYNTHETIC-SECRET-7f3a";
    let empty = |id: &str| json!({"account_id": id, "legs": []});
    let mut bad = snapshot(vec![vec![plain("debt", 1)]]);
    bad["accounts"][0]["account_id"] = MARK.into();
    bad["accounts"][0]["legs"][0]["side"] = MARK.into();
    let mut twice = snapshot(vec![]);
    twice["accounts"] = json!([empty(MARK), empty(MARK)]);
    let all = [
        U256::parse(MARK).err(),
        aave(MARK).err(),
        Event::from_json(&json!({MARK: 1})).err(),
        reconstruct(&bad, "aave-v3.7").err(),
        reconstruct(&twice, "aave-v3.7").err(),
        price_problem(&json!({}), MARK, 1).err(),
    ];
    for (i, e) in all.into_iter().enumerate() {
        let e = e.unwrap_or_else(|| panic!("case {i} was accepted"));
        assert!(!e.to_string().contains(MARK) && !dsi_contracts::DsiError::from(e.clone()).to_string().contains(MARK), "case {i}: {e}");
    }
}
/// The margin is 4, one unit of 10^-18 of the debt, and two for each priced leg of price and unit 1: nine here.
#[test]
fn a_bound_decides_only_beyond_the_exact_margin() {
    const DEBT: u64 = 1_000_000_000_000_000_000;
    let at = |side: &str, collateral: u64| {
        let held = with(with(plain("collateral", collateral), "liquidation_threshold_bps", 10_000), "ltv_bps", 0);
        let unknown = with(with(plain(side, 5), "price", dark()), "leg_id", "dark");
        account(vec![held, plain("debt", DEBT), unknown], "aave-v3.6").liquidation_eligible
    };
    assert_eq!([at("debt", DEBT - 9), at("debt", DEBT - 10)], [None, Some(true)]);
    assert_eq!([at("collateral", DEBT + 9), at("collateral", DEBT + 10)], [None, Some(false)]);
}
#[test]
fn a_leg_without_effect_needs_no_price_and_changes_no_bound() {
    let debt = with(plain("debt", 5), "price", dark());
    let off = with(with(plain("collateral", 100), "enabled_as_collateral", false), "price", dark());
    let empty = with(plain("collateral", 0), "price", Value::Null);
    let of = |more: Vec<Value>| account([vec![debt.clone()], more].concat(), "aave-v3.6");
    for a in [of(vec![]), of(vec![off]), of(vec![empty])] {
        assert_eq!(a.liquidation_eligible, Some(true), "unknown debt and no collateral that counts");
        assert_eq!((&a.to_value()["bounds"]["upper"], a.to_value()["unpriced"].as_array().unwrap().len()), (&json!("0"), 1));
    }
}
#[test]
fn a_bad_event_names_its_place() {
    let e = json!({"kind": "supply", "block": 7, "tx_index": 1, "log_index": 2, "amount": "x", "index_ray": RAY.to_string()});
    let detail = Event::from_json(&e).unwrap_err().detail.unwrap();
    assert_eq!(detail, "null|null|1|2");
}
#[test]
fn a_bad_number_in_a_leg_names_its_field() {
    for field in ["scaled_balance", "index_ray"] {
        let leg = with(plain("debt", 5), field, "x");
        let detail = reconstruct(&snapshot(vec![vec![leg]]), "aave-v3.6").unwrap_err().detail.unwrap();
        assert_eq!(detail, format!("acct-0/debt.{field}"));
    }
}
