//! What one liquidation call on Aave v3.3 to v3.7 repays and seizes.
//!
//! The rules are in the v3.3 release notes. At most half of the whole debt is repaid, unless the health factor is at or below
//! 0.95, or the collateral or the debt of this pair is worth less than 2000 units of the base currency. What is left on both
//! sides afterwards has to be worth 1000, or nothing may be left on one of them. Percentages are rounded half up and amounts down.
//! The arithmetic is written from these rules, and no contract code is copied.
//!
//! From v3.5, the debt value and the debt paid for by all collateral round up. In v3.7, the gross collateral
//! and its pre-bonus portion also round down, and the protocol's fee rounds up. Its dust and close-factor
//! constants are expressed in eight-decimal base units.
//!
//! The amounts are those of the call. A token then stores them as shares and can round once more, by the last unit. When the
//! last collateral of a borrower goes, the contract also writes off the debt that is left.
use crate::release::aave;
use crate::u256::{
    BPS,
    Direction::{self, Ceil, Floor, HalfUp},
    U256, WAD, mul_div,
};
use dsi_replay::{Error, Result};
use serde::{Deserialize, Serialize};

/// Name of the calculation.
pub const METHOD: &str = "aave-seizure/2";
/// The releases whose rule is known.
pub const RELEASES: [&str; 5] = ["aave-v3.3", "aave-v3.4", "aave-v3.5", "aave-v3.6", "aave-v3.7"];

const HALF: U256 = U256::new(5_000);
/// Below this value of one side, everything may be repaid. In whole units of the base currency.
const SMALL: u128 = 2_000;
/// More than any token has.
const MAX_DECIMALS: u32 = 36;
/// A bonus of 100 percent.
const MOST_BONUS: U256 = U256::new(20_000);
/// What has to be left when something is left.
const DUST: u128 = 1_000;

/// The reserve that is seized, as the contract sees it.
#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Collateral {
    /// Balance of the borrower in raw units.
    pub balance: U256,
    /// Decimals of the token.
    pub decimals: u32,
    /// Price in raw units of the base currency. `None` when it was not read.
    #[serde(deserialize_with = "Option::deserialize")]
    pub price: Option<U256>,
    /// What the liquidator gets, in basis points. 10500 is a bonus of 5 percent.
    pub bonus_bps: u32,
    /// The part of the bonus that the protocol keeps.
    pub protocol_fee_bps: u32,
}
/// The reserve that is repaid.
#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Debt {
    /// Debt of the borrower in raw units.
    pub balance: U256,
    /// Decimals of the token.
    pub decimals: u32,
    /// Price in raw units of the base currency. `None` when it was not read.
    #[serde(deserialize_with = "Option::deserialize")]
    pub price: Option<U256>,
}
/// One call.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Call {
    /// The release of the contract.
    pub release: String,
    /// Decimals of the base currency.
    pub base_decimals: u32,
    /// What is seized.
    pub collateral: Collateral,
    /// What is repaid.
    pub debt: Debt,
    /// All debt of the borrower in the base currency, as the contract reports it.
    pub total_debt_base: U256,
    /// The health factor that the contract reports, with 18 decimals.
    pub health_factor_wad: U256,
    /// What the liquidator offers to repay.
    pub debt_to_cover: U256,
}
/// Amounts in raw units of each token.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Seized {
    /// Debt that is repaid.
    pub repaid: U256,
    /// Collateral that leaves the borrower.
    pub seized: U256,
    /// The part of it that the protocol keeps.
    pub protocol_fee: U256,
    /// The rest.
    pub to_liquidator: U256,
    /// Debt that stays.
    pub debt_left: U256,
    /// Collateral that stays.
    pub collateral_left: U256,
}
/// What the contract does with the call.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(tag = "outcome", rename_all = "snake_case")]
pub enum Outcome {
    /// The health factor is not below one, so the call reverts.
    Healthy,
    /// One side is empty, or nothing is offered.
    NothingToLiquidate,
    /// The call reverts, because it would leave too little on a side.
    MustNotLeaveDust,
    /// It goes through.
    Liquidated(Seized),
}

