//! Runs one recorded job and gives the result in the form of the recorded answer.
#![allow(dead_code, clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_replay::rational::Rat;
use dsi_risk::estimators::{self as est, Draws};
use dsi_risk::hypotheses::{self as hyp, Declaration, Hypothesis, Permutations};
use dsi_risk::mechanics::{amm, bridge, dependency, deployment, governance, oracle, portfolio, range, shares, stable_pool, stablecoin, withdrawal};
use dsi_risk::{Error, Result, U256, cascade, comparison, contagion, exposure, laboratory, liquidity, read, scenario};
use num_bigint::BigInt;
use serde::Serialize;
use serde::de::DeserializeOwned;
use serde_json::{Value, json};
use std::collections::BTreeMap;

pub fn out(x: &impl Serialize) -> Value {
    serde_json::to_value(x).unwrap()
}
pub fn rat(x: &str) -> Rat {
    Rat::parse(x).unwrap()
}
pub fn u(x: u128) -> U256 {
    U256::new(x)
}
fn get<T: DeserializeOwned>(j: &Value, k: &str) -> Result<T> {
    read(&j[k])
}
fn list(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
fn change(j: &Value) -> Result<shares::Change> {
    Ok(match j["delta"].as_str().and_then(|x| x.strip_prefix('-')) {
        Some(x) => shares::Change::Loss(U256::parse(x)?),
        None => shares::Change::Gain(get(j, "delta")?),
    })
}
fn amounts(v: &Value) -> Result<Vec<portfolio::Amount>> {
    read(v)
}

pub fn run(kind: &str, j: &Value) -> Result<Value> {
    let n = |k: &str| get::<U256>(j, k);
    let pool = || -> Result<amm::Pool> { Ok(amm::Pool { a: n("a")?, b: n("b")?, supply: n("supply")? }) };
    let from = || j["dataFrom"].as_str().unwrap();
    Ok(match kind {
        "swap" => out(&(amm::amount_out(n("x")?, n("a")?, n("b")?)?, amm::slippage_ppm(n("x")?, n("a")?, n("b")?)?.to_string())),
        "swap_in" => out(&amm::amount_in(n("y")?, n("a")?, n("b")?)?),
        "mint" => out(&amm::mint(pool()?, n("x")?, n("y")?)?),
        "burn" => out(&amm::burn(pool()?, n("x")?)?),
        "amm_fee" => out(&amm::protocol_fee_shares(pool()?, n("k")?)?),
        "reserve" => {
            let (v, (a, b)) = (amm::reserve_value(n("a")?, n("b")?, n("pa")?, n("pb")?)?, amm::reserves_at(n("a")?, n("b")?, n("pa")?, n("pb")?)?);
            json!([v.spot.to_string(), v.fair.to_string(), a.to_string(), b.to_string()])
        }
        "holding" => out(&amm::against_holding((n("a")?, n("b")?), (n("a2")?, n("b2")?), &get(j, "price")?)?),
        "vault" => {
            let v: shares::Vault = get(j, "vault")?;
            let step = |s: Result<shares::Step>| s.map_or_else(|e| json!(e.code), |s| out(&s));
            json!([
                step(v.deposit(n("x")?)),
                step(v.mint(n("x")?)),
                step(v.withdraw(n("x")?)),
                step(v.redeem(n("x")?)),
                v.worth(n("x")?)?,
                v.revalue(change(j)?)?
            ])
        }
        "staking" => {
            let s = shares::Staking::new(n("ether")?, n("shares")?)?;
            json!([s.shares_for(n("x")?)?, s.ether_for(n("x")?)?, s.ether_for_up(n("x")?)?, s.report(change(j)?)?])
        }
        "peg" => {
            let p = stablecoin::PegModule::new(get(j, "decimals")?, n("fee_in")?, n("fee_out")?, n("reserve")?)?;
            json!([p.sell(n("x")?)?, p.buy(n("x")?)?])
        }
        "backing" => out(&stablecoin::backing(&get::<Vec<_>>(j, "reserves")?, &get(j, "liabilities")?)?),
        "run" => out(&stablecoin::redemption_run(&get(j, "issuer")?, &get(j, "demand")?)?),
        "bridge" => out(&bridge::reconcile(&get::<Vec<_>>(j, "events")?)?),
        "oracle" => {
            let round = |r: &Value| {
                let answer = r["answer"].as_str().and_then(|x| x.parse::<BigInt>().ok()).ok_or(Error::usage("answer_required"))?;
                Ok(oracle::Round { round: get(r, "round")?, answer, updated_at: get(r, "updated_at")? })
            };
            let rounds: Vec<_> = list(&j["rounds"]).iter().map(round).collect::<Result<_>>()?;
            out(&oracle::reading(&rounds, get(j, "at")?, get(j, "max_age")?)?)
        }
        "composed" => {
            let leg = |l: &Value| {
                let reading = match l["reading"]["state"].as_str() {
                    Some("none") => oracle::Reading::None,
                    Some("invalid") => oracle::Reading::Invalid { reason: "not_positive", round: 1 },
                    Some("stale") => oracle::Reading::Stale(get(l, "reading")?),
                    _ => oracle::Reading::Fresh(get(l, "reading")?),
                };
                Ok(oracle::Leg { id: get(l, "id")?, upstream: get(l, "upstream")?, decimals: get(l, "decimals")?, reading, inverse: l["inverse"] == true })
            };
            out(&oracle::composed(&list(&j["legs"]).iter().map(leg).collect::<Result<Vec<_>>>()?, get(j, "decimals")?)?)
        }
        "operation" => {
            let (stage, ready) = governance::operation_state(&get(j, "op")?, get(j, "at")?, get(j, "min_delay")?)?;
            json!([stage, ready])
        }
        "exit" => out(&governance::exit_window(&get::<Vec<_>>(j, "paths")?, get(j, "exit")?, get(j, "notice")?)?),
        "ltv" => out(&portfolio::loan_to_value(&amounts(&j["collateral"])?, &amounts(&j["debts"])?)?),
        "capacity" => {
            let collateral: Vec<_> = j["collateral"].as_array().unwrap().iter().map(|c| Ok((read(c)?, get(c, "factor")?))).collect::<Result<_>>()?;
            json!(portfolio::borrow_capacity(&collateral, &amounts(&j["debts"])?, &get(j, "asset")?)?.to_string())
        }
        "factors" => out(&portfolio::factor_loss(&get::<Vec<_>>(j, "positions")?, &get(j, "shocks")?)?),
        "stable" => {
            let p: stable_pool::Pool = get(j, "pool")?;
            let s = stable_pool::swap(&p, get(j, "i")?, get(j, "j")?, n("dx")?, stable_pool::Fees { fee: n("fee")?, admin: n("admin")? });
            json!([
                stable_pool::invariant(&p)?,
                stable_pool::virtual_price(&p, n("supply")?)?,
                stable_pool::market_value(&p, &get::<Vec<U256>>(j, "prices")?)?,
                s.map_or_else(|e| json!(e.code), |s| out(&s))
            ])
        }
        "range" => json!([range::holdings(&get(j, "range")?, n("p")?)?, range::value_in_b(&get(j, "range")?, n("p")?)?]),
        "fees" => {
            let v = withdrawal::FeeVault::new(get(j, "vault")?, n("entry")?, n("exit")?, n("cash")?)?;
            let step = |s: Result<withdrawal::FeeStep>| s.map_or_else(|e| json!(e.code), |s| out(&s));
            json!([step(v.deposit(n("x")?)), step(v.mint(n("x")?)), step(v.withdraw(n("x")?)), step(v.redeem(n("x")?))])
        }
        "short_cash" => {
            let requests: Vec<_> = list(&j["requests"]).iter().map(|r| Ok((r["id"].as_str().unwrap(), get(r, "amount")?))).collect::<Result<_>>()?;
            out(&withdrawal::short_cash(&requests, n("cash")?)?)
        }
        "queue" => out(&withdrawal::finalize(&get::<Vec<_>>(j, "requests")?, n("rate")?, n("budget")?, get(j, "limit")?)?),
        "depend" => out(&dependency::dependency_exposure(&get::<Vec<_>>(j, "holdings")?, &get::<Vec<_>>(j, "links")?, &get::<Vec<String>>(j, "incomplete")?)?),
        "identify" => out(&deployment::identify(&j["view"], j["contract"].as_str().unwrap(), &get(j, "calculations")?)?),
        "depth" => out(&liquidity::executable(&get::<Vec<_>>(j, "levels")?, &get(j, "quantity")?, &get(j, "reference")?, &get(j, "limit")?)?),
        "product" => {
            let (amount_out, slippage) = liquidity::constant_product_out(&get(j, "reserveIn")?, &get(j, "reserveOut")?, &get(j, "amountIn")?, &get(j, "fee")?)?;
            json!({ "amount_out": amount_out, "slippage": slippage })
        }
        "look" => out(&exposure::look_through(&get::<Vec<_>>(j, "holdings")?, &get(j, "wraps")?)?),
        "reuse" => out(&exposure::reuse(&get::<Vec<_>>(j, "claims")?, &get(j, "backing")?)),
        "sources" => out(&exposure::common_oracle(&get::<Vec<_>>(j, "exposures")?, &get::<BTreeMap<_, _>>(j, "upstreams")?)?),
        "herfindahl" => out(&exposure::concentration(&get::<Vec<_>>(j, "values")?, &get(j, "unattributed")?)?),
        "clearing" => contagion::clear(j)?,
        "bounds" => out(&get::<contagion::Network>(j, "network")?.bounds(&get(j, "limits")?)?),
        "cascade" => cascade::cascade(j)?,
        "volatility" => out(&est::volatility(&get::<Vec<_>>(j, "points")?, get(j, "step")?, get(j, "min")?)?),
        "drawdown" => out(&est::max_drawdown(&get::<Vec<_>>(j, "points")?, get(j, "step")?)?),
        "tail" => out(&est::historical_tail(&get::<Vec<_>>(j, "losses")?, &get(j, "level")?, get(j, "min")?, get(j, "confidence")?)?),
        "backtest" => out(&est::tail_backtest(&get::<Vec<_>>(j, "losses")?, &get(j, "level")?, get(j, "window")?, get(j, "min")?)?),
        "correlation" => out(&est::correlation(&get::<Vec<_>>(j, "x")?, &get::<Vec<_>>(j, "y")?, get(j, "min")?, get(j, "confidence")?)?),
        "joint" => out(&est::joint_bounds(&get::<Vec<_>>(j, "p")?)?),
        "bootstrap" => {
            let d = Draws { seed: get(j, "seed")?, block: get(j, "block")?, draws: get(j, "draws")?, confidence: get(j, "confidence")? };
            out(&est::block_bootstrap(&get::<Vec<f64>>(j, "x")?, est::mean, d)?)
        }
        "curves" => {
            let (x, shape, p): (f64, f64, f64) = (get(j, "x")?, get(j, "shape")?, get(j, "p")?);
            let all = [
                est::normal_cdf(x),
                est::normal_quantile(p)?,
                est::gamma_cdf(shape, x.abs())?,
                est::gamma_quantile(p, shape)?,
                est::binomial_cdf(get(j, "k")?, get(j, "n")?, p),
                x,
            ];
            out(&all.map(est::sig))
        }
        "declare" => out(&Hypothesis::declare(read::<Declaration>(j)?)?),
        "level_change" => {
            let how = Permutations { seed: get(j, "seed")?, block: get(j, "block")?, count: get(j, "permutations")?, min_each: get(j, "minEach")? };
            out(&hyp::level_change(&get::<Vec<f64>>(j, "x")?, &get(j, "hypothesis")?, from(), how)?)
        }
        "anomalies" => {
            out(&hyp::anomalies(&get::<Vec<f64>>(j, "reference")?, &get::<Vec<f64>>(j, "points")?, &get(j, "hypothesis")?, from(), get(j, "minReference")?)?)
        }
        "event_rate" => out(&hyp::event_rate(&get(j, "data")?, &get(j, "hypothesis")?, from())?),
        "breach" => out(&hyp::simulated_breach(&get(j, "path")?, get(j, "seed")?, &get(j, "hypothesis")?, from())?),
        "stress" => laboratory::assess_stress(j["stress"].as_str().unwrap(), get(j, "points")?)?,
        "comparison" => comparison::compare_stresses(j["level"].as_str().unwrap())?,
        "transmission" => laboratory::transmission(&get(j, "fall")?, &get(j, "depth_lost")?, &get(j, "pool")?)?,
        "scenario" => out(&scenario::run_scenario(read(j)?)?),
        _ => panic!("unknown kind {kind}"),
    })
}
/// The answer as one line: canonical JSON, or the reason of a refusal.
pub fn line(kind: &str, input: &Value) -> String {
    match run(kind, input) {
        Ok(v) => dsi_replay::canonical::canonical(&v).unwrap(),
        Err(Error { code, .. }) => format!("!{code}"),
    }
}

/// The date of the data in every test of a declared hypothesis.
pub const AFTER: &str = "2025-01-02T00:00:00Z";
pub fn declared(test: hyp::Test, alpha: f64, comparisons: u32) -> Hypothesis {
    let text = |x: &str| x.to_owned();
    let d = Declaration {
        id: text("h"),
        statement: text("synthetic"),
        would_refute: text("synthetic"),
        test,
        alpha,
        comparisons,
        declared_at: text("2025-01-01T00:00:00Z"),
    };
    Hypothesis::declare(d).unwrap()
}
pub fn h(test: hyp::Test) -> Hypothesis {
    declared(test, 0.05, 1)
}
/// Day `i` after 1 January 2025.
pub fn day(i: i64) -> String {
    dsi_replay::evidence::to_text(dsi_replay::evidence::instant("2025-01-01T00:00:00Z").unwrap() + i * 86_400_000)
}
