//! The price at which a position becomes liquidatable, found on the integers
//! that a contract compares, so no rounding is left out.
use crate::u256::{U256, down};
use dsi_replay::{Error, Result};

/// The lowest price that a contract accepts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LowestPrice {
    /// Morpho Blue: a price of zero is an answer.
    Zero,
    /// Comet: a price of zero is refused.
    One,
}

/// Where a position becomes liquidatable when a price falls.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Boundary {
    /// It already is.
    Already,
    /// Not at any price that the contract accepts.
    Never,
    /// At this price, and not one unit above.
    At(U256),
}

/// The highest price from `lowest` to `current` at which `liquidatable(price)` is true.
///
/// It holds only where a higher price can never make the position worse. Comet
/// and Morpho have that property. Aave up to 3.4 does not, because it cuts the
/// average threshold, so do not use this for those releases.
///
/// # Errors
/// When `current` is zero, and with every error of `liquidatable`.
pub fn liquidation_price(mut liquidatable: impl FnMut(U256) -> Result<bool>, current: U256, lowest: LowestPrice) -> Result<Boundary> {
    if current.is_zero() {
        return Err(Error::usage("missing_price"));
    }
    if liquidatable(current)? {
        return Ok(Boundary::Already);
    }
    let mut low = if lowest == LowestPrice::Zero { U256::ZERO } else { U256::ONE };
    if !liquidatable(low)? {
        return Ok(Boundary::Never);
    }
    let mut high = current;
    loop {
        let half = high.minus(low)?.over(U256::new(2))?;
        if half.is_zero() {
            return Ok(Boundary::At(low));
        }
        let middle = low.plus(half)?;
        if liquidatable(middle)? { low = middle } else { high = middle }
    }
}

/// The fall from `current` to `at` in millionths, rounded down, so it is never overstated.
///
/// # Errors
/// When `at` is above `current`, or `current` is zero.
pub fn fall_ppm(current: U256, at: U256) -> Result<U256> {
    down(current.minus(at)?, U256::new(1_000_000), current)
}
