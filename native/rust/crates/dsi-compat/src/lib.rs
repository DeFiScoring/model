//! The compatibility lock of the website: an inventory of its interfaces, pinned by digest and built from Git objects
//! only. Nothing of the website is imported, executed or copied.
mod build;
mod gate;
mod map;
mod render;

pub use build::{build_lock, drift};
pub use gate::{import_gate, review_subject};
pub use map::{Capability, Map, PullRequest, Related};
pub use render::render_matrix;

/// Number of capabilities in the map of the website.
pub const CAPABILITY_COUNT: usize = 72;
/// The states of a capability.
pub const STATES: [&str; 4] = ["implemented", "provisional", "unmerged", "missing"];
