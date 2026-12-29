//! A cascade in which liquidators sell at any price.
//!
//! [`crate::cascade`] lets a liquidator take only what sells without a loss. Here everybody takes the whole repayment that the
//! protocol allows and sells all of it, best bid first, also at a loss. So this is the harder of two assumptions about one asset.
//! The rule in full:
//!
//! 1. The price falls by the shock. A frozen feed keeps the price from before.
//! 2. In a round, everybody whose units times price times threshold are worth less than the debt is liquidated at the price of the
//!    feed. The liquidator repays the close factor of the debt, or what the units pay for after the bonus when that is less.
//! 3. All units of the round are sold into the bids, and a bid is used once.
//! 4. A live feed then follows the best bid that is left down, and never up.
//! 5. It ends when nobody can be liquidated. When units find no bid, or a live feed finds none to follow, the rest is unknown and
//!    no price is made up for it.
//!
//! This is a scenario. It carries no probability.
use crate::cascade::Oracle;
use crate::liquidity::{Level, book};
use crate::{Result, need, one_or_less};
use dsi_replay::rational::Rat;
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;

/// Name of the calculation.
pub const METHOD: &str = "forced-selling/1";
/// Limit of the calculation.
pub const MAX_ROUNDS: u32 = 1_000;

/// One borrower with units of the one asset.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Position {
    /// Units of the asset.
    pub units: Rat,
    /// Debt in the quote currency.
    pub debt: Rat,
    /// The part of the value that counts.
    pub threshold: Rat,
    /// What a liquidator gets on top, as a fraction up to one.
    pub bonus: Rat,
    /// The part of the debt that one liquidation can repay. Above zero.
    pub close_factor: Rat,
}
/// Everything that the cascade depends on.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    /// Price before the shock.
    pub price: Rat,
    /// The part of it that is lost.
    pub shock: Rat,
    /// Whether the feed moves.
    pub oracle: Oracle,
    /// The borrowers.
    pub positions: Vec<Position>,
    /// Bids after the shock.
    pub bids: Vec<Level>,
    /// After so many rounds it stops.
    pub max_rounds: u32,
}
/// Where it ends.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Outcome {
    /// `settled`, `book_exhausted` or `not_converged`.
    pub status: &'static str,
    /// Rounds with a liquidation.
    pub rounds: u32,
    /// Units that found a bid.
    pub units_sold: Rat,
    /// Units that found none.
    pub units_unsold: Rat,
    /// What the bids paid.
    pub proceeds: Rat,
    /// Repaid by liquidators.
    pub debt_repaid: Rat,
    /// Owed at the end.
    pub debt_left: Rat,
    /// Owed at the end by borrowers whose units are worth nothing. `None` unless it settled.
    pub debt_without_collateral: Option<Rat>,
    /// The last price of the feed. `None` when the bids were not enough.
    pub last_price: Option<Rat>,
}

/// Takes the best bids first and uses them up. Gives the proceeds and the units without a bid.
fn sell(bids: &mut VecDeque<Level>, mut units: Rat) -> (Rat, Rat) {
    let mut proceeds = Rat::zero();
    while units.is_positive() {
        let Some(bid) = bids.front_mut() else { break };
        let part = units.clone().min(bid.size.clone());
        proceeds = &proceeds + &(&part * &bid.price);
        units = &units - &part;
        bid.size = &bid.size - &part;
        if bid.size.is_zero() {
            bids.pop_front();
        }
    }
    (proceeds, units)
}

/// Follows the cascade to its end.
///
/// # Errors
/// When an amount is negative, a part is not a fraction, nothing can be repaid, the price or a bid is not positive, or the number of rounds is not
/// between 1 and [`MAX_ROUNDS`].
pub fn forced_selling(s: &Scenario) -> Result<Outcome> {
    need((1..=MAX_ROUNDS).contains(&s.max_rounds), "max_rounds_required")?;
    need(s.price.is_positive() && s.bids.iter().all(|b| b.price.is_positive() && !b.size.is_negative()), "positive_inputs_required")?;
    let sound = |p: &Position| {
        !p.units.is_negative()
            && !p.debt.is_negative()
            && [&p.threshold, &p.bonus, &p.close_factor].iter().all(|x| one_or_less(x))
            && p.close_factor.is_positive()
    };
    need(one_or_less(&s.shock) && s.positions.iter().all(sound), "position_malformed")?;
    let mut bids = VecDeque::from(book(&s.bids));
    let mut all = s.positions.clone();
    let mut price = if s.oracle == Oracle::Live { &s.price * &(&Rat::one() - &s.shock) } else { s.price.clone() };
    let zero = Rat::zero;
    let mut out = Outcome {
        status: "settled",
        rounds: 0,
        units_sold: zero(),
        units_unsold: zero(),
        proceeds: zero(),
        debt_repaid: zero(),
        debt_left: zero(),
        debt_without_collateral: None,
        last_price: None,
    };
    loop {
        let eligible = |p: &Position| p.units.is_positive() && &(&p.units * &price) * &p.threshold < p.debt;
        if price.is_zero() || !all.iter().any(eligible) {
            break;
        }
        if out.rounds == s.max_rounds {
            out.status = "not_converged";
            break;
        }
        out.rounds += 1;
        let mut taken = zero();
        for p in all.iter_mut().filter(|p| eligible(p)) {
            let more = &Rat::one() + &p.bonus;
            let repaid = (&p.debt * &p.close_factor).min((&p.units * &price).div(&more)?);
            let units = (&repaid * &more).div(&price)?;
            p.units = &p.units - &units;
            p.debt = &p.debt - &repaid;
            out.debt_repaid = &out.debt_repaid + &repaid;
            taken = &taken + &units;
        }
        let (proceeds, unsold) = sell(&mut bids, taken.clone());
        out.proceeds = &out.proceeds + &proceeds;
        out.units_sold = &out.units_sold + &(&taken - &unsold);
        out.units_unsold = &out.units_unsold + &unsold;
        let best = bids.front().map(|b| b.price.clone());
        match (s.oracle, best) {
            _ if unsold.is_positive() => out.status = "book_exhausted",
            (Oracle::Live, None) => out.status = "book_exhausted",
            (Oracle::Live, Some(best)) => price = price.min(best),
            (Oracle::Frozen, _) => {}
        }
        if out.status == "book_exhausted" {
            break;
        }
    }
    out.debt_left = all.iter().fold(zero(), |sum, p| &sum + &p.debt);
    if out.status == "settled" {
        out.debt_without_collateral = Some(all.iter().filter(|p| p.units.is_zero() || price.is_zero()).fold(zero(), |sum, p| &sum + &p.debt));
    }
    if out.status != "book_exhausted" {
        out.last_price = Some(price);
    }
    Ok(out)
}
