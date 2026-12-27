//! Interest factors of the supported lending releases.
use crate::u256::{Direction, RAY, U256, YEAR_SECONDS, mul_div};
use dsi_replay::Result;

/// How a release expands compound interest.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Compounding {
    /// The first three terms of `(1 + r)^n` with a rate for one second.
    Binomial3,
    /// `1 + x + x^2/2 + x^3/6` with `x = rate * time`.
    Taylor3,
}

/// Factor (27 decimals) for a constant annual rate (27 decimals) without compounding.
///
/// # Errors
/// When a step does not fit in 256 bits.
pub fn linear(rate: U256, seconds: u64) -> Result<U256> {
    RAY.plus(rate.times(seconds.into())?.over(YEAR_SECONDS)?)
}

/// Factor (27 decimals) for a constant annual rate (27 decimals) that compounds.
///
/// # Errors
/// When a step does not fit in 256 bits.
pub fn compound(rate: U256, seconds: u64, method: Compounding) -> Result<U256> {
    if seconds == 0 {
        return Ok(RAY);
    }
    let round = |a, b| mul_div(a, b, RAY, Direction::HalfUp);
    let (two, six) = (U256::new(2), U256::new(6));
    let x = rate.times(seconds.into())?.over(YEAR_SECONDS)?;
    match method {
        Compounding::Taylor3 => RAY.plus(x)?.plus(round(x, x.over(two)?.plus(round(x, x.over(six)?)?)?)?),
        Compounding::Binomial3 => {
            let second = round(rate, rate)?.over(YEAR_SECONDS.times(YEAR_SECONDS)?)?;
            let third = round(second, rate)?.over(YEAR_SECONDS)?;
            let pairs = U256::from(seconds).times((seconds - 1).into())?;
            let triples = pairs.times(seconds.saturating_sub(2).into())?;
            RAY.plus(x)?.plus(pairs.times(second)?.over(two)?)?.plus(triples.times(third)?.over(six)?)
        }
    }
}
