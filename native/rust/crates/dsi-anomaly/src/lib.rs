//! Did the protocol or chain really change, or is the data wrong, late,
//! repeated or incomplete?
//!
//! ```text
//! records -> validate -> order by known time -> state per subject -> one verdict per tick -> restate after a correction
//!                                     calibration (frozen before the first decision) ^
//! ```
//!
//! Every verdict at time T uses only what was known at T, names its evidence,
//! and abstains when a rival explanation cannot be ruled out. Levels are exact
//! integers and limits are rounded exactly, so no result depends on a machine.
//! The definitions and the measurements are in `migration/domain/monitoring/`.
//!
//! Nothing here reads a file, a clock, the network or unseeded randomness.
pub mod adapters;
pub mod availability;
pub mod bench;
pub mod calibrate;
pub mod classify;
pub mod command;
pub mod config;
pub mod engine;
pub mod evaluate;
pub mod observation;
pub mod robust;
pub mod state;
pub mod synthetic;

pub use dsi_replay::{Error, Kind, Result};
