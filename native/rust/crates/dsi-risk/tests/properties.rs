//! Laws that hold for every generated case, checked with the seeds of the replaced tests.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::{AFTER, h, out, rat, u};
use dsi_replay::prng::{Prng, for_all};
use dsi_replay::rational::Rat;
use dsi_risk::U256;
use dsi_risk::cascade::cascade;
use dsi_risk::contagion::{Limits, Network, Obligation};
use dsi_risk::estimators::{self as est, Estimate};
use dsi_risk::exposure::{Backing, Holding, Wraps, look_through};
use dsi_risk::hypotheses::{Outcome, Permutations, Test, anomalies, level_change};
use dsi_risk::liquidity::{Level, constant_product_out, executable};
use dsi_risk::mechanics::oracle::{Price, Quote, Reading, deviation};
use dsi_risk::mechanics::{amm, bridge, range, shares, stable_pool};
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

fn num(v: &Value) -> f64 {
    rat(v.as_str().unwrap()).to_f64()
}
fn int(r: &mut Prng, a: i64, b: i64) -> i64 {
    r.int(a, b).unwrap()
}
/// A whole number from `a` to `b`.
fn amount(r: &mut Prng, a: i64, b: i64) -> U256 {
    u(u128::try_from(int(r, a, b)).unwrap())
}
/// A number with up to `digits` digits.
fn size(r: &mut Prng, digits: u32) -> U256 {
    let top = 10u128.pow(u32::try_from(int(r, 1, i64::from(digits))).unwrap());
    U256::parse(&r.big(&BigInt::from(1), &BigInt::from(top)).unwrap().to_string()).unwrap()
}

#[test]
fn slippage_never_falls_with_size_and_a_split_sale_changes_nothing() {
    let book = |r: &mut Prng| {
        let n = int(r, 1, 6);
        (0..n).map(|_| Level { price: Rat::int(int(r, 1, 100)), size: Rat::int(int(r, 1, 20)) }).collect::<Vec<_>>()
    };
    for_all(
        51,
        300,
        |r| (book(r), int(r, 1, 30), int(r, 1, 30)),
        |(book, a, b)| {
            let run = |q: i64| executable(book, &Rat::int(q), &Rat::int(100), &Rat::zero()).unwrap();
            let (x, y) = (run(*a), run(a + b));
            assert!(y.slippage >= x.slippage && y.proceeds >= x.proceeds);
            assert_eq!(&y.filled + &y.unfilled, Rat::int(a + b));
            Ok(())
        },
    );
    for_all(
        52,
        200,
        |r| (int(r, 100, 9999), int(r, 100, 9999), int(r, 1, 5000), *r.pick(&["0", "0.003", "0.01"])),
        |(x, y, d, fee)| {
            let (got, _) = constant_product_out(&Rat::int(*x), &Rat::int(*y), &Rat::int(*d), &rat(fee)).unwrap();
            let (after, before) = (&Rat::int(x + d) * &(&Rat::int(*y) - &got), Rat::int(x * y));
            assert!(after >= before && (*fee != "0" || after == before));
            Ok(())
        },
    );
}

