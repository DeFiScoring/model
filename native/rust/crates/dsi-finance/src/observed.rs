//! What can still be said about a Compound III or Morpho Blue position when
//! some reads failed. [`crate::comet`] and [`crate::morpho`] need every value.
//! This module keeps an unread value unread, and gives a verdict only where no
//! possible value of it could change that verdict.
//!
//! Every value of one position has to come from one block. An index of one block
//! with a balance of another describes no state that ever existed.
//!
//! There are two verdicts, because they answer different questions. `contract`
//! uses the price that the contract reads, and neither contract checks its age.
//! `current` is the same, but a price that is too old counts as unread.
use crate::u256::{U256, WAD, down};
use crate::{comet, morpho};
use dsi_replay::canonical::compare;
use dsi_replay::rational::Rat;
use dsi_replay::{Error, Result};
use std::collections::HashSet;

/// One value that was asked for.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Reading {
    /// An answer.
    Observed {
        /// The value.
        value: U256,
        /// The block that it belongs to.
        block: u64,
        /// The time that a price states, in seconds.
        updated_at: Option<u64>,
    },
    /// No answer, or one that made no sense, with the reason.
    Failed(String),
}
/// The moment of a question.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Context {
    /// The block of every value.
    pub block: u64,
    /// Seconds.
    pub as_of: u64,
    /// Seconds.
    pub max_price_age: u64,
}
/// What a value is, which decides when it can be used.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Use {
    /// A balance, index, rate or total.
    Amount,
    /// A price that is never zero.
    Price,
    /// A price for which zero is an answer.
    PriceOrZero,
}
/// Why a reading cannot be used. `stale` is the only reason that still leaves a value for the contract.
#[must_use]
pub fn reading_problem<'a>(r: &'a Reading, c: &Context, used: Use) -> Option<&'a str> {
    let (value, block, updated_at) = match r {
        Reading::Failed(why) => return Some(if why.is_empty() { "missing" } else { why }),
        Reading::Observed { value, block, updated_at } => (value, block, updated_at),
    };
    if *block != c.block {
        return Some("other_block");
    }
    if used == Use::Price && value.is_zero() {
        return Some("not_positive");
    }
    if used == Use::Amount {
        return None;
    }
    match updated_at {
        None => Some("malformed"),
        Some(t) if *t > c.as_of => Some("future"),
        Some(t) if c.as_of - t > c.max_price_age => Some("stale"),
        Some(_) => None,
    }
}

/// A value for each of the two verdicts.
#[derive(Clone, Copy)]
struct Pair([Option<U256>; 2]);
const CONTRACT: usize = 0;
const CURRENT: usize = 1;

struct Reader<'a> {
    c: &'a Context,
    unread: Vec<(String, String)>,
}
impl Reader<'_> {
    fn take(&mut self, field: &str, r: &Reading, used: Use) -> Pair {
        let why = reading_problem(r, self.c, used);
        if let Some(why) = why {
            self.unread.push((field.into(), why.into()));
        }
        let value = |on: bool| match r {
            Reading::Observed { value, .. } if on => Some(*value),
            _ => None,
        };
        Pair([value(why.is_none_or(|w| w == "stale")), value(why.is_none())])
    }
}

/// What is certain about a position.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Verdict {
    /// Whether it can be liquidated. None when an unread value could decide it.
    pub liquidatable: Option<bool>,
    /// Lowest possible health factor. None when there is no number.
    pub lower: Option<Rat>,
    /// Highest possible health factor. None when there is no end.
    pub upper: Option<Rat>,
}
const NO_DEBT: Verdict = Verdict { liquidatable: Some(false), lower: None, upper: None };

