//! What a market or a queue can really pay out, and what a bridge holds: `dsi-risk`.
use super::{Context, Outcome, input, json, whole};
use dsi_finance::u256::U256;
use dsi_replay::Result;
use dsi_replay::rational::Rat;
use dsi_risk::liquidity::{self, Level};
use dsi_risk::mechanics::bridge::{self, Event};
use dsi_risk::mechanics::{amm, withdrawal};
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
    if out.state == "no_depth_recorded" { Ok(Outcome::Abstained("no_depth_recorded")) } else { whole(&out) }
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
