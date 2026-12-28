//! Shocks on a stated system: `dsi-risk`. Each one is a scenario and carries no probability.
use super::{Context, Outcome, input, json, part_if, unless_abstained, whole};
use dsi_finance::u256::U256;
use dsi_replay::Result;
use dsi_replay::rational::Rat;
use dsi_risk::mechanics::stablecoin::{self, Issuer, PegModule, Reserve};
use dsi_risk::{cascade, contagion, forced_selling as forced};
use serde::Deserialize;
use serde_json::{Value, json as object};

pub(crate) fn liquidation_cascade(_: &Context, v: &Value) -> Result<Outcome> {
    let out = cascade::cascade(v)?;
    Ok(match (out["state"] == "not_converged", out["shortfall"]["value"].is_null()) {
        (true, _) => Outcome::Partial(out, "not_converged"),
        (false, true) => Outcome::Partial(out, "shortfall_is_a_range"),
        (false, false) => Outcome::Calculated(out),
    })
}
pub(crate) fn forced_selling(_: &Context, v: &Value) -> Result<Outcome> {
    let out = forced::forced_selling(&input(v)?)?;
    let (settled, status) = (out.status == "settled", out.status);
    let out = json(&out)?;
    Ok(if settled { Outcome::Calculated(out) } else { Outcome::Partial(out, status) })
}
pub(crate) fn clearing(_: &Context, v: &Value) -> Result<Outcome> {
    Ok(unless_abstained(contagion::clear(v)?, "no_single_clearing"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Redemptions {
    issuer: Issuer,
    demand: Rat,
}
pub(crate) fn redemption_run(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Redemptions = input(v)?;
    whole(&stablecoin::redemption_run(&q.issuer, &q.demand)?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reserves {
    reserves: Vec<Reserve>,
    liabilities: Rat,
}
pub(crate) fn stablecoin_backing(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Reserves = input(v)?;
    let out = stablecoin::backing(&q.reserves, &q.liabilities)?;
    part_if(!out.unverified.is_empty(), "reserves_not_verified", &out)
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Way {
    Sell,
    Buy,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Module {
    decimals: u32,
    fee_in: U256,
    fee_out: U256,
    reserve: U256,
    side: Way,
    units: U256,
}
pub(crate) fn peg_module(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Module = input(v)?;
    let m = PegModule::new(q.decimals, q.fee_in, q.fee_out, q.reserve)?;
    let swap = match q.side {
        Way::Sell => m.sell(q.units)?,
        Way::Buy => m.buy(q.units)?,
    };
    Ok(Outcome::Calculated(object!({ "coins": swap.coins, "fee": swap.fee, "reserve": swap.reserve })))
}