fn random_cascade(r: &mut Prng) -> Value {
    let ids = &["X", "Y"][..usize::try_from(int(r, 1, 2)).unwrap()];
    let (mut assets, mut prices, mut accounts) = (Map::new(), Map::new(), vec![]);
    for k in ids {
        let mut bids = vec![];
        for _ in 0..int(r, 0, 5) {
            let price = if r.chance(0.6) { int(r, 94, 100) } else { int(r, 40, 100) };
            bids.push(json!({"price": price.to_string(), "size": int(r, 1, 40).to_string()}));
        }
        assets.insert((*k).to_owned(), json!({"price": "100", "oracle": r.pick(&["o", "p"]), "bids": bids}));
        let fall = if r.chance(0.7) { int(r, 1, 4) * 10 } else { int(r, 0, 80) };
        prices.insert((*k).to_owned(), json!(format!("0.{fall:02}")));
    }
    for i in 0..int(r, 1, 5) {
        let held: Map<_, _> =
            ids.iter().map(|k| ((*k).to_owned(), json!({"quantity": int(r, 0, 20).to_string(), "threshold": format!("0.{}", int(r, 50, 95))}))).collect();
        accounts.push(json!({"id": format!("a{i}"), "collateral": held, "debt": int(r, 300, 2200).to_string()}));
    }
    json!({"assets": assets, "oracles": {"o": r.pick(&["live", "live", "frozen"]), "p": "live"}, "accounts": accounts,
        "shock": {"prices": prices, "depth_lost": r.pick(&["0", "0", "0.5", "1"])}, "close_factor": r.pick(&["0.5", "1"]),
        "bonus": r.pick(&["0", "0.05", "0.1"]), "liquidations_paused": r.chance(0.1), "max_rounds": 25, "min_repay": "5"})
}
#[test]
fn a_cascade_conserves_collateral_and_debt_and_ignores_the_order_of_accounts() {
    let (mut settled, mut repaid) = (0, 0);
    for_all(
        53,
        400,
        |r| (random_cascade(r), r.next_u64()),
        |(s, k)| {
            let c = cascade(s).unwrap();
            let (d, q) = (&c["debt"], |v: &Value| rat(v.as_str().unwrap()));
            settled += i32::from(c["state"] == "settled");
            repaid += i32::from(d["repaid"] != "0");
            assert_eq!(&q(&d["repaid"]) + &q(&d["remaining"]), q(&d["at_start"]));
            assert!(q(&d["repaid"]) <= q(&d["eligible_at_any_time"]) && q(&d["still_eligible"]) <= q(&d["eligible_at_any_time"]));
            for (id, a) in c["assets"].as_object().unwrap() {
                let sum = |it: &mut dyn Iterator<Item = &Value>| it.fold(Rat::zero(), |t, x| &t + &q(x));
                let depth = sum(&mut s["assets"][id]["bids"].as_array().unwrap().iter().map(|b| &b["size"]));
                let held = sum(&mut s["accounts"].as_array().unwrap().iter().map(|x| &x["collateral"][id]["quantity"]));
                assert_eq!(&q(&a["sold"]) + &q(&a["depth_left"]), &depth * &(&Rat::one() - &q(&s["shock"]["depth_lost"])));
                assert!(q(&a["sold"]) <= held);
            }
            for a in c["accounts"].as_array().unwrap() {
                assert!(!q(&a["debt"]).is_negative() && (a["eligible_at_any_time"] == true || a["repaid"] == "0"));
            }
            assert!(s["liquidations_paused"] != true || d["repaid"] == "0");
            let mut other = s.clone();
            Prng::new(*k).shuffle(other["accounts"].as_array_mut().unwrap());
            let other = cascade(&other).unwrap();
            assert_eq!((&other["debt"], &other["assets"], &other["shortfall"]), (d, &c["assets"], &c["shortfall"]));
            Ok(())
        },
    );
    assert!(settled > 300 && repaid > 100, "{settled} settled, {repaid} with repayments");
}

#[test]
fn a_depleted_shared_book_propagates_a_second_liquidation_without_spending_proceeds_twice() {
    let mut scenario = json!({
        "assets": {
            "X": {"price": "100", "oracle": "shared", "bids": [{"price": "120", "size": "1"}, {"price": "80", "size": "3/2"}]},
            "Y": {"price": "20", "oracle": "shared", "bids": []}
        },
        "oracles": {"shared": "live"},
        "accounts": [
            {"id": "early", "debt": "80", "collateral": {"X": {"quantity": "5/4", "threshold": "7/10"}, "Y": {"quantity": "1/2", "threshold": "1/2"}}},
            {"id": "late", "debt": "110", "collateral": {"X": {"quantity": "2", "threshold": "4/5"}, "Y": {"quantity": "1", "threshold": "1/5"}}}
        ],
        "shock": {"prices": {"X": "1/5"}, "depth_lost": "0"},
        "close_factor": "1", "bonus": "0", "liquidations_paused": false, "max_rounds": 3, "min_repay": "1"
    });
    let result = cascade(&scenario).unwrap();
    assert_eq!(result["state"], "settled");
    assert_eq!(
        result["rounds"],
        json!([
            {"round": 1, "eligible_accounts": 1, "repaid": "80"},
            {"round": 2, "eligible_accounts": 1, "repaid": "96"},
            {"round": 3, "eligible_accounts": 0, "repaid": "0"}
        ])
    );
    assert_eq!(result["assets"]["X"]["sold"], "5/2");
    assert_eq!(result["assets"]["X"]["depth_left"], "0");
    assert_eq!(result["assets"]["X"]["oracle_price"], "64");
    assert_eq!(result["assets"]["Y"]["sold"], "0");
    assert_eq!(result["debt"]["at_start"], "190");
    assert_eq!(result["debt"]["repaid"], "176");
    assert_eq!(result["debt"]["remaining"], "14");

    scenario["max_rounds"] = 2.into();
    let capped = cascade(&scenario).unwrap();
    assert_eq!(capped["state"], "not_converged");
    assert_eq!(capped["shortfall"]["value"], Value::Null);
    assert_eq!(capped["shortfall"]["bounds"]["upper"], "14");
    scenario["max_rounds"] = 1_000.into();
    assert_eq!(cascade(&scenario).unwrap()["rounds"], result["rounds"]);
    for too_many in [1_001, u64::MAX] {
        scenario["max_rounds"] = too_many.into();
        assert_eq!(cascade(&scenario).unwrap_err().code, "max_rounds_required");
    }
}

