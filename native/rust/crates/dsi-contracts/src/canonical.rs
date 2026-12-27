//! Canonical JSON and digests. Every digest in DSI is over these bytes, and they are the bytes of the JavaScript version.
use std::cmp::Ordering;
use std::fmt::Write as _;

use serde_json::{Map, Number, Value};
use sha2::{Digest as _, Sha256};

use crate::error::{DsiError, Kind, Result};
use crate::json::MAX_SAFE_INTEGER;

/// Order by UTF-16 code units, as JavaScript compares text. It differs from the order of Rust above U+FFFF.
#[must_use]
pub fn compare(a: &str, b: &str) -> Ordering {
    a.encode_utf16().cmp(b.encode_utf16())
}

/// SHA-256 as 64 lowercase hexadecimal digits.
#[must_use]
pub fn sha256(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(64);
    for b in Sha256::digest(bytes) {
        let _ = write!(out, "{b:02x}");
    }
    out
}

/// Deterministic JSON: sorted names, no space.
///
/// # Errors
/// `usage` when a number was built in code and has no safe JSON form.
pub fn canonical(value: &Value) -> Result<String> {
    let mut out = String::new();
    write(value, &mut out)?;
    Ok(out)
}

/// The SHA-256 of the canonical JSON.
///
/// # Errors
/// See [`canonical`].
pub fn digest(value: &Value) -> Result<String> {
    Ok(sha256(canonical(value)?.as_bytes()))
}

fn write(value: &Value, out: &mut String) -> Result<()> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => out.push_str(&number(n)?),
        Value::String(s) => quote(s, out),
        Value::Array(list) => {
            out.push('[');
            for (i, v) in list.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write(v, out)?;
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut names: Vec<_> = map.iter().collect();
            names.sort_by(|a, b| compare(a.0, b.0));
            out.push('{');
            for (i, (name, v)) in names.into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                quote(name, out);
                out.push(':');
                write(v, out)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

fn quote(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\u{c}' => out.push_str("\\f"),
            '\r' => out.push_str("\\r"),
            c if c < ' ' => {
                let _ = write!(out, "\\u{:04x}", u32::from(c));
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

fn number(n: &Number) -> Result<String> {
    let unsafe_integer = || DsiError::new(Kind::Usage, "unsafe_integer");
    if let Some(i) = n.as_i64() {
        return if i.unsigned_abs() <= MAX_SAFE_INTEGER.unsigned_abs() { Ok(i.to_string()) } else { Err(unsafe_integer()) };
    }
    if n.is_u64() {
        return Err(unsafe_integer());
    }
    // Rust's own printer differs: of two shortest texts that are equally near it takes the larger one, ECMAScript the even one.
    n.as_f64().filter(|f| f.is_finite()).map(|f| ryu_js::Buffer::new().format(f).to_owned()).ok_or_else(|| DsiError::new(Kind::Usage, "number_out_of_range"))
}

/// JSON with sorted names, two spaces and a final line break, for files that people review in Git.
///
/// # Errors
/// See [`canonical`].
pub fn pretty(value: &Value) -> Result<String> {
    let mut out = String::new();
    indent(value, 0, &mut out)?;
    out.push('\n');
    Ok(out)
}

/// JavaScript puts names that are array indexes first, in the order of their numbers. The files in Git have that order.
fn names(map: &Map<String, Value>) -> Vec<(&String, &Value)> {
    let index = |s: &str| s.parse::<u32>().ok().filter(|n| *n < u32::MAX && n.to_string() == s);
    let mut list: Vec<_> = map.iter().collect();
    list.sort_by(|a, b| match (index(a.0), index(b.0)) {
        (Some(x), Some(y)) => x.cmp(&y),
        (Some(_), None) => Ordering::Less,
        (None, Some(_)) => Ordering::Greater,
        (None, None) => compare(a.0, b.0),
    });
    list
}

fn indent(value: &Value, level: usize, out: &mut String) -> Result<()> {
    let line = |out: &mut String, level: usize| {
        out.push('\n');
        out.push_str(&"  ".repeat(level));
    };
    match value {
        Value::Array(list) if !list.is_empty() => {
            out.push('[');
            for (i, v) in list.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                line(out, level + 1);
                indent(v, level + 1, out)?;
            }
            line(out, level);
            out.push(']');
        }
        Value::Object(map) if !map.is_empty() => {
            out.push('{');
            for (i, (name, v)) in names(map).into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                line(out, level + 1);
                quote(name, out);
                out.push_str(": ");
                indent(v, level + 1, out)?;
            }
            line(out, level);
            out.push('}');
        }
        other => write(other, out)?,
    }
    Ok(())
}
