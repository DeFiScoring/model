//! Frozen answers. `risk-reference` comes from the independent Python
//! references. `risk` holds the calls that the replaced JavaScript tests made,
//! with the answers of the replaced code.
//! See `migration/domain/finance/README.md`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::{out, rat, run, u};
use dsi_replay::canonical::{canonical, sha256};
use dsi_replay::rational::Rat;
use dsi_risk::estimators as est;
use dsi_risk::hypotheses::{Declaration, Hypothesis, Outcome, Permutations, Test, level_change};
use dsi_risk::mechanics::{amm, dependency, portfolio, shares, stable_pool, stablecoin, withdrawal};
use dsi_risk::{U256, read};
use num_bigint::BigInt;
use serde_json::{Value, json};
use std::collections::BTreeMap;

fn lines(name: &str) -> Vec<Value> {
    std::fs::read_to_string(format!("{}/../../../../migration/domain/finance/vectors/{name}", env!("CARGO_MANIFEST_DIR")))
        .expect("the vector file is part of the repository")
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

#[test]
fn every_call_of_the_replaced_tests_gives_the_same_answer() {
    let (mut same, mut refused, mut other_code, mut stricter) = (0, 0, 0, 0);
    for (i, v) in lines("risk.v1.jsonl").iter().enumerate() {
        let kind = v["kind"].as_str().unwrap();
        let at = format!("line {} {kind}", i + 1);
        match run(kind, &v["input"]) {
            Err(e) => {
                assert_eq!(Some(e.code), v["refused"].as_str(), "{at}");
                match v["legacy"].as_str() {
                    None => refused += 1,
                    Some("accepted") => stricter += 1,
                    Some(_) => other_code += 1,
                }
            }
            Ok(a) => {
                if v["want"].is_null() {
                    assert_eq!(json!(sha256(canonical(&a).unwrap().as_bytes())), v["sha256"], "{at}");
                } else {
                    assert_eq!(canonical(&a), canonical(&v["want"]), "{at}");
                }
                same += 1;
            }
        }
    }
    assert_eq!((same, refused, other_code, stricter), (1409, 175, 72, 16));
}

/// Whole views of the synthetic dossier of #19, as its own code gives them.
#[test]
fn a_real_dossier_view_names_the_calculation() {
    let mut identified = 0;
    for v in lines("dossier-views.v1.jsonl") {
        for (contract, want) in v["answers"].as_object().unwrap() {
            let got = run("identify", &json!({"view": v["view"], "contract": contract, "calculations": v["calculations"]})).unwrap();
            assert_eq!(canonical(&got), canonical(want), "{contract}");
            identified += usize::from(got["state"] == "identified");
        }
    }
    assert!(identified >= 4, "{identified} contracts");
}

fn near(a: f64, b: &Value, room: f64) {
    let b = b.as_f64().unwrap();
    assert!((a - b).abs() <= room * b.abs().max(1.0), "{a} and {b}");
}
fn big(j: &Value, k: &str) -> U256 {
    read(&j[k]).unwrap()
}
fn rats(j: &Value) -> Vec<Rat> {
    read(j).unwrap()
}
fn floats(j: &Value) -> Vec<f64> {
    read(j).unwrap()
}
fn estimated<T: std::fmt::Debug, V: std::fmt::Debug>(x: est::Estimate<T, V>) -> T {
    match x {
        est::Estimate::Estimated(x) => x,
        other => panic!("{other:?}"),
    }
}
fn stats(j: &Value, w: &Value) {
    let prices = rats(&j["prices"]);
    let points: Vec<_> = (0..).zip(&prices).map(|(i, p)| est::Point { t: common::day(i), price: Some(p.clone()) }).collect();
    let steps: Vec<Rat> = prices.windows(2).map(|p| p[1].div(&p[0]).unwrap()).collect();
    let losses: Vec<Rat> = steps.iter().map(|x| &Rat::one() - x).collect();
    let logs: Vec<_> = steps.iter().map(|x| Some(x.to_f64().ln())).collect();
    let waves: Vec<_> = (0..logs.len()).map(|k| Some((7.0 * k as f64).sin())).collect();
    near(estimated(est::volatility(&points, 86_400, 10).unwrap()).value, &w["sd"], 1e-9);
    assert_eq!(out(&estimated(est::max_drawdown(&points, 86_400).unwrap()).value), w["drawdown"]);
    near(estimated(est::correlation(&logs, &waves, 10, 0.95).unwrap()).value, &w["corr"], 1e-9);
    let tail = estimated(est::historical_tail(&losses, &rat(j["level"].as_str().unwrap()), 5, 0.95).unwrap());
    assert_eq!((out(&tail.value_at_risk), out(&tail.expected_shortfall)), (w["var"].clone(), w["shortfall"].clone()));
    for (i, v) in w["cdf"].as_array().into_iter().flatten().enumerate() {
        near(est::normal_cdf((i as f64 - 28.0) / 4.0), v, 1e-13);
    }
    for (k, v) in (0..).zip(w["binom"].as_array().into_iter().flatten()) {
        near(est::binomial_cdf(k, 40, 0.07), v, 1e-12);
    }
    for (k, v) in w["poisson"].as_array().into_iter().flatten().enumerate() {
        near(1.0 - est::gamma_cdf(k as f64 + 1.0, 3.7).unwrap(), v, 1e-12);
    }
}
fn extra(j: &Value, w: &Value) {
    let (losses, level) = (rats(&j["losses"]), rat(j["level"].as_str().unwrap()));
    let tail = estimated(est::historical_tail(&losses, &level, 5, 0.95).unwrap()).value_at_risk_interval;
    assert_eq!((out(&tail.lower), out(&tail.upper)), (w["lower"].clone(), w["upper"].clone()));
    assert_eq!(tail.open_ended, w["lower"].is_null() || w["upper"].is_null());
    let test = estimated(est::tail_backtest(&losses, &level, 50, 5).unwrap());
    for (x, y) in [(&test.historical, &w["historical"]), (&test.normal_baseline, &w["baseline"])] {
        assert_eq!(json!(x.exceedances), y[0]);
        near(x.p_value, &y[1], 1e-9);
        near(x.expected, &w["expected"], 1e-9);
    }
    let some = |v: &Value| floats(v).into_iter().map(Some).collect::<Vec<_>>();
    let c = estimated(est::correlation(&some(&j["x"]), &some(&j["y"]), 4, 0.95).unwrap());
    for (a, b) in [c.value, c.interval.lower, c.interval.upper].into_iter().zip(w["corr"].as_array().unwrap()) {
        near(a, b, 1e-9);
    }
    let how = Permutations { seed: 1, block: 1, count: 199, min_each: read(&j["min_each"]).unwrap() };
    let Outcome::Estimated(l) = level_change(&floats(&j["x"]), &common::h(Test::LevelChange), common::AFTER, how).unwrap() else { panic!() };
    assert_eq!(json!(l.candidate_index), w["change"][0]);
    near(l.shift, &w["change"][1], 1e-9);
}

#[test]
fn the_independent_references_agree() {
    let mut seen = BTreeMap::new();
    for v in lines("risk-reference.v1.jsonl") {
        let (kind, j, w) = (v["kind"].as_str().unwrap(), &v["input"], &v["want"]);
        *seen.entry(kind.to_owned()).or_insert(0) += 1;
        let none = || "-1".to_owned();
        let got = match kind {
            "stats" => {
                stats(j, w);
                continue;
            }
            "extra" => {
                extra(j, w);
                continue;
            }
            "stable" => {
                let decimals: Vec<u32> = read(&j["decimals"]).unwrap();
                let ten = |n: u32| U256::ten_to(n).unwrap();
                let p =
                    stable_pool::Pool { balances: read(&j["balances"]).unwrap(), rates: decimals.iter().map(|d| ten(36 - d)).collect(), amp: big(j, "amp") };
                let sold = stable_pool::swap(&p, 0, 1, big(j, "dx"), stable_pool::Fees { fee: U256::ZERO, admin: U256::ZERO }).unwrap().out;
                let unit = ten(18 - decimals[1]).big();
                // The reference solves the equation exactly; the published loop stops within a few units.
                for (ours, theirs, room) in [(stable_pool::invariant(&p).unwrap().big(), &w[0], BigInt::from(20)), (sold.big() * &unit, &w[1], unit + 20)] {
                    let gap = ours - theirs.as_str().unwrap().parse::<BigInt>().unwrap();
                    assert!(gap >= -&room && gap <= room, "{gap}: {j}");
                }
                continue;
            }
            "clearing" => run("clearing", j).unwrap()["payments"].clone(),
            "swap" => {
                let (x, a, b, y) = (big(j, "x"), big(j, "a"), big(j, "b"), big(j, "y"));
                json!([
                    amm::amount_out(x, a, b).unwrap(),
                    if y < b { amm::amount_in(y, a, b).unwrap().to_string() } else { none() },
                    amm::slippage_ppm(x, a, b).unwrap().to_string()
                ])
            }
            "pool" => {
                let (a, b, more) = (big(j, "a"), big(j, "b"), u(1_000_000_000));
                let empty = amm::Pool { a: U256::ZERO, b: U256::ZERO, supply: U256::ZERO };
                let (first, p) = amm::mint(empty, a.plus(u(2_000)).unwrap(), b.plus(u(2_000)).unwrap()).unwrap();
                let add = |k: &str, x: U256| big(j, k).plus(more.times(x).unwrap()).unwrap();
                json!([first, amm::mint(p, add("x", a), add("y", b)).unwrap().0, amm::isqrt(a)])
            }
            "vault" => {
                let (a, s, x) = (big(j, "a"), big(j, "s"), big(j, "x"));
                let v = shares::Vault::new(a, s, read(&j["o"]).unwrap()).unwrap();
                let got = v.deposit(x).unwrap().shares;
                json!([got, v.mint(x).unwrap().assets, if x <= a && got < s { v.withdraw(x).unwrap().shares.to_string() } else { none() }, v.worth(s).unwrap()])
            }
            "stake" => {
                let p = shares::Staking::new(big(j, "a"), big(j, "b")).unwrap();
                json!([p.shares_for(big(j, "x")).unwrap(), p.ether_for(big(j, "x")).unwrap(), p.ether_for_up(big(j, "x")).unwrap()])
            }
            "peg" => {
                let p = stablecoin::PegModule::new(read(&j["d"]).unwrap(), big(j, "fee"), big(j, "fee"), big(j, "x")).unwrap();
                json!([p.sell(big(j, "x")).unwrap().coins, p.buy(big(j, "x")).unwrap().coins])
            }
            "run" => {
                let mut issuer = j.clone();
                issuer.as_object_mut().unwrap().remove("demand");
                let r = stablecoin::redemption_run(&read(&issuer).unwrap(), &rat(j["demand"].as_str().unwrap())).unwrap();
                json!([r.paid, r.sale_loss, r.backing_of_the_rest])
            }
            "ltv" => {
                let mut c = j["c"].clone();
                let factor = rat(c.as_object_mut().unwrap().remove("factor").unwrap().as_str().unwrap());
                let (c, d): (portfolio::Amount, portfolio::Amount) = (read(&c).unwrap(), read(&j["debt"]).unwrap());
                let (ratio, room) = (portfolio::loan_to_value(&[c], &[d]).unwrap().ratio, portfolio::borrow_capacity(&[(c, factor)], &[d], &d).unwrap());
                json!([ratio, room.to_string()])
            }
            "factors" => {
                let l = portfolio::factor_loss(&read::<Vec<_>>(&j["pos"]).unwrap(), &read(&j["sh"]).unwrap()).unwrap();
                json!([l.total, l.largest_factor_alone])
            }
            "ranged" => {
                let h = run("range", &json!({"range": {"liquidity": j["L"], "lower": j["lower"], "upper": j["upper"]}, "p": j["p"]})).unwrap();
                json!([h[0]["a"], h[0]["b"]])
            }
            "growth" => json!([amm::protocol_fee_shares(amm::Pool { a: big(j, "a"), b: big(j, "b"), supply: big(j, "s") }, big(j, "k")).unwrap()]),
            "fees" => {
                let v = shares::Vault::new(big(j, "a"), big(j, "s"), read(&j["o"]).unwrap()).unwrap();
                let (v, x) = (withdrawal::FeeVault::new(v, big(j, "entry"), big(j, "exit"), big(j, "a")).unwrap(), big(j, "x"));
                let or = |r: dsi_risk::Result<withdrawal::FeeStep>, f: fn(withdrawal::FeeStep) -> U256| r.map_or_else(|_| none(), |s| f(s).to_string());
                json!([v.deposit(x).unwrap().shares, or(v.redeem(x), |s| s.assets), or(v.withdraw(x), |s| s.shares)])
            }
            "queue" => {
                let q = withdrawal::finalize(&read::<Vec<_>>(&j["requests"]).unwrap(), big(j, "rate"), big(j, "budget"), read(&j["limit"]).unwrap()).unwrap();
                Value::from(q.finalized.iter().map(|f| f.paid).chain([q.budget_left]).map(|x| out(&x)).collect::<Vec<_>>())
            }
            "depend" => {
                let link = |l: &Value| dependency::Link { from: read(&l[0]).unwrap(), to: read(&l[1]).unwrap(), kind: read(&json!("backing")).unwrap() };
                let links: Vec<_> = j["links"].as_array().unwrap().iter().map(link).collect();
                let e = dependency::dependency_exposure(&read::<Vec<_>>(&j["holdings"]).unwrap(), &links, &[]).unwrap();
                Value::from(e.things.iter().map(|t| format!("{}={}", t.name, t.value)).collect::<Vec<_>>())
            }
            other => panic!("{other}"),
        };
        assert_eq!(&got, w, "{kind} {j}");
    }
    assert_eq!(seen.len(), 17);
    assert!(seen.iter().all(|(k, n)| *n == if k == "stats" || k == "extra" { 12 } else { 60 }), "{seen:?}");
}

#[test]
fn a_changed_declaration_is_refused() {
    let h = common::h(Test::Anomaly);
    let mut v = out(&h);
    assert_eq!(read::<Hypothesis>(&v).unwrap().digest(), h.digest());
    v["alpha"] = json!(0.1);
    assert!(read::<Hypothesis>(&v).is_err());
    let d: Declaration = h.declaration().clone();
    assert_eq!(Hypothesis::declare(d).unwrap().digest(), h.digest());
}