/// Asset, quantity, threshold.
type Held = Vec<(String, f64, f64)>;
type Books = BTreeMap<String, Vec<(f64, f64)>>;
fn sell(books: &mut Books, held: &Held) -> f64 {
    let mut got = 0.0;
    for (k, q, _) in held {
        let mut q = *q;
        for l in books.get_mut(k).unwrap() {
            let t = q.min(l.1);
            q -= t;
            l.1 -= t;
            got += t * l.0;
        }
    }
    got
}
fn orders(n: usize) -> Vec<Vec<usize>> {
    if n == 0 {
        return vec![vec![]];
    }
    orders(n - 1)
        .iter()
        .flat_map(|o| {
            (0..n)
                .map(|i| {
                    let mut o = o.clone();
                    o.insert(i, n - 1);
                    o
                })
                .collect::<Vec<_>>()
        })
        .collect()
}
/// A second calculation in floating point: it sells for every order of the sellers.
#[test]
fn the_range_of_a_shortfall_holds_every_order_in_which_borrowers_can_sell() {
    let (mut wide, mut tight) = (0, 0);
    let paused = |r: &mut Prng| {
        let mut s = random_cascade(r);
        s["liquidations_paused"] = json!(true);
        s
    };
    for_all(91, 400, paused, |s| {
        let c = cascade(s).unwrap();
        let f = &c["shortfall"];
        let (lower, upper) = if f["value"].is_null() { (num(&f["bounds"]["lower"]), num(&f["bounds"]["upper"])) } else { (num(&f["value"]), num(&f["value"])) };
        let left = 1.0 - num(&s["shock"]["depth_lost"]);
        let kept = |k: &str| 1.0 - num(&s["shock"]["prices"][k]);
        let books: Books = s["assets"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(k, a)| {
                let mut b: Vec<_> = a["bids"].as_array().unwrap().iter().map(|b| (num(&b["price"]) * kept(k), num(&b["size"]) * left)).collect();
                b.sort_by(|x, y| y.0.total_cmp(&x.0));
                (k.clone(), b)
            })
            .collect();
        let seen = |k: &str| if s["oracles"][s["assets"][k]["oracle"].as_str().unwrap()] == "live" { kept(k) } else { 1.0 };
        let mut sellers: Vec<(Held, f64)> = vec![];
        for a in s["accounts"].as_array().unwrap() {
            let held: Held = a["collateral"].as_object().unwrap().iter().map(|(k, x)| (k.clone(), num(&x["quantity"]), num(&x["threshold"]))).collect();
            let debt = num(&a["debt"]) - 1e-9;
            let limit = |at: &dyn Fn(&str) -> f64| held.iter().map(|(k, q, t)| q * 100.0 * at(k) * t).sum::<f64>();
            if limit(&seen) < debt || limit(&kept) < debt || sell(&mut books.clone(), &held) < debt {
                sellers.push((held, debt + 1e-9));
            }
        }
        for order in orders(sellers.len()) {
            let mut b = books.clone();
            let lost: f64 = order.iter().map(|i| (sellers[*i].1 - sell(&mut b, &sellers[*i].0)).max(0.0)).sum();
            assert!(lost <= upper + 1e-6 && lost >= lower - 1e-6, "{lost} outside {lower} to {upper}");
            if sellers.len() == 1 {
                tight += 1;
                assert!((lost - upper).abs() < 1e-6, "one seller leaves no slack");
            }
        }
        wide += i32::from(upper > lower);
        Ok(())
    });
    assert!(wide > 100 && tight > 30, "{wide} {tight}");
}

