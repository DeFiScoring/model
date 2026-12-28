//! Lending arithmetic for named contract releases, in the integers that the
//! contract uses, and next to it the exact value as a fraction.
//!
//! These are research calculations. Nothing here is a score, a grade or a
//! credit decision, and nothing contacts a chain. A price or balance that was
//! not read is never counted as zero.
pub mod aave_rates;
pub mod boundary;
pub mod comet;
pub mod events;
pub mod interest;
pub mod morpho;
pub mod morpho_oracle;
pub mod observed;
pub mod position;
pub mod release;
pub mod seizure;
pub mod u256;
pub mod units;

pub use dsi_replay::{Error, Kind, Result};
pub use u256::U256;
