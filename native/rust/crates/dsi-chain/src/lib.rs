//! What a chain says, and how sure that is.
//!
//! Everything here works on recorded messages. Nothing contacts a provider,
//! holds a key or sends a transaction. Every network is research only: support
//! in this crate means that a recorded history can be replayed under the
//! network's own rules, and never that a network is admitted to production.
pub mod finality;
pub mod fleet;
pub mod history;
pub mod infrastructure;
pub mod message;
pub mod profiles;
pub mod providers;
pub mod recovery;
pub mod replay;
pub mod source;

pub use dsi_replay::{Error, Kind, Result};

pub(crate) use dsi_replay::canonical::whole;
use serde_json::Value;

/// A text that is not empty.
pub(crate) fn word(v: Option<&Value>) -> Option<&str> {
    v.and_then(Value::as_str).filter(|s| !s.is_empty())
}
