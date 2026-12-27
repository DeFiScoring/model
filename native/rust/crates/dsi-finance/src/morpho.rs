//! Morpho Blue market arithmetic.
//!
//! The rules were read from the source and written again from their arithmetic.
//! No contract code is copied. Source: the npm package
//! `@morpho-org/morpho-blue` 1.0.0 (SHA-256 of the archive
//! `876c5022282b50d66aa263d9341944ef04078a907190bdf75fd3a45260d57f06`),
//! `Morpho.sol`, `SharesMathLib.sol` and `MathLib.sol`, read on 2026-12-25.
//!
//! Units: assets in token units, shares as stored, rates for one second and
//! factors with 18 decimals. The oracle price is the loan-token value of one
//! collateral unit with 36 decimals, plus loan decimals, minus collateral
//! decimals. Debt rounds up, collateral and limits round down, so always for
//! the protocol. Interest accrues before every health check. Each market stands
//! alone. The rate of the market's rate model is an input.
use crate::u256::{U256, WAD, down, up};
use dsi_replay::{Error, Result};

/// Name of this method.
pub const METHOD: &str = "morpho-market";
/// Scale of a price: 10^36.
pub const PRICE_SCALE: U256 = U256::new(1_000_000_000_000_000_000_000_000_000_000_000_000);
/// Shares that every market has on top.
pub const VIRTUAL_SHARES: U256 = U256::new(1_000_000);
/// Assets that every market has on top.
pub const VIRTUAL_ASSETS: U256 = U256::ONE;
/// The contract keeps amounts in 128 bits.
const MAX_LOAN: U256 = U256::new(u128::MAX);
const CURSOR: U256 = U256::new(300_000_000_000_000_000);
const MAX_INCENTIVE: U256 = U256::new(1_150_000_000_000_000_000);

/// The borrow side of a market.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Market {
    /// Assets borrowed.
    pub borrow_assets: U256,
    /// Shares of the borrowed assets.
    pub borrow_shares: U256,
    /// Liquidation limit, with 18 decimals.
    pub lltv: U256,
}
/// What one borrower holds and owes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Holding {
    /// Borrow shares.
    pub shares: U256,
    /// Collateral units.
    pub collateral: U256,
}
impl Market {
    fn checked(&self) -> Result<()> {
        if self.lltv < WAD { Ok(()) } else { Err(Error::usage("bad_factor")) }
    }
    fn assets(&self) -> Result<U256> {
        self.borrow_assets.plus(VIRTUAL_ASSETS)
    }
    fn shares(&self) -> Result<U256> {
        self.borrow_shares.plus(VIRTUAL_SHARES)
    }
    /// Assets for shares, rounded up.
    ///
    /// # Errors
    /// When a step does not fit.
    pub fn assets_up(&self, shares: U256) -> Result<U256> {
        up(shares, self.assets()?, self.shares()?)
    }
    /// Assets for shares, rounded down.
    ///
    /// # Errors
    /// When a step does not fit.
    pub fn assets_down(&self, shares: U256) -> Result<U256> {
        down(shares, self.assets()?, self.shares()?)
    }
    /// Shares for assets, rounded up.
    ///
    /// # Errors
    /// When a step does not fit.
    pub fn shares_up(&self, assets: U256) -> Result<U256> {
        up(assets, self.shares()?, self.assets()?)
    }
    /// The market after whole seconds at one rate: `x + x^2/2 + x^3/6`, each term rounded down.
    ///
    /// # Errors
    /// When a step does not fit.
    pub fn accrue(&self, rate: U256, seconds: u64) -> Result<Self> {
        let x = rate.times(seconds.into())?;
        let second = down(x, x, WAD.times(U256::new(2))?)?;
        let third = down(second, x, WAD.times(U256::new(3))?)?;
        let interest = down(self.borrow_assets, x.plus(second)?.plus(third)?, WAD)?;
        Ok(Self { borrow_assets: self.borrow_assets.plus(interest)?, ..*self })
    }
}

