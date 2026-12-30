//! Does dated assurance still cover the code in force?
//!
//! Published records only. Nothing here contacts a contract, and no answer says
//! that a protocol is safe. See `migration/domain/monitoring/README.md`.
pub mod adapter;
pub mod checklist;
pub mod completeness;
pub mod evaluate;
pub mod proxy;
pub mod records;

pub use completeness::project;
pub use dsi_replay::{Error, Kind, Result};
pub use evaluate::evaluate;
