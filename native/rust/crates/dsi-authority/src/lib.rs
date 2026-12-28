//! The authority of DSI: deny by default, durable, and the only place that
//! decides. Other programs ask it through the process protocol.
#[cfg(test)]
extern crate self as dsi_authority;

pub mod broker;
pub mod command;
pub mod copy;
pub mod fault;
pub mod ledger;
pub mod service;
pub mod side_files;
pub mod store;
