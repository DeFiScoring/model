//! The price that a Morpho Blue market gets from its usual oracle, made of up
//! to four feeds and two vault rates.
//!
//! Read from the source and written again from its arithmetic:
//! `morpho-org/morpho-blue-oracles` at `faf932e42ede1d466226be9539f20ecc5b273e33`,
//! `MorphoChainlinkOracleV2.sol`, read on 2026-12-26. A market can name any
//! other oracle, so the caller has to know that this one is used.
use crate::u256::{U256, down};
use dsi_replay::rational::{Rat, Rounding};
use dsi_replay::{Error, Result};
use num_bigint::{BigInt, BigUint};

/// The answer of a price feed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Feed {
    /// The number that it gives. None when nobody observed it.
    pub answer: Option<U256>,
    /// Its decimals.
    pub decimals: u32,
}
/// The collateral or the loan side of an oracle.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Side {
    /// Decimals of the token.
    pub decimals: u32,
    /// At most two feeds.
    pub feeds: Vec<Feed>,
    /// Shares asked of a vault, and what it gives for them.
    pub vault: Option<(U256, U256)>,
}
/// A price, and what was lost on the way to it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Price {
    /// The integer that the contract returns. Zero is a real answer. It makes every debt liquidatable.
    pub price: U256,
    /// The stored scale.
    pub scale_factor: U256,
    /// The price without rounding.
    pub exact: Rat,
    /// What the two divisions cut, in parts per billion, rounded up.
    pub lost_ppb: BigInt,
}

/// Sample, digits of the feeds, and the product of the answers and the vault rate.
fn parts(side: &Side) -> Result<(U256, i64, U256)> {
    let digits = |d: u32| if d > 77 { Err(Error::usage("bad_decimals")) } else { Ok(i64::from(d)) };
    digits(side.decimals)?;
    if side.feeds.len() > 2 {
        return Err(Error::usage("at_most_two_feeds"));
    }
    let (sample, mut product) = side.vault.unwrap_or((U256::ONE, U256::ONE));
    if sample.is_zero() {
        return Err(Error::usage("bad_vault_rate"));
    }
    let mut sum = 0;
    for f in &side.feeds {
        sum += digits(f.decimals)?;
        product = product.times(f.answer.ok_or(Error::usage("missing_price"))?)?;
    }
    Ok((sample, sum, product))
}

/// The price of `base`, the collateral, in `quote`, the loan token.
///
/// # Errors
/// On a feed answer that the contract reads as negative, which comes before every other reason, a feed that was not
/// observed, more than two feeds, decimals out of range, a scale below one, a quote of zero, and a result that does not fit.
pub fn price(base: &Side, quote: &Side) -> Result<Price> {
    // A feed answers with an `int256`. The contract refuses a negative one, on either side.
    if base.feeds.iter().chain(&quote.feeds).any(|f| f.answer.is_some_and(|a| a > U256::MAX_SIGNED)) {
        return Err(Error::usage("invalid_price"));
    }
    let ((base_sample, base_digits, top), (quote_sample, quote_digits, low)) = (parts(base)?, parts(quote)?);
    let power = 36 + i64::from(quote.decimals) + quote_digits - i64::from(base.decimals) - base_digits;
    let power = u32::try_from(power).map_err(|_| Error::usage("scale_below_one"))?;
    if low.is_zero() {
        return Err(Error::usage("quote_is_zero"));
    }
    let scale = U256::ten_to(power)?;
    let scale_factor = down(scale, quote_sample, base_sample)?;
    // The last division keeps the full product, so only its result has to fit.
    let narrow = |x: BigInt| U256::narrow(&BigUint::try_from(x).unwrap_or_default());
    let price = narrow(scale_factor.big() * top.big() / low.big())?;
    let exact = Rat::new(scale.big() * quote_sample.big() * top.big(), base_sample.big() * low.big())?;
    let lost = if exact.is_zero() { Rat::zero() } else { (&exact - &Rat::int(price.big())).div(&exact)? * Rat::int(1_000_000_000) };
    Ok(Price { price, scale_factor, exact, lost_ppb: lost.round(Rounding::Ceil) })
}
