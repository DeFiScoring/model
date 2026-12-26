//! The pure rules of the DSI authority: canonical bytes, contract checks, the
//! capability policy, registered identities, signatures and path rules.
//!
//! Nothing here keeps state, opens a connection or decides alone. The crate
//! `dsi-authority` combines these rules with the durable record of what was
//! used, withdrawn or stopped. No other program may decide in its place.
pub mod approval;
pub mod canonical;
pub mod contracts;
pub mod decision;
pub mod denials;
pub mod envelope;
pub mod error;
pub mod json;
pub mod paths;
pub mod policy;
pub mod principals;
pub mod redaction;
pub mod shapes;
pub mod signing;
pub mod time;
pub mod trust;
pub mod untrusted;
