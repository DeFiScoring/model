//! Risk calculations on stated inputs: protocol mechanics, shared exposure,
//! executable depth, liquidation cascades, clearing in a network of debts, and
//! stresses on an invented system.
//!
//! Amounts are exact. Floating point is used only for statistical estimates,
//! in [`estimators`] and [`hypotheses`]. Nothing here is a score, a grade or
//! the probability of a real event. Where the inputs do not fix an answer, the
//! result is a range or an abstention with its reason.
pub mod calculation;
pub mod cascade;
pub mod catalog;
pub mod comparison;
pub mod contagion;
pub mod estimators;
pub mod exposure;
pub mod forced_selling;
pub mod hypotheses;
pub mod laboratory;
pub mod liquidity;
pub mod measures;
pub mod mechanics;
pub mod scenario;

pub use dsi_finance::U256;
pub use dsi_replay::{Error, Kind, Result};

use dsi_replay::rational::Rat;
use num_bigint::BigInt;
use serde::de::Error as _;
use serde::{Deserialize, Deserializer, Serializer};
use serde_json::Value;

pub(crate) fn need(ok: bool, code: &'static str) -> Result<()> {
    if ok { Ok(()) } else { Err(Error::usage(code)) }
}
/// Whether this is a fraction from 0 to 1.
pub(crate) fn one_or_less(x: &Rat) -> bool {
    !x.is_negative() && *x <= Rat::one()
}
/// Reads typed input. What does not have the stated form is refused, and nothing is filled in.
///
/// # Errors
/// When a field is missing, unknown or malformed.
pub fn read<T: for<'de> Deserialize<'de>>(input: &Value) -> Result<T> {
    T::deserialize(input).map_err(|e| Error::usage("malformed_input").with(e.to_string()))
}
/// A result as JSON.
pub(crate) fn write(x: &impl serde::Serialize) -> Result<Value> {
    serde_json::to_value(x).map_err(|e| Error::usage("result_not_json").with(e.to_string()))
}
pub(crate) fn text<S: Serializer>(x: &BigInt, s: S) -> std::result::Result<S::Ok, S::Error> {
    s.collect_str(x)
}
pub(crate) fn text_or_null<S: Serializer>(x: &Option<BigInt>, s: S) -> std::result::Result<S::Ok, S::Error> {
    match x {
        Some(x) => text(x, s),
        None => s.serialize_none(),
    }
}
pub(crate) fn big<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<BigInt, D::Error> {
    let r = Rat::deserialize(d)?;
    if r.denom() == &BigInt::from(1) { Ok(r.numer().clone()) } else { Err(D::Error::custom("whole_number_required")) }
}
