//! Answers the cases of the independent Python oracle (#125) with these engines.
//!
//! The form of a case and of an answer is in `native/python/eval/dsi_eval/finance/README.md`.
//! This file only renames fields. What it has to calculate itself is a sum of
//! equal names, one division or the step from the highest price that breaks to
//! the lowest that holds.
use dsi_finance::boundary::{Boundary, LowestPrice, liquidation_price};
use dsi_finance::comet::{self, Asset, Base, Borrower, Curve};
use dsi_finance::morpho::{self, Holding, Market, Part};
use dsi_finance::morpho_oracle::{Feed, Side, price};
use dsi_finance::position::{SNAPSHOT, reconstruct};
use dsi_finance::u256::U256;
use dsi_replay::canonical::digest;
use dsi_replay::rational::Rat;
use dsi_replay::{Error, Result};
use dsi_risk::cascade::{Outcome, Scenario};
use dsi_risk::exposure::{Concentration, Holding as Held, Wraps, concentration, look_through};
use dsi_risk::measures;
use serde_json::{Value, json};

fn uint(v: &Value) -> Result<U256> {
    U256::parse(v.as_str().unwrap_or_default())
}
fn count(v: &Value) -> Result<u32> {
    v.as_u64().and_then(|n| u32::try_from(n).ok()).ok_or(Error::usage("expected_count"))
}
fn many<T>(v: &Value, f: impl Fn(&Value) -> Result<T>) -> Result<Vec<T>> {
    v.as_array().ok_or(Error::usage("expected_list"))?.iter().map(f).collect()
}
fn rat(v: &Value) -> Result<Rat> {
    Rat::parse(v.as_str().unwrap_or_default())
}
fn text(x: &impl ToString) -> Value {
    x.to_string().into()
}

fn aave(q: &Value) -> Result<Value> {
    let mut legs = q["legs"].clone();
    for (i, l) in legs.as_array_mut().into_iter().flatten().enumerate() {
        l["leg_id"] = i.to_string().into();
    }
    let snapshot = json!({"schema": SNAPSHOT, "as_of": q["as_of"], "max_price_age_seconds": q["max_price_age_seconds"],
        "base_currency": {"decimals": q["base_decimals"]}, "accounts": [{"account_id": "a", "legs": legs}]});
    let r = reconstruct(&snapshot, q["release"].as_str().unwrap_or_default())?;
    let a = &r.accounts[0];
    let f = a.fixed.ok_or(Error::usage("missing_price"))?;
    let exact = &a.to_value()["exact"];
    Ok(json!({"exact_health_factor": exact["health_factor"], "exact_ltv": exact["ltv"], "exact_buffer": exact["buffer"],
        "total_collateral_base": text(&f.collateral), "total_debt_base": text(&f.debt), "average_threshold_bps": text(&f.average_threshold),
        "average_ltv_bps": text(&f.average_ltv), "health_factor_wad": f.health.map(|h| text(&h)), "available_borrows_base": text(&f.available),
        "liquidatable": a.liquidation_eligible}))
}

