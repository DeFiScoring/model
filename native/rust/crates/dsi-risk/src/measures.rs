//! Exact measures of one borrower that no protocol rounds: leverage, and the price at which a position can be liquidated.
//!
//! Leverage is assets over equity. The price of liquidation is the price of one asset at which the collateral, each part times
//! its threshold, is worth exactly the debt, while every other price stays where it is. Both are textbook definitions and no
//! statement about a contract, which rounds.
use crate::{Error, Result, U256, need, one_or_less};
use dsi_replay::rational::Rat;
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};

/// Name of [`leverage`].
pub const LEVERAGE: &str = "leverage/1";
/// Name of [`liquidation_price`].
pub const LIQUIDATION_PRICE: &str = "liquidation-price/1";
/// More than any token has.
const MAX_DECIMALS: u32 = 36;

/// How far a position is borrowed.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Leverage {
    /// Collateral minus debt. Below zero, the debt is not covered.
    pub equity: Rat,
    /// Debt over collateral. `None` without collateral.
    pub ltv: Option<Rat>,
    /// Collateral over equity. `None` when no equity is left.
    pub leverage: Option<Rat>,
    /// Whether the collateral covers the debt.
    pub solvent: bool,
    /// The leverage that borrowing and buying again and again approaches. `None` when a loan of the whole value is allowed.
    pub max_loop_leverage: Option<Rat>,
}
/// Measures one position. `ltv` is the largest loan that is allowed for one unit of collateral.
///
/// # Errors
/// When a value is negative, or `ltv` is not a fraction.
pub fn leverage(collateral_value: &Rat, debt_value: &Rat, ltv: &Rat) -> Result<Leverage> {
    need(!collateral_value.is_negative() && !debt_value.is_negative(), "negative_value")?;
    need(one_or_less(ltv), "fraction_between_0_and_1")?;
    let equity = collateral_value - debt_value;
    let rest = &Rat::one() - ltv;
    Ok(Leverage {
        ltv: debt_value.div(collateral_value).ok(),
        leverage: if equity.is_positive() { Some(collateral_value.div(&equity)?) } else { None },
        solvent: !equity.is_negative(),
        max_loop_leverage: Rat::one().div(&rest).ok(),
        equity,
    })
}

/// One asset that counts as collateral.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Leg {
    /// Raw units.
    pub units: U256,
    /// Decimals of the token.
    pub decimals: u32,
    /// Price of a whole token. `None` when it was not read.
    #[serde(deserialize_with = "Option::deserialize")]
    pub price: Option<Rat>,
    /// The part of the value that counts, in basis points.
    pub threshold_bps: u32,
}
/// Where the first asset has to fall.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Limit {
    /// `price`, `others_cover_the_debt` or `no_price_is_enough`.
    pub outcome: &'static str,
    /// The price of a whole token.
    pub price: Option<Rat>,
    /// How far that is below the price now, as a fraction. Negative when the price is already below the limit.
    pub fall: Option<Rat>,
}
/// The price of the first asset at which the health factor is one.
///
/// # Errors
/// `missing_price` when any price is not known, because the other assets decide too. Without an asset, for a negative amount,
/// or for a threshold above one.
pub fn liquidation_price(legs: &[Leg], debt_value: &Rat) -> Result<Limit> {
    let (first, others) = legs.split_first().ok_or(Error::usage("collateral_required"))?;
    need(!debt_value.is_negative(), "negative_value")?;
    for l in legs {
        let sound = l.decimals <= MAX_DECIMALS && l.threshold_bps <= 10_000;
        need(sound && l.price.as_ref().is_none_or(|p| !p.is_negative()), "collateral_malformed")?;
    }
    // What one unit of price adds to the limit.
    let weight = |l: &Leg| Ok::<_, Error>(&Rat::int(l.units.big()).div(&Rat::int(BigInt::from(10).pow(l.decimals)))? * &Rat::new(l.threshold_bps, 10_000)?);
    let price = |l: &Leg| l.price.clone().ok_or(Error::usage("missing_price"));
    let now = price(first)?;
    let mut missing = debt_value.clone();
    for l in others {
        missing = &missing - &(&weight(l)? * &price(l)?);
    }
    let none = |outcome| Ok(Limit { outcome, price: None, fall: None });
    if !missing.is_positive() {
        return none("others_cover_the_debt");
    }
    let weight = weight(first)?;
    if weight.is_zero() {
        return none("no_price_is_enough");
    }
    let limit = missing.div(&weight)?;
    let fall = limit.div(&now).ok().map(|part| &Rat::one() - &part);
    Ok(Limit { outcome: "price", price: Some(limit), fall })
}