fn random_net(r: &mut Prng) -> Network {
    let nodes: Vec<String> = ["A", "B", "C", "D", "E"][..usize::try_from(int(r, 2, 5)).unwrap()].iter().map(|x| (*x).to_owned()).collect();
    let assets = nodes.iter().map(|k| (k.clone(), Rat::int(int(r, 0, 30)))).collect();
    let mut owes = vec![];
    for i in 0..int(r, 1, 9) {
        let from = r.pick(&nodes).clone();
        let others: Vec<_> = nodes.iter().filter(|x| **x != from).cloned().collect();
        owes.push(Obligation { id: format!("o{i}"), from, to: r.pick(&others).clone(), amount: Rat::int(int(r, 1, 40)) });
    }
    Network { nodes, assets, owes }
}
#[test]
fn clearing_conserves_value_and_more_assets_never_hurt_anyone() {
    let sum = |m: &BTreeMap<String, Rat>| m.values().fold(Rat::zero(), |t, x| &t + x);
    for_all(
        54,
        400,
        |r| {
            let x = random_net(r);
            let who = r.pick(&x.nodes).clone();
            (x, who)
        },
        |(x, who)| {
            let r = x.clear().unwrap().unwrap();
            assert_eq!(sum(&r.equity), sum(&x.assets));
            assert!(r.defaults.iter().all(|d| r.equity[&d.node].is_zero()));
            assert!(r.equity.values().chain(r.payments.values()).all(|v| !v.is_negative()));
            let mut richer = x.clone();
            *richer.assets.get_mut(who).unwrap() = &x.assets[who] + &Rat::int(7);
            let more = richer.clear().unwrap().unwrap();
            assert!(x.nodes.iter().all(|k| more.payments[k] >= r.payments[k]));
            let b = x.bounds(&Limits { max_iterations: 40, tolerance: Rat::zero(), digits: 30 }).unwrap();
            assert!(x.nodes.iter().all(|k| b.bounds[k].lower <= r.payments[k] && r.payments[k] <= b.bounds[k].upper));
            Ok(())
        },
    );
}
#[test]
fn a_clearing_is_unique_exactly_when_the_bounds_meet() {
    let ring = |r: &mut Prng| {
        let ids = ["A", "B", "C", "D"];
        let assets = ids.iter().map(|k| ((*k).to_owned(), Rat::int(if r.chance(0.7) { 0 } else { int(r, 1, 9) }))).collect();
        let mut owes = vec![];
        for a in ids {
            for b in ids {
                if a != b && r.chance(0.35) {
                    owes.push(Obligation { id: format!("o{}", owes.len()), from: a.to_owned(), to: b.to_owned(), amount: Rat::int(int(r, 1, 9)) });
                }
            }
        }
        Network { nodes: ids.map(str::to_owned).to_vec(), assets, owes }
    };
    let mut apart = 0;
    for_all(77, 300, ring, |x| {
        let b = x.bounds(&Limits { max_iterations: 400, tolerance: rat("0.000001"), digits: 30 }).unwrap();
        let wide = b.widest > rat("0.01");
        apart += i32::from(wide);
        assert_eq!(x.clear().unwrap().unwrap().unique, !wide);
        Ok(())
    });
    assert!(apart > 10, "{apart}");
}

#[test]
fn reserves_of_nested_wrappers_net_the_same_in_any_order() {
    let b = |x: &str, share: i64| Backing { underlying: x.to_owned(), share: Rat::int(share) };
    let wraps = Wraps::from([("wA".to_owned(), vec![b("A", 1)]), ("lp".to_owned(), vec![b("wA", 1)]), ("top".to_owned(), vec![b("A", 0), b("lp", 1)])]);
    let hold = |(who, asset, value, backs): (&str, &str, i64, Option<&str>)| Holding {
        holder: who.to_owned(),
        asset: asset.to_owned(),
        value: Rat::int(value),
        backs: backs.map(str::to_owned),
    };
    let all = [("user", "top", 100, None), ("t", "lp", 130, Some("top")), ("p", "wA", 150, Some("lp")), ("w", "A", 160, Some("wA"))].map(hold);
    for s in 0..24 {
        let mut hs = all.to_vec();
        Prng::new(s).shuffle(&mut hs);
        assert_eq!(look_through(&hs, &wraps).unwrap().total, Rat::int(160));
    }
}