fn base(q: &Value) -> Result<Base> {
    Ok(Base { price: uint(&q["price"])?, scale: uint(&q["scale"])? })
}
fn comet_account(q: &Value) -> Result<Value> {
    let asset = |a: &Value| {
        Ok(Asset {
            balance: uint(&a["balance"])?,
            price: Some(uint(&a["price"])?),
            scale: uint(&a["scale"])?,
            borrow_factor: uint(&a["borrow_factor"])?,
            liquidate_factor: uint(&a["liquidate_factor"])?,
            liquidation_factor: uint(&a["liquidation_factor"])?,
        })
    };
    let b =
        Borrower { principal: uint(&q["principal"])?, borrow_index: uint(&q["borrow_index"])?, base: base(&q["base"])?, assets: many(&q["assets"], asset)? };
    let a = comet::account(&b)?;
    let absorb = comet::absorb(&b)?.map(|x| json!({"credit_value": text(&x.credit), "supplied": text(&x.supplied), "shortfall": text(&x.shortfall)}));
    Ok(json!({"debt": text(&a.debt), "debt_value": text(&a.debt_value), "collateral_value": text(&a.collateral), "borrow_limit": text(&a.borrowing),
        "liquidation_limit": text(&a.liquidation), "liquidatable": a.liquidatable, "capacity": text(&a.capacity), "absorb": absorb}))
}
fn comet_accrue(q: &Value) -> Result<Value> {
    let curve = |c: &Value| Ok(Curve { base: uint(&c["base"])?, low: uint(&c["low"])?, high: uint(&c["high"])?, kink: uint(&c["kink"])? });
    let m = comet::Market {
        supply_index: uint(&q["supply_index"])?,
        borrow_index: uint(&q["borrow_index"])?,
        supply_base: uint(&q["supply_principal"])?,
        borrow_base: uint(&q["borrow_principal"])?,
        supply: curve(&q["supply_curve"])?,
        borrow: curve(&q["borrow_curve"])?,
    };
    let after = comet::accrue(&m, count(&q["seconds"])?.into())?;
    Ok(json!({"utilization": text(&comet::rates(&m)?.0), "supply_index": text(&after.supply_index), "borrow_index": text(&after.borrow_index)}))
}
fn comet_quote(q: &Value) -> Result<Value> {
    let a = &q["asset"];
    let zero = U256::ZERO;
    let asset = Asset {
        balance: zero,
        price: Some(uint(&a["price"])?),
        scale: uint(&a["scale"])?,
        borrow_factor: zero,
        liquidate_factor: zero,
        liquidation_factor: uint(&a["liquidation_factor"])?,
    };
    Ok(json!({"collateral": text(&comet::quote(uint(&q["amount"])?, base(&q["base"])?, &asset, uint(&q["storefront_factor"])?)?)}))
}

/// The lowest price that holds, or none. A price that does not fit is no price that holds.
fn first_safe(unsafe_at: impl Fn(U256) -> Result<bool>, lowest: LowestPrice) -> Result<Option<U256>> {
    let fits = |p| match unsafe_at(p) {
        Err(e) if e.code == "u256_overflow" => Ok(false),
        other => other,
    };
    let safe = match liquidation_price(fits, U256::ten_to(77)?, lowest)? {
        Boundary::Already => return Ok(None),
        Boundary::Never if lowest == LowestPrice::Zero => U256::ZERO,
        Boundary::Never => U256::ONE,
        Boundary::At(p) => p.plus(U256::ONE)?,
    };
    Ok(unsafe_at(safe).is_ok().then_some(safe))
}
fn comet_first_safe(q: &Value) -> Result<Value> {
    let a = &q["asset"];
    let asset = Asset {
        balance: uint(&a["balance"])?,
        price: None,
        scale: uint(&a["scale"])?,
        borrow_factor: U256::ZERO,
        liquidate_factor: uint(&a["liquidate_factor"])?,
        liquidation_factor: U256::ZERO,
    };
    let b = Borrower { principal: uint(&q["principal"])?, borrow_index: uint(&q["borrow_index"])?, base: base(&q["base"])?, assets: vec![] };
    if comet::account(&b)?.debt_value.is_zero() {
        return Ok(json!({"outcome": "no_debt", "price": null}));
    }
    let at = |p| Ok(comet::account(&Borrower { assets: vec![Asset { price: Some(p), ..asset }], ..b.clone() })?.liquidatable);
    let price = first_safe(at, LowestPrice::One)?;
    Ok(json!({"outcome": if price.is_some() { "price" } else { "no_price_is_enough" }, "price": price.map(|p| text(&p))}))
}

