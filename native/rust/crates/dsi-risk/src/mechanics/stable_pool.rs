//! A pool for coins that should trade near one another. Its invariant D is
//! found by iteration. See the method `stable-pool`. Balances are raw token
//! units, and a rate turns them into 18 decimals: 10^(36 - decimals).
use super::{need, positive};
use crate::{Error, Result, U256};
use dsi_finance::u256::{WAD, down};
use serde::{Deserialize, Serialize};

/// Factor in the stored amplification.
pub const A_PRECISION: U256 = U256::new(100);
/// A fee of everything.
pub const FEE_SCALE: U256 = U256::new(10_000_000_000);
const ROUNDS: usize = 255;

/// Balances, rates and amplification.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pool {
    /// Raw units of each coin.
    pub balances: Vec<U256>,
    /// Scale of each coin.
    pub rates: Vec<U256>,
    /// The stored amplification, with its factor of 100.
    pub amp: U256,
}
/// Fees of a swap, in parts of 1e10.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Fees {
    /// Taken from the output.
    pub fee: U256,
    /// The part of the fee that leaves the pool.
    pub admin: U256,
}
/// A swap.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Swap {
    /// Raw units that the trader gets.
    pub out: U256,
    /// Raw units that leave as a fee.
    pub admin: U256,
    /// The pool after it.
    pub pool: Pool,
}

fn small(n: usize) -> U256 {
    U256::from(n as u64)
}
fn near(x: U256, y: U256) -> bool {
    x.minus_or_zero(y).max(y.minus_or_zero(x)) <= U256::ONE
}
fn read(p: &Pool) -> Result<Vec<U256>> {
    need((2..=8).contains(&p.balances.len()) && p.rates.len() == p.balances.len(), "two_to_eight_coins")?;
    need(p.rates.iter().all(|r| !r.is_zero()), "bad_rate")?;
    need(p.amp >= A_PRECISION, "bad_amplification")?;
    p.balances.iter().zip(&p.rates).map(|(x, r)| down(*x, *r, WAD)).collect()
}
fn sum(xs: &[U256]) -> Result<U256> {
    xs.iter().try_fold(U256::ZERO, |a, x| a.plus(*x))
}
/// A pool that lost one coin has no invariant.
fn solve(xp: &[U256], amp: U256) -> Result<U256> {
    let n = small(xp.len());
    let sum = sum(xp)?;
    if sum.is_zero() {
        return Ok(sum);
    }
    need(xp.iter().all(|x| !x.is_zero()), "coin_missing")?;
    let ann = amp.times(n)?;
    let mut d = sum;
    for _ in 0..ROUNDS {
        let p = xp.iter().try_fold(d, |q, x| q.times(d)?.over(x.times(n)?))?;
        let before = d;
        let top = ann.times(sum)?.over(A_PRECISION)?.plus(p.times(n)?)?.times(d)?;
        let low = ann.minus(A_PRECISION)?.times(d)?.over(A_PRECISION)?.plus(n.plus(U256::ONE)?.times(p)?)?;
        d = top.over(low)?;
        if near(d, before) {
            return Ok(d);
        }
    }
    Err(Error::refused("no_convergence"))
}
/// The invariant, in 18 decimals.
///
/// # Errors
/// When the pool is malformed, a coin is missing, or the iteration does not end.
pub fn invariant(p: &Pool) -> Result<U256> {
    solve(&read(p)?, p.amp)
}
/// The balance of coin `j` that keeps D when coin `i` holds `x`. All in 18 decimals.
fn other(xp: &[U256], amp: U256, i: usize, j: usize, x: U256) -> Result<U256> {
    let n = small(xp.len());
    let (d, ann) = (solve(xp, amp)?, amp.times(n)?);
    let (mut c, mut sum) = (d, U256::ZERO);
    for (k, held) in xp.iter().enumerate().filter(|(k, _)| *k != j) {
        let v = if k == i { x } else { *held };
        sum = sum.plus(v)?;
        c = c.times(d)?.over(v.times(n)?)?;
    }
    c = c.times(d)?.times(A_PRECISION)?.over(ann.times(n)?)?;
    let b = sum.plus(d.times(A_PRECISION)?.over(ann)?)?;
    let mut y = d;
    for _ in 0..ROUNDS {
        let before = y;
        y = y.times(y)?.plus(c)?.over(y.plus(y)?.plus(b)?.minus(d)?)?;
        if near(y, before) {
            return Ok(y);
        }
    }
    Err(Error::refused("no_convergence"))
}
/// Coin `i` in, coin `j` out.
///
/// # Errors
/// When a coin, amount or fee is malformed, or the amount is too small to get anything.
pub fn swap(p: &Pool, i: usize, j: usize, amount: U256, fees: Fees) -> Result<Swap> {
    let xp = read(p)?;
    need(i != j && i < xp.len() && j < xp.len(), "bad_coin")?;
    positive(&[amount])?;
    need(fees.fee <= FEE_SCALE && fees.admin <= FEE_SCALE, "bad_fee")?;
    let left = other(&xp, p.amp, i, j, xp[i].plus(down(amount, p.rates[i], WAD)?)?)?;
    let kept = left.plus(U256::ONE)?; // one unit is held back for rounding
    need(kept <= xp[j], "amount_too_small")?;
    let gross = xp[j].minus(kept)?;
    let cost = down(gross, fees.fee, FEE_SCALE)?;
    let out = down(gross.minus(cost)?, WAD, p.rates[j])?;
    let admin = down(down(cost, fees.admin, FEE_SCALE)?, WAD, p.rates[j])?;
    let mut balances = p.balances.clone();
    balances[i] = balances[i].plus(amount)?;
    balances[j] = balances[j].minus(out.plus(admin)?)?;
    Ok(Swap { out, admin, pool: Pool { balances, ..p.clone() } })
}
/// D for one pool share, in 18 decimals. It counts every coin as one, so it says nothing about a coin that has lost its peg.
///
/// # Errors
/// As [`invariant`], and without shares.
pub fn virtual_price(p: &Pool, supply: U256) -> Result<U256> {
    need(!supply.is_zero(), "supply_required")?;
    down(invariant(p)?, WAD, supply)
}
/// What all coins are worth at outside prices of 18 decimals. A depeg shows here and not in the virtual price.
///
/// # Errors
/// When the pool is malformed, or a price is missing.
pub fn market_value(p: &Pool, prices: &[U256]) -> Result<U256> {
    let xp = read(p)?;
    need(prices.len() == xp.len(), "price_for_each_coin")?;
    xp.iter().zip(prices).try_fold(U256::ZERO, |a, (x, price)| a.plus(down(*x, *price, WAD)?))
}
