//! Compound III (Comet) account and liquidation arithmetic.
//!
//! The rules were read from the source and written again from their arithmetic.
//! No contract code is copied. Source: `compound-finance/comet` at
//! `f766f51583c23acc33b2a7824654ef2029a96804`, `CometWithExtendedAssetList.sol`
//! and `CometCore.sol`, read on 2026-12-25. A deployed market can run older code.
//!
//! Units: base and collateral amounts are token units, `scale` is
//! `10^decimals`, prices have 8 decimals, factors and rates 18, indices 15.
//! Every division rounds down, in debt too. Only a borrow principal that is
//! made from a present value rounds up.
//!
//! The contract checks a stored index in `isLiquidatable`, and accrues first in
//! `absorb`. Only assets that the account has entered count.
use crate::u256::{U256, WAD, down, up};
use dsi_replay::{Error, Result};
use num_bigint::{BigInt, BigUint};

/// Name of this method.
pub const METHOD: &str = "comet-account";
/// Scale of an index.
pub const INDEX_SCALE: U256 = U256::new(1_000_000_000_000_000);
/// Largest index and rate, because the contract keeps them in 64 bits.
pub const U64_MAX: U256 = U256::new(u64::MAX as u128);

fn u64_limit(x: U256) -> Result<U256> {
    if x > U64_MAX { Err(Error::usage("u64_overflow")) } else { Ok(x) }
}
fn above_zero(x: U256, code: &'static str) -> Result<U256> {
    if x.is_zero() { Err(Error::usage(code)) } else { Ok(x) }
}

/// An interest curve with one kink. Rates are for one second, with 18 decimals.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Curve {
    /// Rate at no utilization.
    pub base: U256,
    /// Slope up to the kink.
    pub low: U256,
    /// Slope above the kink.
    pub high: U256,
    /// Utilization at the kink.
    pub kink: U256,
}
impl Curve {
    fn at(&self, utilization: U256) -> Result<U256> {
        let low = self.base.plus(down(self.low, utilization.min(self.kink), WAD)?)?;
        u64_limit(low.plus(down(self.high, utilization.minus_or_zero(self.kink), WAD)?)?)
    }
}

/// The totals of a market.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Market {
    /// Index of supplied base.
    pub supply_index: U256,
    /// Index of borrowed base.
    pub borrow_index: U256,
    /// Principal supplied.
    pub supply_base: U256,
    /// Principal borrowed.
    pub borrow_base: U256,
    /// Curve for suppliers.
    pub supply: Curve,
    /// Curve for borrowers.
    pub borrow: Curve,
}

/// Utilization, supply rate and borrow rate.
///
/// # Errors
/// When a step does not fit.
pub fn rates(m: &Market) -> Result<(U256, U256, U256)> {
    let supplied = down(m.supply_base, m.supply_index, INDEX_SCALE)?;
    let borrowed = down(m.borrow_base, m.borrow_index, INDEX_SCALE)?;
    let utilization = if supplied.is_zero() { U256::ZERO } else { down(borrowed, WAD, supplied)? };
    Ok((utilization, m.supply.at(utilization)?, m.borrow.at(utilization)?))
}
/// The market after some seconds. Interest is simple between two accruals and
/// compounds at each one, so the times of the accruals are part of the input.
///
/// # Errors
/// When a step does not fit.
pub fn accrue(m: &Market, seconds: u64) -> Result<Market> {
    if seconds == 0 {
        return Ok(*m);
    }
    let (_, supply_rate, borrow_rate) = rates(m)?;
    let grow = |index: U256, rate: U256| u64_limit(index.plus(down(index, rate.times(seconds.into())?, WAD)?)?);
    Ok(Market { supply_index: grow(m.supply_index, supply_rate)?, borrow_index: grow(m.borrow_index, borrow_rate)?, ..*m })
}
/// What a principal owes, rounded down.
///
/// # Errors
/// When it does not fit.
pub fn debt_of(principal: U256, borrow_index: U256) -> Result<U256> {
    down(principal, borrow_index, INDEX_SCALE)
}
/// The principal of a debt, rounded up.
///
/// # Errors
/// When it does not fit, and on an index of zero.
pub fn principal_of(debt: U256, borrow_index: U256) -> Result<U256> {
    up(debt, INDEX_SCALE, borrow_index)
}

/// A price and the size of one token.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Base {
    /// Price with 8 decimals.
    pub price: U256,
    /// `10^decimals`.
    pub scale: U256,
}
/// One collateral of an account.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Asset {
    /// Token units.
    pub balance: U256,
    /// Price with 8 decimals. It may be absent only when the balance is zero.
    pub price: Option<U256>,
    /// `10^decimals`.
    pub scale: U256,
    /// Part that can be borrowed against.
    pub borrow_factor: U256,
    /// Part that counts before liquidation.
    pub liquidate_factor: U256,
    /// Part that `absorb` credits.
    pub liquidation_factor: U256,
}
/// What one borrower holds and owes.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Borrower {
    /// Borrowed principal.
    pub principal: U256,
    /// Index of the market.
    pub borrow_index: U256,
    /// The base asset.
    pub base: Base,
    /// Collateral that the account has entered.
    pub assets: Vec<Asset>,
}