fn morpho_state(q: &Value) -> Result<(Holding, Market, U256)> {
    let m = Market { borrow_assets: uint(&q["borrow_assets"])?, borrow_shares: uint(&q["borrow_shares"])?, lltv: uint(&q["lltv"])? };
    let p = Holding { shares: uint(&q["shares"])?, collateral: uint(&q["collateral"])? };
    Ok((p, m.accrue(uint(&q["rate"])?, count(&q["seconds"])?.into())?, uint(&q["price"])?))
}
fn morpho_position(q: &Value) -> Result<Value> {
    let (p, m, price) = morpho_state(q)?;
    let h = morpho::position(p, &m, price)?;
    let safe = first_safe(|x| Ok(morpho::position(p, &m, x)?.liquidatable), LowestPrice::Zero)?;
    Ok(
        json!({"borrow_assets": text(&m.borrow_assets), "debt": text(&h.debt), "limit": text(&h.limit), "liquidatable": h.liquidatable, "headroom": text(&h.headroom),
        "borrowable": text(&morpho::borrowable(p, &m, price)?), "first_safe_price": safe.map(|x| text(&x))}),
    )
}
fn morpho_liquidate(q: &Value) -> Result<Value> {
    let (p, m, price) = morpho_state(q)?;
    let seized = uint(&q["seized"])?;
    let none = |outcome: &str| Ok(json!({"outcome": outcome}));
    match morpho::liquidate(p, &m, price, Part::Seize(seized)) {
        Err(e) if e.code == "one_amount_required" => none("inconsistent_input"),
        Err(e) if e.code == "exceeds_position" => none(if seized > p.collateral { "exceeds_collateral" } else { "exceeds_debt" }),
        Err(e) => Err(e),
        Ok(None) => none("healthy"),
        Ok(Some(l)) => Ok(
            json!({"outcome": "liquidated", "incentive": text(&morpho::incentive(m.lltv)?), "repaid_shares": text(&l.repaid_shares), "repaid_assets": text(&l.repaid),
                "collateral_left": text(&l.left.collateral), "shares_left": text(&l.left.shares), "bad_debt_assets": text(&l.bad_debt)}),
        ),
    }
}
fn morpho_price(q: &Value) -> Result<Value> {
    let feed = |f: &Value| {
        let observed = f["status"].as_str().is_none_or(|s| s == "observed");
        Ok(Feed { answer: if observed { Some(uint(&f["answer"])?) } else { None }, decimals: count(&f["decimals"])? })
    };
    let side =
        |s: &Value| Ok(Side { decimals: count(&s["decimals"])?, feeds: many(&s["feeds"], feed)?, vault: Some((uint(&s["sample"])?, uint(&s["assets"])?)) });
    let p = price(&side(&q["base"])?, &side(&q["quote"])?)?;
    Ok(json!({"price": text(&p.price), "exact_price": text(&p.exact)}))
}

fn exposure(q: &Value) -> Result<Value> {
    let holding = |h: &Value| {
        let asset = h["group"].as_str().ok_or(Error::usage("unknown_part"))?;
        if h["value"].is_null() {
            return Err(Error::usage("unknown_part"));
        }
        Ok(Held { holder: "one".into(), asset: asset.into(), value: rat(&h["value"])?, backs: None })
    };
    let look = look_through(&many(&q["holdings"], holding)?, &Wraps::new())?;
    let values: Vec<Rat> = look.by_underlying.values().cloned().collect();
    let Concentration::Estimated { lower, .. } = concentration(&values, &Rat::zero())? else { return Err(Error::usage("nothing_held")) };
    let shares = look.by_underlying.iter().map(|(k, v)| Ok((k.clone(), text(&v.div(&look.total)?)))).collect::<Result<serde_json::Map<_, _>>>()?;
    let largest = values.into_iter().fold(Rat::zero(), Rat::max);
    Ok(
        json!({"total": text(&look.total), "shares": shares, "largest": text(&largest.div(&look.total)?), "hhi": text(&lower), "effective_number": text(&Rat::one().div(&lower)?)}),
    )
}

fn break_even(q: &Value) -> Result<Value> {
    let bid = |b: &Value| Ok(json!({"price": b[0], "size": b[1]}));
    let mut accounts = vec![];
    for (i, p) in q["positions"].as_array().into_iter().flatten().enumerate() {
        accounts.push(json!({"id": i.to_string(), "debt": p["debt"], "collateral": {"x": {"quantity": p["units"], "threshold": p["threshold"]}}}));
    }
    let scenario = json!({"assets": {"x": {"price": q["price"], "oracle": "feed", "bids": many(&q["bids"], bid)?}}, "oracles": {"feed": q["oracle"]}, "accounts": accounts,
        "shock": {"prices": {"x": q["shock"]}, "depth_lost": q["depth_lost"]}, "close_factor": q["close_factor"], "bonus": q["bonus"],
        "liquidations_paused": false, "max_rounds": q["max_rounds"], "min_repay": q["min_repay"]});
    let scenario: Scenario = serde_json::from_value(scenario).map_err(|_| Error::usage("malformed_input"))?;
    let r: Outcome = scenario.run()?;
    let (end, (lower, upper)) = (&r.assets["x"], r.shortfall.ends());
    let left = r.shortfall.left_out();
    Ok(
        json!({"state": if r.state == "not_converged" { "not_converged" } else { "settled" }, "units_sold": text(&end.sold), "debt_repaid": text(&r.debt.repaid),
        "debt_left": text(&r.debt.remaining), "oracle_price": text(&end.oracle_price), "depth_left": text(&end.depth_left),
        "joint_sale_shortfall": text(&r.stuck.joint_sale_shortfall),
        "shortfall": {"value": r.shortfall.value().map(text), "lower": text(lower), "upper": text(upper), "left_out": {"accounts": left.accounts, "debt": text(&left.debt)}}}),
    )
}

