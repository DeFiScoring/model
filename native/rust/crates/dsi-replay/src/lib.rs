//! The parts that every DSI domain calculation shares: exact rational numbers,
//! canonical bytes and digests, strict UTC time, a seeded generator, and the
//! ledger that says what correct ingestion must leave behind.
//!
//! Nothing here reads a file, a clock, the network or unseeded randomness.
//! Time is always a parameter.

pub mod cache;
pub mod canonical;
mod error;
pub mod evidence;
pub mod faults;
pub mod ledger;
pub mod prng;
pub mod rational;

pub use error::{Error, Kind, Result};
