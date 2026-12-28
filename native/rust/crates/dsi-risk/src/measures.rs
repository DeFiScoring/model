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
/// Name of [`recursive`].
pub const RECURSIVE: &str = "recursive-borrowing/1";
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

/// Most rounds of [`recursive`]. The part that a further round adds is then far below one unit for any usual loan.
pub const MAX_ROUNDS: u32 = 64;
/// How a position is built by borrowing against the last purchase, again and again.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Loop {
    /// Value that the owner brings.
    pub equity: Rat,
    /// What is borrowed for one unit of each new deposit.
    pub borrow_fraction: Rat,
    /// How often something is borrowed.
    pub rounds: u32,
    /// The part of each loan that is lost when it is turned into collateral: fee and slippage.
    pub conversion_loss: Rat,
    /// The part of the collateral that counts before liquidation.
    pub liquidation_threshold: Rat,
}
/// The finished position, in values at the prices of its construction.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Looped {
    /// All that was deposited.
    pub collateral: Rat,
    /// All that was borrowed.
    pub debt: Rat,
    /// What was lost on the way.
    pub lost: Rat,
    /// Collateral minus debt.
    pub equity: Rat,
    /// Collateral over equity.
    pub leverage: Rat,
    /// What the leverage approaches with more and more rounds.
    pub leverage_limit: Rat,
    /// Collateral times threshold over debt. `None` without debt.
    pub health_factor: Option<Rat>,
    /// The part that the collateral can lose against the debt until the health factor is one. Below zero it is already
    /// lower. `None` without debt.
    pub price_fall_to_liquidation: Option<Rat>,
}
/// Builds the position round by round. No interest, no caps and no change of prices.
///
/// # Errors
/// Without equity, with a part that is not below one, and with more than [`MAX_ROUNDS`] rounds.
pub fn recursive(l: &Loop) -> Result<Looped> {
    let below_one = |x: &Rat| !x.is_negative() && x < &Rat::one();
    need(l.equity.is_positive(), "equity_required")?;
    need(below_one(&l.borrow_fraction) && below_one(&l.conversion_loss), "fraction_below_one")?;
    need(l.liquidation_threshold.is_positive() && one_or_less(&l.liquidation_threshold), "fraction_between_0_and_1")?;
    need(l.rounds <= MAX_ROUNDS, "too_many_rounds")?;
    let kept = &Rat::one() - &l.conversion_loss;
    let (mut collateral, mut debt, mut last) = (l.equity.clone(), Rat::zero(), l.equity.clone());
    for _ in 0..l.rounds {
        let loan = &last * &l.borrow_fraction;
        last = &loan * &kept;
        debt = &debt + &loan;
        collateral = &collateral + &last;
    }
    let equity = &collateral - &debt;
    let counts = &collateral * &l.liquidation_threshold;
    let fall = debt.is_positive().then(|| debt.div(&counts)).transpose()?.map(|x| &Rat::one() - &x);
    Ok(Looped {
        leverage: collateral.div(&equity)?,
        // The loss makes collateral and equity smaller by the same part, so it is not in here.
        leverage_limit: Rat::one().div(&(&Rat::one() - &l.borrow_fraction))?,
        health_factor: debt.is_positive().then(|| counts.div(&debt)).transpose()?,
        price_fall_to_liquidation: fall,
        lost: &debt * &l.conversion_loss,
        collateral,
        debt,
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