fn typed<T: serde::de::DeserializeOwned>(v: Value) -> Result<T> {
    serde_json::from_value(v).map_err(|e| Error::usage("malformed_input").with(e.to_string()))
}
fn json_of(v: &impl serde::Serialize) -> Result<Value> {
    serde_json::to_value(v).map_err(|e| Error::usage("result_not_json").with(e.to_string()))
}
fn seizure(q: &Value) -> Result<Value> {
    json_of(&dsi_finance::seizure::seizure(&typed(q.clone())?)?)
}
fn leverage(q: &Value) -> Result<Value> {
    json_of(&measures::leverage(&rat(&q["collateral_value"])?, &rat(&q["debt_value"])?, &rat(&q["ltv"])?)?)
}
fn fall_to_liquidation(q: &Value) -> Result<Value> {
    let legs: Vec<measures::Leg> = typed(q["legs"].clone())?;
    json_of(&measures::liquidation_price(&legs, &rat(&q["debt_value"])?)?)
}
fn forced_selling(q: &Value) -> Result<Value> {
    let mut scenario = q.clone();
    scenario["bids"] = many(&q["bids"], |b| Ok(json!({"price": b[0], "size": b[1]})))?.into();
    // The reference says `market` for a feed that this engine calls live.
    scenario["oracle"] = if q["oracle"] == "market" {
        "live".into()
    } else if q["oracle"] == "live" {
        Value::Null
    } else {
        q["oracle"].clone()
    };
    json_of(&dsi_risk::forced_selling::forced_selling(&typed(scenario)?)?)
}

/// Codes that mean: the input is valid, but it gives no number.
const NO_NUMBER: [&str; 7] = ["unsupported_release", "u256_overflow", "missing_price", "quote_is_zero", "scale_below_one", "unknown_part", "nothing_held"];

/// The line `dsi.finance-result/1` for one line `dsi.finance-case/1`.
///
/// # Errors
/// On a case that was changed after its digest was made, and on an unknown family.
pub fn answer(case: &Value) -> Result<Value> {
    let (q, family) = (&case["input"], case["family"].as_str().unwrap_or_default());
    if case["schema"] != "dsi.finance-case/1" || digest(q)? != case["input_digest"] {
        return Err(Error::usage("case_changed"));
    }
    let mut out = json!({"schema": "dsi.finance-result/1", "id": case["id"], "input_digest": case["input_digest"]});
    let engine = match family {
        "aave.account" => aave,
        "aave.seizure" => seizure,
        "comet.account" => comet_account,
        "comet.accrue" => comet_accrue,
        "comet.first_safe_price" => comet_first_safe,
        "comet.quote" => comet_quote,
        "morpho.position" => morpho_position,
        "morpho.liquidate" => morpho_liquidate,
        "morpho.oracle_price" => morpho_price,
        "measure.exposure" => exposure,
        "measure.leverage" => leverage,
        "measure.liquidation_price" => fall_to_liquidation,
        "stress.cascade" => forced_selling,
        "stress.break_even_cascade" => break_even,
        _ => return Err(Error::usage("unknown_family")),
    };
    out["output"] = match engine(q) {
        Ok(value) => json!({"status": "ok", "value": value}),
        Err(e) => json!({"status": if NO_NUMBER.contains(&e.code) { "unknown" } else { "refused" }, "reason": e.code}),
    };
    Ok(out)
}