/// The sums that the contract compares.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Account {
    /// Debt in base units.
    pub debt: U256,
    /// Debt as a value.
    pub debt_value: U256,
    /// Value of the collateral.
    pub collateral: U256,
    /// Value that can be borrowed.
    pub borrowing: U256,
    /// Value that counts before liquidation.
    pub liquidation: U256,
    /// Whether the account can be liquidated.
    pub liquidatable: bool,
    /// Whether it could still borrow.
    pub collateralized: bool,
    /// Base units that can be borrowed on top. The smallest loan of the market is not checked.
    pub capacity: U256,
}

/// Borrowing makes a new principal, which rounds up, so the largest principal within the limit comes first.
fn room(debt: U256, borrowing: U256, base: Base, borrow_index: U256) -> Result<U256> {
    let one = BigInt::from(1);
    let debt_cap: BigInt = ((borrowing.big() + &one) * base.scale.big() - &one) / base.price.big();
    let principal_cap: BigInt = ((debt_cap + &one) * INDEX_SCALE.big() - one) / borrow_index.big();
    let cap = U256::narrow(&BigUint::try_from(principal_cap).unwrap_or_default())?; // never below zero, because every scale is at least one
    Ok(debt_of(cap, borrow_index)?.minus_or_zero(debt))
}

/// Values one account. A price or balance that was not read has to stop the caller.
///
/// # Errors
/// On a missing price, a scale of zero, factors out of order, an index out of range, and a sum that does not fit.
pub fn account(b: &Borrower) -> Result<Account> {
    above_zero(b.base.price, "missing_price")?;
    above_zero(b.base.scale, "bad_scale")?;
    if b.borrow_index < INDEX_SCALE || b.borrow_index > U64_MAX {
        return Err(Error::usage("bad_index"));
    }
    let debt = debt_of(b.principal, b.borrow_index)?;
    let debt_value = down(debt, b.base.price, b.base.scale)?;
    let held = || b.assets.iter().filter(|a| !a.balance.is_zero());
    if held().any(|a| a.borrow_factor > a.liquidate_factor || a.liquidate_factor > WAD) {
        return Err(Error::usage("bad_factor"));
    }
    let (mut collateral, mut borrowing, mut liquidation) = (U256::ZERO, U256::ZERO, U256::ZERO);
    for a in held() {
        let value = value_of(a)?;
        collateral = collateral.plus(value)?;
        borrowing = borrowing.plus(down(value, a.borrow_factor, WAD)?)?;
        liquidation = liquidation.plus(down(value, a.liquidate_factor, WAD)?)?;
    }
    Ok(Account {
        debt,
        debt_value,
        collateral,
        borrowing,
        liquidation,
        liquidatable: !b.principal.is_zero() && liquidation < debt_value,
        collateralized: b.principal.is_zero() || borrowing >= debt_value,
        capacity: room(debt, borrowing, b.base, b.borrow_index)?,
    })
}
fn value_of(a: &Asset) -> Result<U256> {
    down(a.balance, above_zero(a.price.unwrap_or_default(), "missing_price")?, above_zero(a.scale, "bad_scale")?)
}

/// The result of `absorb`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Absorbed {
    /// Value credited for the collateral.
    pub credit: U256,
    /// Base units that the account keeps.
    pub supplied: U256,
    /// Base units that the reserves carry.
    pub shortfall: U256,
}
/// All collateral is seized, and debt that it does not cover is left to the
/// reserves. None when the account cannot be liquidated.
///
/// # Errors
/// As [`account`], and on a liquidation factor above one.
pub fn absorb(b: &Borrower) -> Result<Option<Absorbed>> {
    if b.assets.iter().any(|a| a.liquidation_factor > WAD) {
        return Err(Error::usage("bad_factor"));
    }
    let a = account(b)?;
    if !a.liquidatable {
        return Ok(None);
    }
    let mut credit = U256::ZERO;
    for x in b.assets.iter().filter(|x| !x.balance.is_zero()) {
        credit = credit.plus(down(value_of(x)?, x.liquidation_factor, WAD)?)?;
    }
    let paid = down(credit, b.base.scale, b.base.price)?;
    Ok(Some(Absorbed { credit, supplied: paid.minus_or_zero(a.debt), shortfall: a.debt.minus_or_zero(paid) }))
}
/// Collateral units that the protocol sells for `amount` of base, with its store-front discount.
///
/// # Errors
/// On a factor above one, a base price of zero, a price that the discount brings to zero, and a product that does not fit.
pub fn quote(amount: U256, base: Base, asset: &Asset, store_front_factor: U256) -> Result<U256> {
    let below_one = |x: U256| WAD.minus(x).map_err(|_| Error::usage("bad_factor"));
    let discount = down(store_front_factor, below_one(asset.liquidation_factor)?, WAD)?;
    let price = above_zero(down(asset.price.unwrap_or_default(), below_one(discount)?, WAD)?, "missing_price")?;
    above_zero(base.price, "missing_price")?.times(amount)?.times(asset.scale)?.over(price)?.over(above_zero(base.scale, "bad_scale")?)
}
