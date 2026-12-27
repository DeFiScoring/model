//! What a position in a price range holds. See the method `range-position`.
//! Prices are given as the stored square root of b per a, with 96 binary
//! places. Swaps across ticks and fees inside the range are not modelled.
use super::{need, whole};
use crate::{Result, U256};
use serde::{Deserialize, Serialize};

/// The square root of a price of one.
pub const Q96: U256 = U256::new(1 << 96);

/// Liquidity between two prices.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Range {
    /// Its liquidity.
    pub liquidity: U256,
    /// Square root of the lower price.
    pub lower: U256,
    /// Square root of the upper price.
    pub upper: U256,
}
/// What leaves when the position is closed, rounded down.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Holdings {
    /// Units of a. Below the range all of it is a.
    pub a: U256,
    /// Units of b. Above the range all of it is b.
    pub b: U256,
    /// Whether the price is inside the range.
    pub active: bool,
}
/// The source keeps the full product, and only the result has to fit.
fn wide(a: U256, b: U256, c: U256) -> Result<U256> {
    whole(&(a.big() * b.big() / c.big()))
}
/// Amounts at a price.
///
/// # Errors
/// When the range is empty or a number is beyond what the contract stores.
pub fn holdings(p: &Range, sqrt_price: U256) -> Result<Holdings> {
    let small = |x: U256, bits: u64| x.big().bits() <= bits;
    let sound = !p.lower.is_zero() && !sqrt_price.is_zero() && p.lower < p.upper && small(p.upper, 160) && small(p.liquidity, 128);
    need(sound, "bad_range")?;
    let at = sqrt_price.max(p.lower).min(p.upper);
    Ok(Holdings {
        a: wide(p.liquidity.times(Q96)?, p.upper.minus(at)?, p.upper)?.over(at)?,
        b: wide(p.liquidity, at.minus(p.lower)?, Q96)?,
        active: sqrt_price >= p.lower && sqrt_price < p.upper,
    })
}
/// Value in units of b at the pool's own price, rounded down. It has a highest
/// point: above the range a provider no longer gains.
///
/// # Errors
/// As [`holdings`].
pub fn value_in_b(p: &Range, sqrt_price: U256) -> Result<U256> {
    let h = holdings(p, sqrt_price)?;
    let price = sqrt_price.big();
    whole(&(((h.a.big() * &price * &price) >> 192u32) + h.b.big()))
}
