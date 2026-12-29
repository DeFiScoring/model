//! What an operator does when something is lost, damaged or wrong: stop everything, save and restore the local state, and
//! move it from the JavaScript version to this one. Stopping needs no approval. Starting again always needs a person.
//!
//! A backup never holds the anchor, a watermark, a signing key or the blind store. The anchor decides what a restored copy may
//! still do, so it has to survive separately.
pub mod backup;
pub mod command;
pub mod emergency;
pub mod evidence;
pub mod files;
pub mod first_run;
mod inspect;
pub mod migrate;

use dsi_contracts::error::{DsiError, Kind};

/// Called with the name of a step that has just ended. Drills interrupt the work there.
pub type Hook<'a> = &'a dyn Fn(&str);
/// For work that nobody interrupts.
pub fn undisturbed(_: &str) {}

pub(crate) fn refused(code: &str) -> DsiError {
    DsiError::new(Kind::Refused, code)
}
pub(crate) fn drift(code: &str) -> DsiError {
    DsiError::new(Kind::Drift, code)
}
pub(crate) fn no<T>(code: &str) -> dsi_contracts::error::Result<T> {
    Err(refused(code))
}
