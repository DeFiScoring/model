//! One door to the calculations of the domain crates, for programs in another language.
//!
//! A caller names a method of the [`catalog`], states what it knows and from which evidence, and gets the result of the
//! existing engine with a [`receipt`](calculate::Calculated). No formula is in this crate: every number comes from
//! `dsi-chain`, `dsi-finance`, `dsi-risk` or `dsi-assurance`. It reads no network, starts no program and takes no path,
//! address or command from a message. A result is evidence for a person. It is no score, grade, probability or approval.
pub mod calculate;
pub mod call;
pub mod catalog;
pub mod command;
mod methods;
pub mod proxy_replay;
pub mod service;
