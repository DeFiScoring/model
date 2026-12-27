//! Executable depth in exact arithmetic. A quote says nothing about size, so
//! each result is what the recorded depth can absorb and what it cannot.
use crate::{Result, need};
use dsi_replay::rational::Rat;
use serde::{Deserialize, Serialize};

/// One price level.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Level {
    /// Quote currency for one unit.
    pub price: Rat,
    /// Units that are bid for.
    pub size: Rat,
}
/// The levels that hold something, best price first.
#[must_use]
pub fn book(levels: &[Level]) -> Vec<Level> {
    let mut out: Vec<Level> = levels.iter().filter(|l| l.size.is_positive()).cloned().collect();
    out.sort_by(|a, b| b.price.cmp(&a.price));
    out
}
/// What a sale into bids gives.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Sale {
    /// Units sold.
    pub filled: Rat,
    /// Units that found no bid.
    pub unfilled: Rat,
    /// Quote currency received.
    pub proceeds: Rat,
    /// Bids that are left.
    pub rest: Vec<Level>,
}
/// Proceeds of selling a quantity into a sorted book, whatever the price.
pub(crate) fn proceeds(book: &[Level], quantity: &Rat) -> Rat {
    let (mut left, mut sum) = (quantity.clone(), Rat::zero());
    for l in book {
        if !left.is_positive() {
            break;
        }
        if left <= l.size {
            return sum + &left * &l.price;
        }
        sum = sum + &l.size * &l.price;
        left = left - &l.size;
    }
    sum
}
/// Sells into the bids of a sorted book at or above `limit`.
#[must_use]
pub fn take_bids(book: &[Level], quantity: &Rat, limit: &Rat) -> Sale {
    let (mut left, mut proceeds, mut used) = (quantity.clone(), Rat::zero(), 0);
    let mut partly = None;
    for l in book {
        if !left.is_positive() || l.price < *limit {
            break;
        }
        used += 1;
        let take = left.clone().min(l.size.clone());
        proceeds = proceeds + &take * &l.price;
        left = left - &take;
        if take < l.size {
            partly = Some(Level { price: l.price.clone(), size: &l.size - &take });
        }
    }
    let rest = partly.into_iter().chain(book.iter().skip(used).cloned()).collect();
    Sale { filled: quantity - &left, unfilled: left, proceeds, rest }
}

/// The whole quantity at the reference price, to compare with.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Baseline {
    /// Its name.
    pub name: &'static str,
    /// What it would give.
    pub proceeds: Rat,
    /// How much more that is than the bids give.
    pub overstated_by: Rat,
}
/// What the recorded depth can absorb.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Execution {
    /// `no_depth_recorded`, `partial` or `full`.
    pub state: &'static str,
    /// Unit of prices.
    pub unit: &'static str,
    /// Units sold.
    pub filled: Rat,
    /// Units that found no bid.
    pub unfilled: Rat,
    /// Quote currency received.
    pub proceeds: Rat,
    /// For the units that were sold.
    pub average_price: Option<Rat>,
    /// Against the reference, for the units that were sold.
    pub slippage: Option<Rat>,
    /// What the slippage is about.
    pub slippage_covers: &'static str,
    /// The naive answer.
    pub baseline: Baseline,
}
/// Sells a quantity into recorded bids at or above `limit`.
///
/// # Errors
/// When a quantity or price is not positive.
pub fn executable(levels: &[Level], quantity: &Rat, reference: &Rat, limit: &Rat) -> Result<Execution> {
    let sound = quantity.is_positive() && reference.is_positive() && levels.iter().all(|l| !l.size.is_negative());
    let book = book(levels);
    need(sound && book.iter().all(|l| l.price.is_positive()), "positive_inputs_required")?;
    let t = take_bids(&book, quantity, limit);
    let average = t.proceeds.div(&t.filled).ok();
    let whole = quantity * reference;
    Ok(Execution {
        state: match () {
            () if book.is_empty() => "no_depth_recorded",
            () if t.unfilled.is_positive() => "partial",
            () => "full",
        },
        unit: "quote currency per unit",
        slippage: average.as_ref().map(|a| Ok(Rat::one() - a.div(reference)?)).transpose()?,
        average_price: average,
        slippage_covers: "the filled quantity only",
        baseline: Baseline { name: "whole quantity at the reference price", overstated_by: &whole - &t.proceeds, proceeds: whole },
        filled: t.filled,
        unfilled: t.unfilled,
        proceeds: t.proceeds,
    })
}
/// An exact swap on a constant-product pool, with the fee taken from the input.
/// It gives the amount out and the slippage. [`crate::mechanics::amm`] has the integer form of a contract.
///
/// # Errors
/// When an amount is not positive, or the fee is not a fraction below one.
pub fn constant_product_out(reserve_in: &Rat, reserve_out: &Rat, amount_in: &Rat, fee: &Rat) -> Result<(Rat, Rat)> {
    let amounts = [reserve_in, reserve_out, amount_in].iter().all(|x| x.is_positive());
    need(amounts && !fee.is_negative() && *fee < Rat::one(), "positive_inputs_required")?;
    let paid = amount_in * (Rat::one() - fee);
    let out = (reserve_out * &paid).div(&(reserve_in + &paid))?;
    let spot = reserve_out.div(reserve_in)?;
    let slippage = Rat::one() - out.div(amount_in)?.div(&spot)?;
    Ok((out, slippage))
}