/// From the lowest and the highest possible debt and limit. No highest value means no end.
fn judge(debt: (U256, Option<U256>), limit: (U256, Option<U256>)) -> Result<Verdict> {
    let ratio = |n: Option<U256>, d: Option<U256>| match (n, d.filter(|d| !d.is_zero())) {
        (Some(n), Some(d)) => Rat::new(n.big(), d.big()).map(Some),
        _ => Ok(None),
    };
    let liquidatable = if debt.1.is_some_and(|d| limit.0 >= d) {
        Some(false)
    } else if limit.1.is_some_and(|l| l < debt.0) {
        Some(true)
    } else {
        None
    };
    Ok(Verdict { liquidatable, lower: ratio(Some(limit.0), debt.1)?, upper: ratio(limit.1, Some(debt.0))? })
}

/// A position with everything that was not read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Position {
    /// Its name.
    pub id: String,
    /// The method.
    pub method: &'static str,
    /// Field and reason, in order of field. Empty when the position is complete.
    pub unread: Vec<(String, String)>,
    /// With the price that the contract reads.
    pub contract: Verdict,
    /// With an old price as unread.
    pub current: Verdict,
}
fn report(id: &str, method: &'static str, mut unread: Vec<(String, String)>, mut verdict: impl FnMut(usize) -> Result<Verdict>) -> Result<Position> {
    unread.sort_by(|a, b| compare(&a.0, &b.0));
    Ok(Position { id: id.into(), method, unread, contract: verdict(CONTRACT)?, current: verdict(CURRENT)? })
}

/// One collateral of a Compound III account.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CometAsset {
    /// Its name.
    pub id: String,
    /// Token units.
    pub balance: Reading,
    /// Price with 8 decimals.
    pub price: Reading,
    /// `10^decimals`.
    pub scale: U256,
    /// Part that counts before liquidation.
    pub liquidate_factor: U256,
}
/// A Compound III account as it was read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CometReadings {
    /// Its name.
    pub id: String,
    /// Borrowed principal.
    pub principal: Reading,
    /// Index of the market.
    pub borrow_index: Reading,
    /// Price of the base asset.
    pub base_price: Reading,
    /// `10^decimals` of the base asset.
    pub base_scale: U256,
    /// Collateral.
    pub assets: Vec<CometAsset>,
    /// Whether the list of entered assets could be read. If not, more collateral can exist.
    pub assets_listed: bool,
}
/// Judges a Compound III account.
///
/// # Errors
/// On ambiguous input, an index out of range, and a sum that does not fit.
pub fn comet_position(p: &CometReadings, c: &Context) -> Result<Position> {
    if p.assets.iter().map(|a| &a.id).collect::<HashSet<_>>().len() != p.assets.len() {
        return Err(Error::usage("asset_listed_twice"));
    }
    let mut r = Reader { c, unread: vec![] };
    let principal = r.take("principal", &p.principal, Use::Amount);
    let index = r.take("borrow_index", &p.borrow_index, Use::Amount);
    let base = r.take("base.price", &p.base_price, Use::Price);
    let mut assets = vec![];
    for a in &p.assets {
        if a.scale.is_zero() {
            return Err(Error::usage("bad_scale"));
        }
        if a.liquidate_factor > WAD {
            return Err(Error::usage("bad_factor"));
        }
        let balance = r.take(&format!("{}.balance", a.id), &a.balance, Use::Amount);
        if balance.0[CURRENT] != Some(U256::ZERO) {
            // An asset that is not held needs no price.
            assets.push((a, balance, r.take(&format!("{}.price", a.id), &a.price, Use::Price)));
        }
    }
    if !p.assets_listed {
        r.unread.push(("assets".into(), "list_not_read".into()));
    }
    if index.0[CURRENT].is_some_and(|i| i < comet::INDEX_SCALE || i > comet::U64_MAX) {
        return Err(Error::usage("bad_index"));
    }
    if p.base_scale.is_zero() {
        return Err(Error::usage("bad_scale"));
    }
    report(&p.id, comet::METHOD, r.unread, |k| {
        let (principal, index, base) = (principal.0[k], index.0[k], base.0[k]);
        if principal == Some(U256::ZERO) {
            return Ok(NO_DEBT);
        }
        // The index starts at one, only grows and is kept in 64 bits. A price is at least one unit.
        let owed = |p0, i, price| down(comet::debt_of(p0, i)?, price, p.base_scale);
        let debt = match principal {
            None => (U256::ZERO, None),
            Some(p0) => {
                let most = base.map(|price| owed(p0, index.unwrap_or(comet::U64_MAX), price)).transpose()?;
                (owed(p0, index.unwrap_or(comet::INDEX_SCALE), base.unwrap_or(U256::ONE))?, most)
            }
        };
        let (mut least, mut open) = (U256::ZERO, !p.assets_listed);
        for (a, balance, price) in assets.iter().filter(|x| !x.0.liquidate_factor.is_zero()) {
            open |= balance.0[k].is_none() || price.0[k].is_none();
            let value = down(balance.0[k].unwrap_or_default(), price.0[k].unwrap_or(U256::ONE), a.scale)?;
            least = least.plus(down(value, a.liquidate_factor, WAD)?)?;
        }
        judge(debt, (least, (!open).then_some(least)))
    })
}

