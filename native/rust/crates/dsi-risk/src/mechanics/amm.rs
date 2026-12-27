//! Constant-product pool. See the methods `amm-constant-product`,
//! `amm-protocol-fee` and `amm-reserve-value`.
use super::{need, positive, whole};
use crate::{Result, U256};
use dsi_finance::u256::down;
use dsi_replay::rational::{Rat, Rounding};
use num_bigint::BigInt;
use serde::Serialize;

/// Shares that the first deposit locks for ever.
pub const MINIMUM_LIQUIDITY: U256 = U256::new(1_000);
const FEE_LEFT: U256 = U256::new(997);
const FEE_WHOLE: U256 = U256::new(1_000);

/// Reserves of two tokens, and the shares on them.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Pool {
    /// Raw units of the first token.
    pub a: U256,
    /// Raw units of the second token.
    pub b: U256,
    /// Shares.
    pub supply: U256,
}

/// What a swap pays out. A result of zero is a real answer: the input was too small.
///
/// # Errors
/// When an amount is zero, or a product does not fit.
pub fn amount_out(amount_in: U256, reserve_in: U256, reserve_out: U256) -> Result<U256> {
    positive(&[amount_in, reserve_in, reserve_out])?;
    let paid = amount_in.times(FEE_LEFT)?;
    paid.times(reserve_out)?.over(reserve_in.times(FEE_WHOLE)?.plus(paid)?)
}
/// The input that is enough for `out`. The added unit is part of the rule, also when the division is exact.
///
/// # Errors
/// When an amount is zero, or the pool does not hold more than `out`.
pub fn amount_in(out: U256, reserve_in: U256, reserve_out: U256) -> Result<U256> {
    positive(&[out, reserve_in, reserve_out])?;
    need(out < reserve_out, "insufficient_liquidity")?;
    let top = reserve_in.times(out)?.times(FEE_WHOLE)?;
    top.over(reserve_out.minus(out)?.times(FEE_LEFT)?)?.plus(U256::ONE)
}
/// The whole part of a square root.
#[must_use]
pub fn isqrt(n: U256) -> U256 {
    // The root of a number that fits, fits.
    whole(&n.big().sqrt()).unwrap_or(U256::MAX)
}
/// Shares for a deposit, and the pool after it. The first deposit locks a minimum for ever.
///
/// # Errors
/// When an amount is zero, or so small that it earns no share.
pub fn mint(pool: Pool, in_a: U256, in_b: U256) -> Result<(U256, Pool)> {
    positive(&[in_a, in_b])?;
    let (a, b) = (pool.a.plus(in_a)?, pool.b.plus(in_b)?);
    if pool.supply.is_zero() {
        let supply = isqrt(in_a.times(in_b)?);
        need(supply > MINIMUM_LIQUIDITY, "insufficient_liquidity_minted")?;
        return Ok((supply.minus(MINIMUM_LIQUIDITY)?, Pool { a, b, supply }));
    }
    // The scarcer side decides. The rest is a gift.
    let shares = down(in_a, pool.supply, pool.a)?.min(down(in_b, pool.supply, pool.b)?);
    need(!shares.is_zero(), "insufficient_liquidity_minted")?;
    Ok((shares, Pool { a, b, supply: pool.supply.plus(shares)? }))
}
/// What shares give back, `(a, b)`, and the pool after it.
///
/// # Errors
/// When there are not so many shares, or they are worth less than one unit of a token.
pub fn burn(pool: Pool, shares: U256) -> Result<(U256, U256, Pool)> {
    positive(&[shares])?;
    need(shares <= pool.supply, "more_than_supply")?;
    let (x, y) = (down(shares, pool.a, pool.supply)?, down(shares, pool.b, pool.supply)?);
    need(!x.is_zero() && !y.is_zero(), "insufficient_liquidity_burned")?;
    Ok((x, y, Pool { a: pool.a.minus(x)?, b: pool.b.minus(y)?, supply: pool.supply.minus(shares)? }))
}
/// How much worse than the pool's own price a swap is, in ppm, rounded down. The 0.3% fee is included.
///
/// # Errors
/// As [`amount_out`].
pub fn slippage_ppm(amount: U256, reserve_in: U256, reserve_out: U256) -> Result<BigInt> {
    let out = amount_out(amount, reserve_in, reserve_out)?;
    let million = BigInt::from(1_000_000);
    let kept = Rat::new(out.big() * reserve_in.big() * &million, amount.big() * reserve_out.big())?;
    Ok(million - kept.round(Rounding::Ceil))
}
/// A provider's holdings now against having kept the first amounts, as an exact
/// fraction. `price` is units of the second token for one unit of the first.
///
/// # Errors
/// When the first amounts are worth nothing.
pub fn against_holding(first: (U256, U256), now: (U256, U256), price: &Rat) -> Result<Rat> {
    let value = |(a, b): (U256, U256)| Rat::int(a.big()) * price + Rat::int(b.big());
    let held = value(first);
    need(held.is_positive(), "nothing_held")?;
    (value(now) - &held).div(&held)
}
/// Shares that the protocol mints for itself: one sixth of the growth of
/// sqrt(k) since `last_k`. Zero means that the fee was off.
///
/// # Errors
/// When a product does not fit.
pub fn protocol_fee_shares(pool: Pool, last_k: U256) -> Result<U256> {
    let (now, then) = (isqrt(pool.a.times(pool.b)?), isqrt(last_k));
    if last_k.is_zero() || now <= then {
        return Ok(U256::ZERO);
    }
    pool.supply.times(now.minus(then)?)?.over(now.times(U256::new(5))?.plus(then)?)
}
/// Two values of all reserves at outside prices of any common scale.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReserveValue {
    /// What the reserves would fetch now. One large swap can raise it.
    pub spot: BigInt,
    /// What they are worth once traders have moved the pool to those prices.
    /// Only k counts, so a swap cannot move it beyond its own fee.
    pub fair: BigInt,
}
/// See [`ReserveValue`].
///
/// # Errors
/// When an amount is zero.
pub fn reserve_value(a: U256, b: U256, price_a: U256, price_b: U256) -> Result<ReserveValue> {
    positive(&[a, b, price_a, price_b])?;
    let (a, b) = (a.big() * price_a.big(), b.big() * price_b.big());
    Ok(ReserveValue { fair: (&a * &b).sqrt() * 2, spot: a + b })
}
/// Reserves once the pool's own price is `price_a` over `price_b`, without
/// fees. Both are rounded down, so k is never overstated.
///
/// # Errors
/// When an amount is zero.
pub fn reserves_at(a: U256, b: U256, price_a: U256, price_b: U256) -> Result<(BigInt, BigInt)> {
    positive(&[a, b, price_a, price_b])?;
    let (k, pa, pb) = (a.big() * b.big(), price_a.big(), price_b.big());
    Ok(((&k * &pb / &pa).sqrt(), (&k * &pa / &pb).sqrt()))
}
