//! Ratios of one position or portfolio. Exact fractions, without rounding
//! unless a raw token amount comes out. See the method `portfolio-ratios`.
use crate::{Error, Result, U256, need, one_or_less};
use dsi_replay::rational::{Rat, Rounding};
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// An amount of a token with its price.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
pub struct Amount {
    /// Raw units.
    pub units: U256,
    /// Decimals of the token.
    pub decimals: u32,
    /// Raw price of one whole token.
    pub price: U256,
    /// Decimals of the price.
    pub price_decimals: u32,
}
fn ten_to(n: u32) -> BigInt {
    BigInt::from(10).pow(n)
}
/// Exact value in the quote currency.
///
/// # Errors
/// When the price is zero, or a scale is not one that a token can have.
pub fn value_of(x: &Amount) -> Result<Rat> {
    need(!x.price.is_zero(), "price_required")?;
    need(x.decimals <= 77 && x.price_decimals <= 77, "decimals_required")?;
    Rat::new(x.units.big() * x.price.big(), ten_to(x.decimals + x.price_decimals))
}
fn total(xs: &[Amount]) -> Result<Rat> {
    xs.iter().map(value_of).sum()
}
/// Debt over collateral.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Ratio {
    /// `ok`, `under_water`, `empty` or `debt_without_collateral`.
    pub state: &'static str,
    /// The ratio. Without collateral there is none, and that is not zero.
    pub ratio: Option<Rat>,
    /// Value of the collateral.
    pub collateral: Rat,
    /// Value of the debt.
    pub debt: Rat,
}
/// Loan to value.
///
/// # Errors
/// As [`value_of`].
pub fn loan_to_value(collateral: &[Amount], debts: &[Amount]) -> Result<Ratio> {
    let (c, d) = (total(collateral)?, total(debts)?);
    let state = match (c.is_zero(), d.is_zero()) {
        (true, true) => "empty",
        (true, false) => "debt_without_collateral",
        _ if c < d => "under_water",
        _ => "ok",
    };
    Ok(Ratio { state, ratio: d.div(&c).ok(), collateral: c, debt: d })
}
/// Raw units of `asset` that can still be borrowed. Each collateral comes with
/// the fraction that counts. The units of `asset` are ignored.
///
/// # Errors
/// As [`value_of`], and when a factor is not a fraction.
pub fn borrow_capacity(collateral: &[(Amount, Rat)], debts: &[Amount], asset: &Amount) -> Result<BigInt> {
    let one = value_of(&Amount { units: U256::ONE, ..*asset })?;
    let counted: Rat = collateral
        .iter()
        .map(|(x, factor)| {
            need(one_or_less(factor), "factor_between_0_and_1")?;
            Ok(value_of(x)? * factor)
        })
        .sum::<Result<_>>()?;
    let room = counted - total(debts)?;
    Ok(if room.is_positive() { room.div(&one)?.round(Rounding::Floor) } else { BigInt::from(0) })
}

/// One position, with its sensitivity to each factor.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Position {
    /// Its name.
    pub id: String,
    /// Its value.
    pub value: Rat,
    /// Sensitivity by factor.
    pub factors: BTreeMap<String, Rat>,
}
/// Losses when several assets fall for one reason.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Loss {
    /// All of it.
    pub total: Rat,
    /// By position.
    pub by_position: BTreeMap<String, Rat>,
    /// When only this factor happens.
    pub by_factor_alone: BTreeMap<String, Rat>,
    /// When only the worst factor happens.
    pub largest_factor_alone: Rat,
}
/// `shocks` gives the fraction that is lost for each factor. Dependence is stated by the factors and not estimated.
///
/// # Errors
/// When a shock is not a fraction, a value is negative, or a factor has no shock.
pub fn factor_loss(positions: &[Position], shocks: &BTreeMap<String, Rat>) -> Result<Loss> {
    need(shocks.values().all(one_or_less), "shock_between_0_and_1")?;
    let mut by_position = BTreeMap::new();
    let mut by_factor: BTreeMap<String, Rat> = shocks.keys().map(|k| (k.clone(), Rat::zero())).collect();
    for p in positions {
        need(!p.value.is_negative(), "negative_value")?;
        // No position loses more than itself, and a hedge gives no gain here.
        let lost = |part: Rat| &p.value * part.min(Rat::one()).max(Rat::zero());
        let mut all = Rat::zero();
        for (k, sensitivity) in &p.factors {
            let (Some(shock), Some(alone)) = (shocks.get(k), by_factor.get_mut(k)) else {
                return Err(Error::usage("factor_without_shock").with(k.clone()));
            };
            let part = sensitivity * shock;
            all = all + &part;
            *alone = &*alone + lost(part);
        }
        need(by_position.insert(p.id.clone(), lost(all)).is_none(), "position_listed_twice")?;
    }
    let largest = by_factor.values().cloned().fold(Rat::zero(), Rat::max);
    Ok(Loss { total: by_position.values().sum(), by_position, by_factor_alone: by_factor, largest_factor_alone: largest })
}