/// A Morpho Blue position as it was read. The four market values come from one
/// call, so no bound is drawn from three of them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MorphoReadings {
    /// Its name.
    pub id: String,
    /// Borrow shares.
    pub shares: Reading,
    /// Collateral units.
    pub collateral: Reading,
    /// Price with 36 decimals.
    pub price: Reading,
    /// Liquidation limit.
    pub lltv: U256,
    /// Assets borrowed from the market.
    pub borrow_assets: Reading,
    /// Shares of the market.
    pub borrow_shares: Reading,
    /// Seconds. Interest runs from here to the moment of the question.
    pub last_update: Reading,
    /// Rate for one second. Without it the debt has a lowest value and no highest one.
    pub rate: Reading,
}
/// Judges a Morpho Blue position.
///
/// # Errors
/// On a limit that is not between zero and one, an accrual in the future, and a sum that does not fit.
pub fn morpho_position(p: &MorphoReadings, c: &Context) -> Result<Position> {
    if p.lltv.is_zero() || p.lltv >= WAD {
        return Err(Error::usage("bad_factor"));
    }
    let mut r = Reader { c, unread: vec![] };
    let shares = r.take("shares", &p.shares, Use::Amount);
    let collateral = r.take("collateral", &p.collateral, Use::Amount);
    let assets = r.take("market.borrowAssets", &p.borrow_assets, Use::Amount);
    let all = r.take("market.borrowShares", &p.borrow_shares, Use::Amount);
    let last = r.take("market.last_update", &p.last_update, Use::Amount);
    let rate = r.take("market.rate", &p.rate, Use::Amount);
    let price = r.take("price", &p.price, Use::PriceOrZero);
    let seconds = match last.0[CURRENT] {
        None => None,
        Some(t) => Some(U256::from(c.as_of).minus(t).ok().and_then(U256::small).and_then(|s| u64::try_from(s).ok()).ok_or(Error::usage("time_reversed"))?),
    };
    report(&p.id, morpho::METHOD, r.unread, |k| {
        let (shares, price) = (shares.0[k], price.0[k]);
        if shares == Some(U256::ZERO) {
            return Ok(NO_DEBT);
        }
        let limit = match collateral.0[k] {
            None => (U256::ZERO, price.filter(|x| x.is_zero())),
            // The contract accepts a price of zero, so an unread one can be zero.
            Some(held) => {
                let backed = down(down(held, price.unwrap_or_default(), morpho::PRICE_SCALE)?, p.lltv, WAD)?;
                (backed, (price.is_some() || held.is_zero()).then_some(backed))
            }
        };
        // Any share above zero is a debt of at least one unit, because debt rounds up.
        let mut debt = (if shares.is_some() { U256::ONE } else { U256::ZERO }, None);
        if let (Some(shares), Some(borrow_assets), Some(borrow_shares)) = (shares, assets.0[k], all.0[k]) {
            let stored = morpho::Market { borrow_assets, borrow_shares, lltv: p.lltv };
            let exact = match (seconds, rate.0[k]) {
                (Some(0), _) => Some(stored),
                (_, Some(rate)) if rate.is_zero() => Some(stored),
                (Some(seconds), Some(rate)) => Some(stored.accrue(rate, seconds)?),
                _ => None,
            };
            debt = (exact.unwrap_or(stored).assets_up(shares)?, exact.map(|m| m.assets_up(shares)).transpose()?);
        }
        judge(debt, limit)
    })
}