#[test]
fn a_quantile_interval_covers_the_true_quantile_at_its_stated_rate() {
    let (runs, top) = (400, 1_000_000_000i64);
    let hit = (0..runs)
        .filter(|s| {
            let mut r = Prng::new(5_000 + s);
            let xs: Vec<_> = (0..150).map(|_| Rat::new(int(&mut r, 0, top), top).unwrap()).collect();
            let Estimate::Estimated(t) = est::historical_tail(&xs, &rat("0.9"), 5, 0.95).unwrap() else { panic!() };
            let (i, q) = (t.value_at_risk_interval, rat("0.9"));
            i.lower.is_none_or(|x| x <= q) && i.upper.is_none_or(|x| x >= q)
        })
        .count();
    assert!(hit * 100 >= 93 * 400, "{hit} of {runs}");
}
#[test]
fn a_heavy_tail_breaks_the_normal_baseline_and_not_the_history() {
    let mut r = Prng::new(77);
    let xs: Vec<_> = (0..2_500)
        .map(|_| {
            let x = if r.chance(0.03) { 0.2 + r.uniform() * 0.1 } else { r.uniform() * 0.01 };
            rat(&format!("{x:.9}"))
        })
        .collect();
    let Estimate::Estimated(b) = est::tail_backtest(&xs, &rat("0.95"), 250, 5).unwrap() else { panic!() };
    assert!(b.trials == 2_250 && b.historical.p_value > 0.01 && b.normal_baseline.p_value < 0.001);
}
#[test]
fn a_level_change_is_found_and_noise_is_rarely_called_one() {
    let how = |seed| Permutations { seed, block: 1, count: 199, min_each: 10 };
    let run = |xs: &[f64], seed| match level_change(xs, &h(Test::LevelChange), AFTER, how(seed)).unwrap() {
        Outcome::Estimated(x) => x,
        Outcome::Abstained { reason, .. } => panic!("{reason}"),
    };
    let mut r = Prng::new(6);
    let shifted: Vec<f64> = (0..120).map(|i| r.normal() + if i >= 70 { 2.0 } else { 0.0 }).collect();
    let a = run(&shifted, 1);
    assert!(a.rejects_no_change && a.candidate_index.abs_diff(70) <= 4 && (a.shift - 2.0).abs() < 0.6);
    let wrong = (0..200)
        .filter(|s| {
            let mut r = Prng::new(7_000 + s);
            run(&(0..60).map(|_| r.normal()).collect::<Vec<_>>(), i64::try_from(*s).unwrap()).rejects_no_change
        })
        .count();
    assert!(wrong <= 20, "{wrong} of 200 at 5%");
}
#[test]
fn ordinary_points_are_rarely_called_unusual() {
    let flagged = (0..3_000)
        .filter(|s| {
            let mut r = Prng::new(9_000 + s);
            let past: Vec<_> = (0..100).map(|_| r.normal()).collect();
            let now = [r.normal()];
            matches!(anomalies(&past, &now, &h(Test::Anomaly), AFTER, 100).unwrap(), Outcome::Estimated(a) if a.points[0].flagged)
        })
        .count();
    assert!(flagged < 240, "{flagged} of 3,000 at a nominal 5%");
}

