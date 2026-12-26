//! What every part of DSI shares: the contracts in `contracts/`, canonical bytes, digests, typed errors and the
//! protocol between processes. The known answers are in `migration/contracts/vectors/`.
pub mod canonical;
pub mod contract;
pub mod envelope;
pub mod error;
pub mod exact;
pub mod json;
pub mod process;
pub mod schema;
pub mod state;
pub mod time;

pub use canonical::{canonical, compare, digest, pretty, sha256};
pub use error::{DsiError, Kind, Result};
pub use serde_json::{Map, Value};