/// The lowest health factor of several positions.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lowest {
    /// The number, when every position has one and every place answered.
    pub exact: Option<Rat>,
    /// It is at most this.
    pub at_most: Option<Rat>,
}
/// Several positions of one owner. They are never pooled: each market is liquidated alone.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Portfolio {
    /// `breach`, `undetermined` or `no_breach`.
    pub state: &'static str,
    /// Positions that can be liquidated.
    pub breached: Vec<String>,
    /// Positions that an unread value decides.
    pub undetermined: Vec<String>,
    /// Places that did not answer. One of them can hold a position that nobody has seen.
    pub unanswered: Vec<String>,
    /// The lowest health factor.
    pub lowest_health: Lowest,
}
/// Sums up verdicts. `searched` lists every place that was asked for positions, and whether it answered.
///
/// # Errors
/// On a repeated position, an unnamed or repeated search, or when no place was asked.
pub fn positions(list: &[(&str, &Verdict)], searched: &[(&str, bool)]) -> Result<Portfolio> {
    if list.iter().map(|p| p.0).collect::<HashSet<_>>().len() != list.len() {
        return Err(Error::usage("position_listed_twice"));
    }
    if searched.is_empty() {
        return Err(Error::usage("search_result_required"));
    }
    let mut places = HashSet::with_capacity(searched.len());
    for (place, _) in searched {
        if place.trim().is_empty() {
            return Err(Error::usage("search_place_required"));
        }
        if !places.insert(*place) {
            return Err(Error::usage("search_place_listed_twice"));
        }
    }
    let sorted = |ids: &mut dyn Iterator<Item = &str>| {
        let mut v: Vec<String> = ids.map(String::from).collect();
        v.sort_by(|a, b| compare(a, b));
        v
    };
    let with = |want: Option<bool>| sorted(&mut list.iter().filter(|p| p.1.liquidatable == want).map(|p| p.0));
    let (breached, undetermined) = (with(Some(true)), with(None));
    let unanswered = sorted(&mut searched.iter().filter(|s| !s.1).map(|s| s.0));
    let state = if !breached.is_empty() {
        "breach"
    } else if undetermined.is_empty() && unanswered.is_empty() {
        "no_breach"
    } else {
        "undetermined"
    };
    let indebted: Vec<&Verdict> = list.iter().map(|p| p.1).filter(|v| v.liquidatable != Some(false) || v.lower.is_some()).collect();
    let at_most = indebted.iter().filter_map(|v| v.upper.as_ref()).min().cloned();
    let sure = unanswered.is_empty() && indebted.iter().all(|v| v.lower.is_some() && v.lower == v.upper);
    Ok(Portfolio { state, breached, undetermined, unanswered, lowest_health: Lowest { exact: at_most.clone().filter(|_| sure), at_most } })
}
/// The change of the lowest health factor. Two partial results are never
/// subtracted, because a read that failed would look like a move.
///
/// # Errors
/// Which of the two is not exact, as text.
pub fn change(before: &Portfolio, after: &Portfolio) -> std::result::Result<Rat, &'static str> {
    let a = before.lowest_health.exact.as_ref().ok_or("earlier_not_exact")?;
    Ok(after.lowest_health.exact.as_ref().ok_or("later_not_exact")? - a)
}