fn percent(x: U256, bps: U256) -> Result<U256> {
    mul_div(x, bps, BPS, HalfUp)
}
fn per_percent(x: U256, bps: U256, direction: Direction) -> Result<U256> {
    mul_div(x, BPS, bps, direction)
}
fn price(p: Option<U256>) -> Result<U256> {
    p.filter(|p| !p.is_zero()).ok_or(Error::usage("missing_price"))
}

/// Calculates one call. The caller states the health factor and the whole debt, because other reserves count in them too.
///
/// # Errors
/// For a release whose rule was not read, parameters that no reserve can have, a price that is missing or zero, and a
/// product that does not fit in 256 bits, where the contract reverts as well.
pub fn seizure(c: &Call) -> Result<Outcome> {
    let rules = aave(&c.release)?;
    if !RELEASES.contains(&c.release.as_str()) {
        return Err(Error::usage("unsupported_release").with(&c.release));
    }
    let v37 = rules.id == "aave-v3.7";
    let (bonus, fee) = (U256::new(c.collateral.bonus_bps.into()), U256::new(c.collateral.protocol_fee_bps.into()));
    let decimals = [c.base_decimals, c.collateral.decimals, c.debt.decimals].iter().all(|d| *d <= MAX_DECIMALS);
    if bonus < BPS || bonus > MOST_BONUS || fee > BPS || !decimals || (v37 && c.base_decimals != 8) {
        return Err(Error::usage("liquidation_parameters"));
    }
    let (p_held, p_owed) = (price(c.collateral.price)?, price(c.debt.price)?);
    if c.health_factor_wad >= WAD {
        return Ok(Outcome::Healthy);
    }
    let (held, owed) = (c.collateral.balance, c.debt.balance);
    if held.is_zero() || owed.is_zero() || c.debt_to_cover.is_zero() {
        return Ok(Outcome::NothingToLiquidate);
    }
    let (one_held, one_owed) = (U256::ten_to(c.collateral.decimals)?, U256::ten_to(c.debt.decimals)?);
    let base = |units: U256, price: U256, one: U256| units.times(price)?.over(one);
    let base_owed = |units: U256| mul_div(units, p_owed, one_owed, rules.debt_value);
    let whole = |n: u128| U256::ten_to(c.base_decimals)?.times(U256::new(n));

    // The contract values both sides in every call, and reverts when one does not fit.
    let (small, held_base, owed_base) = (whole(SMALL)?, base(held, p_held, one_held)?, base_owed(owed)?);
    let close_to_one = c.health_factor_wad > U256::new(950_000_000_000_000_000);
    let mut most = owed;
    if close_to_one && owed_base >= small && held_base >= small {
        let half = percent(c.total_debt_base, HALF)?;
        if owed_base > half {
            most = half.times(one_owed)?.over(p_owed)?;
        }
    }
    let offered = c.debt_to_cover.min(most);

    let worth = p_owed.times(offered)?.times(one_held)?.over(p_held.times(one_owed)?)?;
    let collateral_rounding = if v37 { Floor } else { HalfUp };
    let wanted = mul_div(worth, bonus, BPS, collateral_rounding)?;
    let (seized, repaid) = if wanted > held {
        // All collateral goes, and it pays for less debt.
        let pays = p_held.times(held)?.times(one_owed)?.over(p_owed.times(one_held)?)?;
        (held, per_percent(pays, bonus, if rules.directed_changes { Ceil } else { HalfUp })?)
    } else {
        (wanted, offered)
    };
    let protocol_fee = if v37 && fee.is_zero() {
        U256::ZERO
    } else {
        let bonus_collateral = seized.minus(per_percent(seized, bonus, collateral_rounding)?)?;
        mul_div(bonus_collateral, fee, BPS, if v37 { Ceil } else { HalfUp })?
    };
    let (debt_left, collateral_left) = (owed.minus(repaid)?, held.minus(seized)?);
    if !debt_left.is_zero() && !collateral_left.is_zero() {
        let dust = whole(DUST)?;
        if base_owed(debt_left)? < dust || base(collateral_left, p_held, one_held)? < dust {
            return Ok(Outcome::MustNotLeaveDust);
        }
    }
    Ok(Outcome::Liquidated(Seized { repaid, seized, protocol_fee, to_liquidator: seized.minus(protocol_fee)?, debt_left, collateral_left }))
}
