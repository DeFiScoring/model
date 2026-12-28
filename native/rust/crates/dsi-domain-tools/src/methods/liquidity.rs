//! What a market or a queue can really pay out, and what a bridge holds: `dsi-risk`.
use super::{Context, Outcome, input, json, part_if, whole};
use dsi_finance::u256::U256;
use dsi_replay::rational::Rat;
use dsi_replay::{Error, Result};
use dsi_risk::liquidity::{self, Level};
use dsi_risk::mechanics::bridge::{self, Event};
use dsi_risk::mechanics::{amm, range, stable_pool, withdrawal};
use serde::Deserialize;
use serde_json::{Value, json as object};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Book {
    levels: Vec<Level>,
    quantity: Rat,
    reference: Rat,
    limit: Rat,
}
pub(crate) fn depth(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Book = input(v)?;
    let out = liquidity::executable(&q.levels, &q.quantity, &q.reference, &q.limit)?;
    if out.state == "no_depth_recorded" { Ok(Outcome::Abstained("no_depth_recorded")) } else { part_if(out.state == "partial", "book_exhausted", &out) }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Swap {
    amount_in: U256,
    reserve_in: U256,
    reserve_out: U256,
}
pub(crate) fn constant_product(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Swap = input(v)?;
    let out = amm::amount_out(q.amount_in, q.reserve_in, q.reserve_out)?;
    let ppm = amm::slippage_ppm(q.amount_in, q.reserve_in, q.reserve_out)?;
    Ok(Outcome::Calculated(object!({ "amount_out": out, "slippage_ppm": ppm.to_string() })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Queue {
    requests: Vec<withdrawal::Request>,
    max_rate: U256,
    budget: U256,
    not_after: i64,
}
pub(crate) fn withdrawal_queue(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Queue = input(v)?;
    whole(&withdrawal::finalize(&q.requests, q.max_rate, q.budget, q.not_after)?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Tape {
    events: Vec<Event>,
}
pub(crate) fn bridge(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Tape = input(v)?;
    let ledger = bridge::reconcile(&q.events)?;
    let faulty = !ledger.faults.is_empty();
    let out = json(&ledger)?;
    Ok(if faulty { Outcome::Partial(out, "messages_contradict") } else { Outcome::Calculated(out) })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    amount_out: U256,
    reserve_in: U256,
    reserve_out: U256,
}
pub(crate) fn exact_output(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Wanted = input(v)?;
    Ok(Outcome::Calculated(object!({ "amount_in": amm::amount_in(q.amount_out, q.reserve_in, q.reserve_out)? })))
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
struct Reserves {
    a: U256,
    b: U256,
    supply: U256,
}
#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "snake_case")]
enum Move {
    Deposit { a: U256, b: U256 },
    Withdraw { shares: U256 },
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Provision {
    pool: Reserves,
    step: Move,
}
pub(crate) fn pool_shares(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Provision = input(v)?;
    let pool = amm::Pool { a: q.pool.a, b: q.pool.b, supply: q.pool.supply };
    let (shares, a, b, next) = match q.step {
        Move::Deposit { a, b } => {
            let (shares, next) = amm::mint(pool, a, b)?;
            (shares, a, b, next)
        }
        Move::Withdraw { shares } => {
            let (a, b, next) = amm::burn(pool, shares)?;
            (shares, a, b, next)
        }
    };
    Ok(Outcome::Calculated(object!({ "shares": shares, "a": a, "b": b, "next": next })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StableSwap {
    pool: stable_pool::Pool,
    from: usize,
    to: usize,
    amount_in: U256,
    fee: U256,
    admin_fee: U256,
}
pub(crate) fn stable_swap(_: &Context, v: &Value) -> Result<Outcome> {
    let q: StableSwap = input(v)?;
    let s = stable_pool::swap(&q.pool, q.from, q.to, q.amount_in, stable_pool::Fees { fee: q.fee, admin: q.admin_fee })?;
    Ok(Outcome::Calculated(object!({
        "amount_out": s.out, "admin_fee": s.admin, "next": s.pool,
        "invariant_before": stable_pool::invariant(&q.pool)?, "invariant_after": stable_pool::invariant(&s.pool)?,
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct InRange {
    range: range::Range,
    sqrt_price: U256,
}
pub(crate) fn range_position(_: &Context, v: &Value) -> Result<Outcome> {
    let q: InRange = input(v)?;
    whole(&range::holdings(&q.range, q.sqrt_price)?)
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
struct Two {
    a: U256,
    b: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Provided {
    first: Two,
    now: Two,
    /// Raw units of `b` for one raw unit of `a`.
    price: Rat,
}
pub(crate) fn against_holding(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Provided = input(v)?;
    if q.price.is_negative() {
        return Err(Error::usage("negative_value"));
    }
    let change = amm::against_holding((q.first.a, q.first.b), (q.now.a, q.now.b), &q.price)?;
    Ok(Outcome::Calculated(object!({ "change": change })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Valued {
    reserves: Two,
    prices: Two,
}
pub(crate) fn reserve_value(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Valued = input(v)?;
    let r = amm::reserve_value(q.reserves.a, q.reserves.b, q.prices.a, q.prices.b)?;
    Ok(Outcome::Calculated(object!({ "spot": r.spot.to_string(), "fair": r.fair.to_string() })))
}