#[test]
fn no_sequence_of_steps_takes_value_out_of_a_pool_a_vault_or_a_receipt() {
    for i in 0..1_500 {
        let mut r = Prng::new(7_000 + i);
        let (mut a, mut b) = (size(&mut r, 18), size(&mut r, 18));
        let before = a.big() * b.big();
        for _ in 0..6 {
            let x = size(&mut r, 15);
            if r.chance(0.5) {
                let got = amm::amount_out(x, b, a).unwrap();
                (a, b) = (a.minus(got).unwrap(), b.plus(x).unwrap());
            } else {
                let got = amm::amount_out(x, a, b).unwrap();
                (a, b) = (a.plus(x).unwrap(), b.minus(got).unwrap());
            }
        }
        assert!(a.big() * b.big() >= before && !a.is_zero() && !b.is_zero());
        let want = U256::ONE.plus(b.minus(U256::ONE).unwrap().div_rem(amount(&mut r, 2, 50)).unwrap().0).unwrap();
        if want < b {
            let need = amm::amount_in(want, a, b).unwrap();
            assert!(amm::amount_out(need, a, b).unwrap() >= want);
            if need > u(2) {
                assert!(amm::amount_out(need.minus(u(2)).unwrap(), a, b).unwrap() <= want, "at most one unit more than needed");
            }
        }
        let start = shares::Vault::new(size(&mut r, 12), size(&mut r, 12), u32::try_from(int(&mut r, 0, 6)).unwrap()).unwrap();
        let (mut v, mut held, mut paid) = (start, U256::ZERO, BigInt::from(0));
        for _ in 0..5 {
            let x = size(&mut r, 9);
            let s = if r.chance(0.5) { v.deposit(x) } else { v.mint(x) }.unwrap();
            (v, held, paid) = (s.next, held.plus(s.shares).unwrap(), paid + s.assets.big());
        }
        while !held.is_zero() {
            let part = if r.chance(0.5) { held } else { held.div_rem(u(2)).unwrap().0.plus(U256::ONE).unwrap() };
            let s = v.redeem(part).unwrap();
            (v, held, paid) = (s.next, held.minus(part).unwrap(), paid - s.assets.big());
        }
        assert!(paid >= BigInt::from(0), "a round trip never pays");
        assert_eq!(v.state().1, start.state().1);
        assert!(v.state().0 >= start.state().0, "the others lose nothing");
        let p = shares::Staking::new(size(&mut r, 20), size(&mut r, 20)).unwrap();
        let x = size(&mut r, 18);
        let s = p.shares_for(x).unwrap();
        let (down, up) = (p.ether_for(s).unwrap(), p.ether_for_up(s).unwrap());
        assert!(down <= x && up.minus(down).unwrap() <= U256::ONE);
    }
}
#[test]
fn a_bridge_tape_gives_the_same_ledger_in_any_order_and_with_repeats() {
    use bridge::{Event, Kind};
    for i in 0..600 {
        let mut r = Prng::new(9_000 + i);
        let mut t = vec![];
        for m in 0..8 {
            let (first, second) = *r.pick(&[(Kind::Lock, Kind::Mint), (Kind::Burn, Kind::Release)]);
            let n = amount(&mut r, 1, 50);
            let e = |kind, amount, is_final| Event { kind, message_id: format!("m{m}"), amount, is_final };
            if r.chance(0.9) {
                t.push(e(first, n, r.chance(0.8)));
            }
            if r.chance(0.7) {
                t.push(e(second, if r.chance(0.9) { n } else { n.plus(U256::ONE).unwrap() }, true));
            }
        }
        let a = bridge::reconcile(&t).unwrap();
        let mut again = t.clone();
        again.extend(t.iter().filter(|_| r.chance(0.3)).cloned());
        r.shuffle(&mut again);
        assert_eq!(out(&bridge::reconcile(&again).unwrap()), out(&a));
        if a.state == "consistent" {
            assert_eq!(a.locked, &a.claims + &a.in_flight + &a.owed);
        }
        if out(&a.faults).to_string().contains("without") {
            assert!(a.unbacked > BigInt::from(0));
        }
    }
}
#[test]
fn a_swap_in_a_stable_pool_never_lowers_d_and_coming_back_never_gains() {
    let one = U256::ten_to(18).unwrap();
    for i in 0..400 {
        let mut r = Prng::new(20_000 + i);
        let mut coins = |a, b| amount(&mut r, a, b).times(one).unwrap();
        let (balances, x) = (vec![coins(1_000, 1_000_000), coins(1_000, 1_000_000)], coins(1, 100_000));
        let p = stable_pool::Pool { balances, rates: vec![one; 2], amp: amount(&mut r, 2, 1_000).times(u(100)).unwrap() };
        let fees = |fee| stable_pool::Fees { fee, admin: U256::ZERO };
        let there = stable_pool::swap(&p, 0, 1, x, fees(amount(&mut r, 0, 100_000_000))).unwrap();
        assert!(stable_pool::invariant(&there.pool).unwrap().plus(u(2)).unwrap() >= stable_pool::invariant(&p).unwrap(), "case {i}");
        assert!(stable_pool::swap(&there.pool, 1, 0, there.out, fees(U256::ZERO)).unwrap().out <= x, "case {i}");
    }
}
#[test]
fn the_fair_value_of_reserves_is_at_most_the_spot_value_and_no_swap_lowers_it() {
    for i in 0..400 {
        let mut r = Prng::new(21_000 + i);
        let (big, small) = ((1_000_000, 1_000_000_000_000), (1, 1_000_000));
        let (a, b, x, y) = (amount(&mut r, big.0, big.1), amount(&mut r, big.0, big.1), amount(&mut r, small.0, small.1), amount(&mut r, small.0, small.1));
        let v = amm::reserve_value(a, b, x, y).unwrap();
        assert!(v.fair <= v.spot);
        let (ma, mb) = amm::reserves_at(a, b, x, y).unwrap();
        assert!(ma * x.big() + mb * y.big() <= BigInt::from(2) * (x.big() + y.big()) + v.fair.to_string().parse::<BigInt>().unwrap());
        let d = amount(&mut r, 1, big.1);
        let after = amm::reserve_value(a.plus(d).unwrap(), b.minus(amm::amount_out(d, a, b).unwrap()).unwrap(), x, y).unwrap();
        assert!(after.fair >= v.fair);
    }
}
#[test]
fn the_value_of_a_price_range_never_falls_as_the_price_rises() {
    let unit = range::Q96.div_rem(u(1_000)).unwrap().0;
    for i in 0..200 {
        let mut r = Prng::new(22_000 + i);
        let (low, more) = (amount(&mut r, 100, 2_000), amount(&mut r, 100, 3_000));
        let p = range::Range {
            liquidity: amount(&mut r, 1_000_000_000, 1_000_000_000_000),
            lower: low.times(unit).unwrap(),
            upper: low.plus(more).unwrap().times(unit).unwrap(),
        };
        let mut at: Vec<_> = (0..8).map(|_| amount(&mut r, 1, 6_000)).collect();
        at.sort();
        let values: Vec<_> = at.iter().map(|x| range::value_in_b(&p, x.times(unit).unwrap()).unwrap()).collect();
        assert!(values.windows(2).all(|v| v[1].plus(u(100)).unwrap() >= v[0]), "case {i}");
        assert!(values[7] <= range::holdings(&p, p.upper).unwrap().b);
    }
}

