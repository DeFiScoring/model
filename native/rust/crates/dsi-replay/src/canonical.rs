//! Canonical JSON and digests of [`dsi_contracts`], with the errors of this crate.
use crate::{Error, Result};
use dsi_contracts::json::MAX_SAFE_INTEGER;
pub use dsi_contracts::sha256;
use serde_json::Value;
use std::cmp::Ordering;

/// Largest integer that JSON readers in all DSI languages hold exactly.
pub const MAX_SAFE: i64 = MAX_SAFE_INTEGER;

/// Whether every reader holds this integer exactly.
#[must_use]
pub const fn is_safe(i: i64) -> bool {
    -MAX_SAFE <= i && i <= MAX_SAFE
}

/// A whole number that every reader holds exactly. `1.0` is one, as for every reader of the old records.
#[must_use]
#[allow(clippy::cast_possible_truncation, clippy::cast_precision_loss)] // guarded by the range
pub fn whole(v: &Value) -> Option<i64> {
    let exact = |x: f64| (x.fract() == 0.0 && x.abs() <= MAX_SAFE as f64).then_some(x as i64);
    v.as_i64().or_else(|| v.as_f64().and_then(exact)).filter(|i| is_safe(*i))
}

/// Order by UTF-16 code units, which is the key order of every digest.
#[must_use]
pub fn compare(a: &str, b: &str) -> Ordering {
    if a.is_ascii() && b.is_ascii() { a.cmp(b) } else { dsi_contracts::compare(a, b) }
}

/// Deterministic JSON: sorted keys, no whitespace.
///
/// # Errors
/// On an integer that not every reader holds exactly.
pub fn canonical(value: &Value) -> Result<String> {
    dsi_contracts::canonical(value).map_err(|e| Error { kind: e.kind, code: "number_not_canonical", detail: Some(e.code) })
}

/// SHA-256 of the canonical bytes.
///
/// # Errors
/// As [`canonical`].
pub fn digest(value: &Value) -> Result<String> {
    Ok(sha256(canonical(value)?.as_bytes()))
}

/// Appends a string as canonical JSON. For text that is built piece by piece.
pub fn write_str(out: &mut String, s: &str) {
    if s.bytes().all(|b| b >= b' ' && b != b'"' && b != b'\\') {
        out.push('"');
        out.push_str(s);
        out.push('"');
    } else {
        out.push_str(&dsi_contracts::canonical(&Value::from(s)).unwrap_or_default()); // text always has a canonical form
    }
}
