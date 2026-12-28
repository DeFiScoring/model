//! Accounts of lending protocols: `dsi-finance`.
use super::{Context, Outcome, input, whole};
use dsi_finance::aave_rates;
use dsi_finance::boundary::{Boundary, LowestPrice, liquidation_price};
use dsi_finance::comet::{self, Asset, Base, Borrower, Curve};
use dsi_finance::interest;
use dsi_finance::morpho::{self, Holding, Market, Part};
use dsi_finance::morpho_oracle::{self, Feed};
use dsi_finance::position::reconstruct;
use dsi_finance::release::aave;
use dsi_finance::seizure;
use dsi_finance::u256::U256;
use dsi_replay::{Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Accounts {
    release: String,
    snapshot: Value,
}
/// The fields of a snapshot. The engine ignores any other one, and a caller who states an efficiency mode has to hear that it
/// does not count.
const SNAPSHOT: [&str; 5] = ["schema", "as_of", "base_currency", "max_price_age_seconds", "accounts"];
const LEG: [&str; 10] =
    ["leg_id", "asset", "side", "decimals", "scaled_balance", "index_ray", "price", "liquidation_threshold_bps", "ltv_bps", "enabled_as_collateral"];
const PRICE: [&str; 6] = ["status", "value", "observed_at", "known_at", "source_id", "reason"];
fn only(v: &Value, known: &[&str]) -> Result<()> {
    let ok = v.as_object().is_some_and(|m| m.keys().all(|k| known.contains(&k.as_str())));
    if ok { Ok(()) } else { Err(Error::usage("input_malformed")) }
}
fn no_unknown_field(snapshot: &Value) -> Result<()> {
    only(snapshot, &SNAPSHOT)?;
    only(&snapshot["base_currency"], &["symbol", "decimals"])?;
    for a in snapshot["accounts"].as_array().into_iter().flatten() {
        only(a, &["account_id", "legs"])?;
        for l in a["legs"].as_array().into_iter().flatten() {
            only(l, &LEG)?;
            if !l["price"].is_null() {
                only(&l["price"], &PRICE)?;
            }
        }
    }
    Ok(())
}
pub(crate) fn aave_accounts(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Accounts = input(v)?;
    no_unknown_field(&q.snapshot)?;
    if q.snapshot["as_of"] != c.as_of.as_str() {
        return Err(Error::usage("snapshot_of_another_time"));
    }
    let r = reconstruct(&q.snapshot, &q.release)?;
    let out = r.to_value();
    Ok(match r.accounts.iter().all(|a| a.determined) {
        true => Outcome::Calculated(out),
        false => Outcome::Partial(out, "price_not_usable"),
    })
}

pub(crate) fn aave_seizure(_: &Context, v: &Value) -> Result<Outcome> {
    whole(&seizure::seizure(&input(v)?)?)
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
struct Unit {
    price: U256,
    scale: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Collateral {
    balance: U256,
    price: U256,
    scale: U256,
    borrow_factor: U256,
    liquidate_factor: U256,
    liquidation_factor: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Account {
    principal: U256,
    borrow_index: U256,
    base: Unit,
    assets: Vec<Collateral>,
}
const fn base(u: Unit) -> Base {
    Base { price: u.price, scale: u.scale }
}
pub(crate) fn comet_account(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Account = input(v)?;
    let assets = q.assets.iter().map(|a| Asset {
        balance: a.balance,
        price: Some(a.price),
        scale: a.scale,
        borrow_factor: a.borrow_factor,
        liquidate_factor: a.liquidate_factor,
        liquidation_factor: a.liquidation_factor,
    });
    let b = Borrower { principal: q.principal, borrow_index: q.borrow_index, base: base(q.base), assets: assets.collect() };
    let a = comet::account(&b)?;
    let absorb = comet::absorb(&b)?.map(|x| json!({ "credit_value": x.credit, "supplied": x.supplied, "shortfall": x.shortfall }));
    Ok(Outcome::Calculated(json!({
        "debt": a.debt, "debt_value": a.debt_value, "collateral_value": a.collateral, "borrow_limit": a.borrowing, "liquidation_limit": a.liquidation,
        "liquidatable": a.liquidatable, "capacity": a.capacity, "absorb": absorb,
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rates {
    base: U256,
    low: U256,
    high: U256,
    kink: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Accrual {
    supply_index: U256,
    borrow_index: U256,
    supply_principal: U256,
    borrow_principal: U256,
    supply_curve: Rates,
    borrow_curve: Rates,
    seconds: u32,
}
const fn curve(r: &Rates) -> Curve {
    Curve { base: r.base, low: r.low, high: r.high, kink: r.kink }
}
pub(crate) fn comet_accrue(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Accrual = input(v)?;
    let m = comet::Market {
        supply_index: q.supply_index,
        borrow_index: q.borrow_index,
        supply_base: q.supply_principal,
        borrow_base: q.borrow_principal,
        supply: curve(&q.supply_curve),
        borrow: curve(&q.borrow_curve),
    };
    let after = comet::accrue(&m, q.seconds.into())?;
    Ok(Outcome::Calculated(json!({ "utilization": comet::rates(&m)?.0, "supply_index": after.supply_index, "borrow_index": after.borrow_index })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Utilized {
    supply_index: U256,
    borrow_index: U256,
    supply_principal: U256,
    borrow_principal: U256,
    supply_curve: Rates,
    borrow_curve: Rates,
}
pub(crate) fn comet_rates(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Utilized = input(v)?;
    let (utilization, supply, borrow) = comet::rates(&comet::Market {
        supply_index: q.supply_index,
        borrow_index: q.borrow_index,
        supply_base: q.supply_principal,
        borrow_base: q.borrow_principal,
        supply: curve(&q.supply_curve),
        borrow: curve(&q.borrow_curve),
    })?;
    Ok(Outcome::Calculated(json!({ "utilization": utilization, "supply_rate": supply, "borrow_rate": borrow })))
}

pub(crate) fn aave_rates(_: &Context, v: &Value) -> Result<Outcome> {
    whole(&aave_rates::rates(&input(v)?)?)
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Growth {
    release: String,
    annual_rate: U256,
    seconds: u64,
}
pub(crate) fn aave_interest(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Growth = input(v)?;
    let how = aave(&q.release)?.compounding;
    Ok(Outcome::Calculated(json!({ "linear": interest::linear(q.annual_rate, q.seconds)?, "compound": interest::compound(q.annual_rate, q.seconds, how)? })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ForSale {
    price: U256,
    scale: U256,
    liquidation_factor: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Quote {
    asset: ForSale,
    base: Unit,
    storefront_factor: U256,
    amount: U256,
}
pub(crate) fn comet_quote(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Quote = input(v)?;
    let asset = Asset {
        balance: U256::ZERO,
        price: Some(q.asset.price),
        scale: q.asset.scale,
        borrow_factor: U256::ZERO,
        liquidate_factor: U256::ZERO,
        liquidation_factor: q.asset.liquidation_factor,
    };
    Ok(Outcome::Calculated(json!({ "collateral": comet::quote(q.amount, base(q.base), &asset, q.storefront_factor)? })))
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
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OneAsset {
    balance: U256,
    scale: U256,
    liquidate_factor: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SafePrice {
    principal: U256,
    borrow_index: U256,
    base: Unit,
    asset: OneAsset,
}
pub(crate) fn comet_first_safe_price(_: &Context, v: &Value) -> Result<Outcome> {
    let q: SafePrice = input(v)?;
    let asset = Asset {
        balance: q.asset.balance,
        price: None,
        scale: q.asset.scale,
        borrow_factor: U256::ZERO,
        liquidate_factor: q.asset.liquidate_factor,
        liquidation_factor: U256::ZERO,
    };
    let b = Borrower { principal: q.principal, borrow_index: q.borrow_index, base: base(q.base), assets: vec![] };
    if comet::account(&b)?.debt_value.is_zero() {
        return Ok(Outcome::Calculated(json!({ "outcome": "no_debt", "price": null })));
    }
    let at = |p| Ok(comet::account(&Borrower { assets: vec![Asset { price: Some(p), ..asset }], ..b.clone() })?.liquidatable);
    let price = first_safe(at, LowestPrice::One)?;
    Ok(Outcome::Calculated(json!({ "outcome": if price.is_some() { "price" } else { "no_price_is_enough" }, "price": price })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MorphoState {
    borrow_assets: U256,
    borrow_shares: U256,
    lltv: U256,
    shares: U256,
    collateral: U256,
    rate: U256,
    seconds: u32,
    price: U256,
    /// Only for a liquidation.
    seized: Option<U256>,
}
impl MorphoState {
    fn now(&self) -> Result<(Holding, Market)> {
        let m = Market { borrow_assets: self.borrow_assets, borrow_shares: self.borrow_shares, lltv: self.lltv };
        Ok((Holding { shares: self.shares, collateral: self.collateral }, m.accrue(self.rate, self.seconds.into())?))
    }
}
pub(crate) fn morpho_position(_: &Context, v: &Value) -> Result<Outcome> {
    let q: MorphoState = input(v)?;
    if q.seized.is_some() {
        return Err(Error::usage("input_malformed"));
    }
    let (p, m) = q.now()?;
    let h = morpho::position(p, &m, q.price)?;
    let safe = first_safe(|x| Ok(morpho::position(p, &m, x)?.liquidatable), LowestPrice::Zero)?;
    Ok(Outcome::Calculated(json!({
        "borrow_assets": m.borrow_assets, "debt": h.debt, "limit": h.limit, "liquidatable": h.liquidatable, "headroom": h.headroom,
        "borrowable": morpho::borrowable(p, &m, q.price)?, "first_safe_price": safe,
    })))
}
pub(crate) fn morpho_liquidate(_: &Context, v: &Value) -> Result<Outcome> {
    let q: MorphoState = input(v)?;
    let seized = q.seized.ok_or(Error::usage("input_malformed"))?;
    let (p, m) = q.now()?;
    let none = |outcome: &str| Ok(Outcome::Calculated(json!({ "outcome": outcome })));
    match morpho::liquidate(p, &m, q.price, Part::Seize(seized)) {
        Err(e) if e.code == "one_amount_required" => none("inconsistent_input"),
        Err(e) if e.code == "exceeds_position" => none(if seized > p.collateral { "exceeds_collateral" } else { "exceeds_debt" }),
        Err(e) => Err(e),
        Ok(None) => none("healthy"),
        Ok(Some(l)) => Ok(Outcome::Calculated(json!({
            "outcome": "liquidated", "incentive": morpho::incentive(m.lltv)?, "repaid_shares": l.repaid_shares, "repaid_assets": l.repaid,
            "collateral_left": l.left.collateral, "shares_left": l.left.shares, "bad_debt_assets": l.bad_debt,
        }))),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Answer {
    decimals: u32,
    /// `null` when nobody read it.
    #[serde(deserialize_with = "Option::deserialize")]
    answer: Option<U256>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Side {
    decimals: u32,
    feeds: Vec<Answer>,
    sample: U256,
    assets: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Sides {
    base: Side,
    quote: Side,
}
pub(crate) fn morpho_oracle_price(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Sides = input(v)?;
    let side = |s: &Side| morpho_oracle::Side {
        decimals: s.decimals,
        feeds: s.feeds.iter().map(|f| Feed { answer: f.answer, decimals: f.decimals }).collect(),
        vault: Some((s.sample, s.assets)),
    };
    let p = morpho_oracle::price(&side(&q.base), &side(&q.quote))?;
    Ok(Outcome::Calculated(json!({ "price": p.price, "exact_price": p.exact })))
}
