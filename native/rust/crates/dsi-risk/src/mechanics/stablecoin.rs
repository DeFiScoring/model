//! Stablecoins: a peg module with fees, and what a set of reserves can cover.
use super::{need, positive};
use crate::{Result, U256, one_or_less};
use dsi_finance::u256::{WAD, down};
use dsi_replay::rational::Rat;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

/// A module that swaps a reserve token at a fixed price of one. See the method `peg-module`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PegModule {
    scale: U256,
    fee_in: U256,
    fee_out: U256,
    reserve: U256,
}
/// One swap in a peg module.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct PegSwap {
    /// Stablecoin that is paid out, or that it costs, with 18 decimals.
    pub coins: U256,
    /// The fee in it.
    pub fee: U256,
    /// Raw units of the reserve after it.
    pub reserve: U256,
}
impl PegModule {
    /// Fees are fractions of 1e18.
    ///
    /// # Errors
    /// When the reserve has more than 18 decimals, or a fee is above everything.
    pub fn new(decimals: u32, fee_in: U256, fee_out: U256, reserve: U256) -> Result<Self> {
        need(decimals <= 18, "bad_decimals")?;
        need(fee_in <= WAD && fee_out <= WAD, "bad_fee")?;
        Ok(Self { scale: U256::ten_to(18 - decimals)?, fee_in, fee_out, reserve })
    }
    fn priced(&self, units: U256, fee: U256) -> Result<(U256, U256)> {
        positive(&[units])?;
        let x = units.times(self.scale)?;
        Ok((x, down(x, fee, WAD)?))
    }
    /// Reserve units in, stablecoin out.
    ///
    /// # Errors
    /// When the amount is zero.
    pub fn sell(&self, units: U256) -> Result<PegSwap> {
        let (x, fee) = self.priced(units, self.fee_in)?;
        Ok(PegSwap { coins: x.minus(fee)?, fee, reserve: self.reserve.plus(units)? })
    }
    /// Stablecoin in, reserve units out.
    ///
    /// # Errors
    /// When the amount is zero, or the reserve does not hold it.
    pub fn buy(&self, units: U256) -> Result<PegSwap> {
        let (x, fee) = self.priced(units, self.fee_out)?;
        need(units <= self.reserve, "reserve_exhausted")?;
        Ok(PegSwap { coins: x.plus(fee)?, fee, reserve: self.reserve.minus(units)? })
    }
}

/// One reserve behind a stablecoin.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reserve {
    /// Its name.
    pub id: String,
    /// Its value.
    pub value: Rat,
    /// The fraction that is not counted.
    pub haircut: Rat,
    /// Whether somebody checked that it exists.
    pub verified: bool,
    /// Whether it can be paid at once.
    pub liquid: bool,
}
/// A ratio that can be known only as a range.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Bounds {
    /// Without the reserves that are not verified.
    pub lower: Rat,
    /// With them.
    pub upper: Rat,
    /// Whether every reserve is verified.
    pub exact: bool,
}
/// What reserves cover.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Backing {
    /// Reserves over liabilities.
    pub ratio: Bounds,
    /// `covered`, `short` or `unknown`.
    pub state: &'static str,
    /// Verified value that can be paid at once.
    pub liquid: Rat,
    /// Reserves that nobody checked.
    pub unverified: Vec<String>,
}
/// Compares reserves with liabilities. An unverified reserve can be worth anything between nothing and its claim.
///
/// # Errors
/// Without liabilities, or when a reserve is malformed or listed twice.
pub fn backing(reserves: &[Reserve], liabilities: &Rat) -> Result<Backing> {
    need(liabilities.is_positive(), "liabilities_required")?;
    need(reserves.iter().map(|r| &r.id).collect::<HashSet<_>>().len() == reserves.len(), "reserve_listed_twice")?;
    let (mut low, mut high, mut liquid, mut unverified) = (Rat::zero(), Rat::zero(), Rat::zero(), vec![]);
    for r in reserves {
        need(!r.value.is_negative() && one_or_less(&r.haircut), "bad_reserve")?;
        let net = &r.value * (Rat::one() - &r.haircut);
        high = high + &net;
        if !r.verified {
            unverified.push(r.id.clone());
            continue;
        }
        low = low + &net;
        if r.liquid {
            liquid = liquid + &net;
        }
    }
    let state = if low >= *liabilities {
        "covered"
    } else if high < *liabilities {
        "short"
    } else {
        "unknown"
    };
    let ratio = Bounds { lower: low.div(liabilities)?, upper: high.div(liabilities)?, exact: unverified.is_empty() };
    Ok(Backing { ratio, state, liquid, unverified })
}

/// An issuer in a run.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Issuer {
    /// Coins that exist.
    pub supply: Rat,
    /// Reserves that can be paid at once.
    pub liquid: Rat,
    /// Reserves that have to be sold.
    pub illiquid: Rat,
    /// The fraction that is lost on selling them.
    pub fire_discount: Rat,
}
/// What is left after a run.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Run {
    /// Coins that were redeemed.
    pub paid: Rat,
    /// Coins that could not be redeemed.
    pub unpaid: Rat,
    /// What the forced sales cost.
    pub sale_loss: Rat,
    /// Reserves that are left.
    pub assets_left: Rat,
    /// Reserves for each coin that stays. `None` when no coin stays.
    pub backing_of_the_rest: Option<Rat>,
}
/// Redemptions at par, first come first served, until liquid reserves run out.
/// Then illiquid reserves are sold at a discount. The loss falls on those who stay.
///
/// # Errors
/// When a number is negative, or more is demanded than exists.
pub fn redemption_run(x: &Issuer, demand: &Rat) -> Result<Run> {
    let sound = !x.liquid.is_negative() && !x.illiquid.is_negative() && one_or_less(&x.fire_discount);
    need(sound && x.supply.is_positive() && !demand.is_negative() && *demand <= x.supply, "bad_run")?;
    let cash = demand.clone().min(x.liquid.clone());
    let price = Rat::one() - &x.fire_discount;
    let raised = (demand - &cash).min(&x.illiquid * &price);
    let sold = raised.div(&price).unwrap_or(Rat::zero()); // at a price of zero nothing is sold
    let paid = &cash + &raised;
    let stay = &x.supply - &paid;
    let left = (&x.liquid - &cash) + (&x.illiquid - &sold);
    Ok(Run { unpaid: demand - &paid, sale_loss: &sold - &raised, backing_of_the_rest: left.div(&stay).ok(), assets_left: left, paid })
}
