//! What a portfolio finally rests on: `dsi-risk`.
use super::{Context, Outcome, input, json, part_if, stated, whole};
use crate::service::MAX_ANSWER_BYTES;
use dsi_finance::u256::U256;
use dsi_replay::rational::Rat;
use dsi_replay::{Error, Result};
use dsi_risk::exposure::{self, Claim, Concentration, Holding, Reliance, Wraps};
use dsi_risk::measures::{self, Leg};
use dsi_risk::mechanics::dependency::{self, Link};
use dsi_risk::mechanics::portfolio::{self, Amount, Position};
use serde::Deserialize;
use serde_json::{Value, json as object};
use std::collections::{BTreeMap, HashSet};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Holdings {
    holdings: Vec<Holding>,
    wraps: Wraps,
}
/// Every name can come back once for each thing that it rests on, so a small question could fill the memory.
fn bounded<'a>(names: impl Iterator<Item = &'a str>, things: usize) -> Result<()> {
    let bytes: usize = names.collect::<HashSet<_>>().into_iter().map(|n| n.len() + 3).sum();
    if bytes.saturating_mul(things) > MAX_ANSWER_BYTES { Err(Error::usage("too_many_combinations")) } else { Ok(()) }
}
pub(crate) fn look_through(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Holdings = input(v)?;
    v["holdings"].as_array().into_iter().flatten().try_for_each(|h| stated(h, &["backs"]))?;
    let behind: HashSet<&str> = q.wraps.values().flatten().map(|b| b.underlying.as_str()).collect();
    bounded(q.holdings.iter().map(|h| h.holder.as_str()), behind.len())?;
    let out = exposure::look_through(&q.holdings, &q.wraps)?;
    part_if(out.by_underlying.keys().any(|k| k.starts_with("unresolved:")), "backing_not_explained", &out)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Claims {
    claims: Vec<Claim>,
    backing: BTreeMap<String, Rat>,
}
pub(crate) fn reuse(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Claims = input(v)?;
    let all = exposure::reuse(&q.claims, &q.backing);
    let unknown = all.iter().any(|r| r.state == "backing_unknown");
    let out = object!({ "pools": json(&all)? });
    Ok(if unknown { Outcome::Partial(out, "backing_unknown") } else { Outcome::Calculated(out) })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reliances {
    exposures: Vec<Reliance>,
    upstreams: BTreeMap<String, String>,
}
pub(crate) fn common_oracle(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Reliances = input(v)?;
    let all = exposure::common_oracle(&q.exposures, &q.upstreams)?;
    let unknown = all.iter().any(|g| !g.independence_known);
    let out = object!({ "groups": json(&all)? });
    Ok(if unknown { Outcome::Partial(out, "upstream_unknown") } else { Outcome::Calculated(out) })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Shares {
    values: Vec<Rat>,
    unattributed: Rat,
}
pub(crate) fn concentration(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Shares = input(v)?;
    match exposure::concentration(&q.values, &q.unattributed)? {
        Concentration::Abstained { .. } => Ok(Outcome::Abstained("nothing_held")),
        c => part_if(q.unattributed.is_positive(), "owners_not_known", &c),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Graph {
    holdings: Vec<dependency::Holding>,
    links: Vec<Link>,
    incomplete: Vec<String>,
}
pub(crate) fn dependency(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Graph = input(v)?;
    let reached: HashSet<&str> = q.links.iter().map(|l| l.to.as_str()).collect();
    bounded(q.holdings.iter().map(|h| h.id.as_str()), reached.len())?;
    let out = json(&dependency::dependency_exposure(&q.holdings, &q.links, &q.incomplete)?)?;
    Ok(if q.incomplete.is_empty() { Outcome::Calculated(out) } else { Outcome::Partial(out, "dependencies_not_fully_known") })
}

/// The engine ignores fields that it does not know, and a caller should hear of them.
#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
struct Priced {
    units: U256,
    decimals: u32,
    price: U256,
    price_decimals: u32,
}
impl From<Priced> for Amount {
    fn from(x: Priced) -> Self {
        Self { units: x.units, decimals: x.decimals, price: x.price, price_decimals: x.price_decimals }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Loan {
    collateral: Vec<Priced>,
    debts: Vec<Priced>,
}
fn amounts(xs: &[Priced]) -> Vec<Amount> {
    xs.iter().map(|x| (*x).into()).collect()
}
pub(crate) fn loan_to_value(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Loan = input(v)?;
    whole(&portfolio::loan_to_value(&amounts(&q.collateral), &amounts(&q.debts))?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Counted {
    amount: Priced,
    factor: Rat,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Capacity {
    collateral: Vec<Counted>,
    debts: Vec<Priced>,
    asset: Priced,
}
pub(crate) fn borrow_capacity(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Capacity = input(v)?;
    let collateral: Vec<(Amount, Rat)> = q.collateral.into_iter().map(|c| (c.amount.into(), c.factor)).collect();
    let units = portfolio::borrow_capacity(&collateral, &amounts(&q.debts), &q.asset.into())?;
    Ok(Outcome::Calculated(object!({ "units": units.to_string() })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Factors {
    positions: Vec<Position>,
    shocks: BTreeMap<String, Rat>,
}
pub(crate) fn factor_loss(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Factors = input(v)?;
    whole(&portfolio::factor_loss(&q.positions, &q.shocks)?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Borrowed {
    collateral_value: Rat,
    debt_value: Rat,
    ltv: Rat,
}
pub(crate) fn leverage(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Borrowed = input(v)?;
    whole(&measures::leverage(&q.collateral_value, &q.debt_value, &q.ltv)?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Limit {
    legs: Vec<Leg>,
    debt_value: Rat,
}
pub(crate) fn liquidation_price(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Limit = input(v)?;
    whole(&measures::liquidation_price(&q.legs, &q.debt_value)?)
}

pub(crate) fn recursive_borrowing(_: &Context, v: &Value) -> Result<Outcome> {
    whole(&measures::recursive(&input(v)?)?)
}
