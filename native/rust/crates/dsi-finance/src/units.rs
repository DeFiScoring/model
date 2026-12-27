//! Token amounts as integers. A change of decimals always names its direction.
//! A value that does not fit is refused, and never cut in silence.
use crate::u256::{Direction, U256, mul_div};
use dsi_replay::{Error, Result};

fn unit(decimals: u32) -> Result<U256> {
    U256::ten_to(decimals).map_err(|_| Error::usage("bad_decimals"))
}
/// `a * b / c`. Without a direction it has to be exact.
fn exact_or(a: U256, b: U256, c: U256, direction: Option<Direction>) -> Result<U256> {
    if direction.is_none() && !a.times(b)?.div_rem(c)?.1.is_zero() {
        return Err(Error::usage("inexact_amount"));
    }
    mul_div(a, b, c, direction.unwrap_or(Direction::Floor))
}

/// `1.5` with 6 decimals is 1500000. More digits than the token has need a direction.
///
/// # Errors
/// On text in another form, an inexact amount without a direction, and an amount that does not fit.
pub fn to_units(text: &str, decimals: u32, direction: Option<Direction>) -> Result<U256> {
    let unit = unit(decimals)?;
    let bad = Error::usage("bad_amount");
    let (whole, fraction) = text.split_once('.').map_or((text, None), |(w, f)| (w, Some(f)));
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    if !digits(whole) || (whole.len() > 1 && whole.starts_with('0')) || fraction.is_some_and(|f| !digits(f)) {
        return Err(bad);
    }
    // Zeros at the end say nothing. Without them a long exact amount still fits.
    let fraction = fraction.unwrap_or("").trim_end_matches('0');
    let all = format!("{whole}{fraction}");
    let n = U256::parse(Some(all.trim_start_matches('0')).filter(|s| !s.is_empty()).unwrap_or("0"))?;
    let scale = u32::try_from(fraction.len()).ok().and_then(|n| U256::ten_to(n).ok()).ok_or(Error::usage("u256_overflow"))?;
    exact_or(n, unit, scale, direction)
}
/// The shortest decimal text of an amount.
///
/// # Errors
/// On more than 77 decimals.
pub fn from_units(units: U256, decimals: u32) -> Result<String> {
    let (whole, rest) = units.div_rem(unit(decimals)?)?;
    let width = decimals as usize;
    let fraction = format!("{rest:0>width$}");
    let fraction = fraction.trim_end_matches('0');
    Ok(if rest.is_zero() { whole.to_string() } else { format!("{whole}.{fraction}") })
}
/// Moves an amount from one number of decimals to another. Losing digits needs a direction.
///
/// # Errors
/// On an inexact change without a direction, and on an amount that does not fit.
pub fn rescale(units: U256, from: u32, to: u32, direction: Option<Direction>) -> Result<U256> {
    exact_or(units, unit(to)?, unit(from)?, direction)
}