/// The health of one position.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Health {
    /// Debt in loan units.
    pub debt: U256,
    /// Collateral in loan units.
    pub value: U256,
    /// Largest debt that is allowed.
    pub limit: U256,
    /// Whether it can be liquidated.
    pub liquidatable: bool,
    /// The limit minus the debt. A loan of this size can fail, because its new shares round up: see [`borrowable`].
    pub headroom: U256,
}
/// Judges a position. The market has to be accrued to the moment of the question.
/// A limit of zero is allowed, because idle markets use it: nothing can be borrowed there.
/// A price of zero is an answer that the contract accepts: the collateral is then worth nothing.
///
/// # Errors
/// On a limit of one or more, and when a step does not fit.
pub fn position(p: Holding, m: &Market, price: U256) -> Result<Health> {
    m.checked()?;
    let debt = m.assets_up(p.shares)?;
    let value = down(p.collateral, price, PRICE_SCALE)?;
    let limit = down(value, m.lltv, WAD)?;
    Ok(Health { debt, value, limit, liquidatable: !p.shares.is_zero() && limit < debt, headroom: limit.minus_or_zero(debt) })
}
/// The largest loan that the health check after it accepts. The contract makes the new shares
/// first and rounds them up. The money that is left in the market is not an input here.
///
/// # Errors
/// As [`position`].
pub fn borrowable(p: Holding, m: &Market, price: U256) -> Result<U256> {
    let now = position(p, m, price)?;
    let accepted = |loan: U256| -> Result<bool> {
        let new = m.shares_up(loan)?;
        let after = Market { borrow_assets: m.borrow_assets.plus(loan)?, borrow_shares: m.borrow_shares.plus(new)?, ..*m };
        Ok(after.assets_up(p.shares.plus(new)?)? <= now.limit)
    };
    // Shares never gain value here, so the debt grows by at least the loan, and the headroom is an upper end.
    let (mut low, mut high) = (U256::ZERO, now.headroom.min(MAX_LOAN).plus(U256::ONE)?);
    loop {
        let half = high.minus(low)?.over(U256::new(2))?;
        if half.is_zero() {
            return Ok(low);
        }
        let middle = low.plus(half)?;
        // A step that does not fit would revert.
        if accepted(middle).unwrap_or(false) { low = middle } else { high = middle }
    }
}
/// What a liquidator gets for one unit repaid, with 18 decimals.
///
/// # Errors
/// On a limit above one.
pub fn incentive(lltv: U256) -> Result<U256> {
    let rest = WAD.minus(lltv).map_err(|_| Error::usage("bad_factor"))?;
    Ok(down(WAD, WAD, WAD.minus(down(CURSOR, rest, WAD)?)?)?.min(MAX_INCENTIVE))
}

/// How a liquidator states the size of a call.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Part {
    /// Collateral units to seize.
    Seize(U256),
    /// Borrow shares to repay.
    Repay(U256),
}
/// The result of one liquidation call.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Liquidation {
    /// Collateral taken.
    pub seized: U256,
    /// Assets paid.
    pub repaid: U256,
    /// Shares paid.
    pub repaid_shares: U256,
    /// Debt that the suppliers carry.
    pub bad_debt: U256,
    /// What the borrower still holds and owes.
    pub left: Holding,
    /// The market afterwards.
    pub market: Market,
}
/// One liquidation call. None when the position is healthy.
///
/// # Errors
/// On a limit of one or more, on an amount of zero, on more than the position has, on a position that is larger than its market, and when a step does not fit.
pub fn liquidate(p: Holding, m: &Market, price: U256, part: Part) -> Result<Option<Liquidation>> {
    m.checked()?;
    let (Part::Seize(size) | Part::Repay(size)) = part;
    if size.is_zero() {
        return Err(Error::usage("one_amount_required"));
    }
    let Ok(other_shares) = m.borrow_shares.minus(p.shares) else { return Err(Error::usage("inconsistent_market")) };
    if !position(p, m, price)?.liquidatable {
        return Ok(None);
    }
    let factor = incentive(m.lltv)?;
    let (seized, repaid_shares) = match part {
        Part::Seize(seize) => (seize, m.shares_up(up(up(seize, price, PRICE_SCALE)?, WAD, factor)?)?),
        Part::Repay(shares) => (down(down(m.assets_down(shares)?, factor, WAD)?, PRICE_SCALE, price)?, shares),
    };
    let repaid = m.assets_up(repaid_shares)?;
    let exceeds = |_| Error::usage("exceeds_position");
    let mut left = Holding { shares: p.shares.minus(repaid_shares).map_err(exceeds)?, collateral: p.collateral.minus(seized).map_err(exceeds)? };
    let mut after = Market { borrow_shares: other_shares.plus(left.shares)?, borrow_assets: m.borrow_assets.minus_or_zero(repaid), ..*m };
    let mut bad_debt = U256::ZERO;
    if left.collateral.is_zero() {
        // Debt that remains when no collateral is left is taken from the suppliers.
        bad_debt = after.assets_up(left.shares)?.min(after.borrow_assets);
        after = Market { borrow_assets: after.borrow_assets.minus(bad_debt)?, borrow_shares: other_shares, ..after };
        left.shares = U256::ZERO;
    }
    Ok(Some(Liquidation { seized, repaid, repaid_shares, bad_debt, left, market: after }))
}