#[test]
fn the_spread_of_feeds_does_not_depend_on_their_order_or_decimals() {
    let feed = |id: usize, answer: BigInt, decimals: u32, age: u64| Quote {
        id: format!("f{id}"),
        upstream: Some(format!("u{id}")),
        decimals,
        reading: Reading::Fresh(Price { round: None, answer, age }),
    };
    for_all(
        229,
        300,
        |r| {
            (0..int(r, 2, 5)).map(|_| (int(r, 1, 1_000_000), u32::try_from(int(r, 0, 18)).unwrap(), u64::try_from(int(r, 0, 100)).unwrap())).collect::<Vec<_>>()
        },
        |xs| {
            let all: Vec<Quote> = xs.iter().enumerate().map(|(i, (x, d, age))| feed(i, BigInt::from(*x) * BigInt::from(10).pow(*d), *d, *age)).collect();
            let a = deviation(&all, &rat("0.5")).unwrap();
            let (low, high) = (xs.iter().map(|x| x.0).min().unwrap(), xs.iter().map(|x| x.0).max().unwrap());
            assert_eq!(a.spread, Some(Rat::new(high - low, low).unwrap()));
            assert_eq!((a.exceeds, a.independent), (Some(2 * (high - low) > low), Some(true)));
            assert_eq!(a.seconds_apart, Some(xs.iter().map(|x| x.2).max().unwrap() - xs.iter().map(|x| x.2).min().unwrap()));
            assert_eq!(deviation(&all.into_iter().rev().collect::<Vec<_>>(), &rat("0.5")).unwrap(), a);
            Ok(())
        },
    );
    for nothing in [0, -1] {
        let d = deviation(&[feed(0, 1.into(), 0, 0), feed(1, nothing.into(), 0, 0)], &Rat::zero()).unwrap();
        assert_eq!((d.spread, d.left_out[0].state), (None, "invalid"));
    }
}
