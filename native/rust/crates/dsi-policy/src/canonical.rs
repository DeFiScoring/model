//! Canonical JSON and digests. Every digest in DSI is over these bytes.
//!
//! The bytes are those of the legacy `src/lib/canonical.mjs`: keys in UTF-16
//! code-unit order, no whitespace, ECMAScript number text and string escapes.
//! One difference is on purpose: an integer that a double cannot hold exactly
//! is refused here. The legacy parser rounds it without a word.
use crate::error::{fail, DsiError, Kind};
use serde_json::{Map, Number, Value};
use sha2::{Digest, Sha256};

/// Largest integer that a JSON consumer may rely on, 2^53 - 1.
pub const MAX_SAFE: i64 = 9_007_199_254_740_991;
/// Deeper values are refused. The parser stops at the same depth.
pub const MAX_DEPTH: usize = 128;

pub fn sha256_hex(data: impl AsRef<[u8]>) -> String {
    use std::fmt::Write;
    Sha256::digest(data.as_ref()).iter().fold(String::with_capacity(64), |mut s, b| {
        let _ = write!(s, "{b:02x}");
        s
    })
}

fn number(n: &Number) -> Option<String> {
    // An integer is exact when its magnitude survives the way through a double.
    let exact = |magnitude: u128| (magnitude as f64) as u128 == magnitude;
    let f = if let Some(u) = n.as_u64() {
        if !exact(u.into()) {
            return None;
        }
        u as f64
    } else if let Some(i) = n.as_i64() {
        if !exact(i.unsigned_abs().into()) {
            return None;
        }
        i as f64
    } else {
        n.as_f64()?
    };
    f.is_finite().then(|| ryu_js::Buffer::new().format_finite(f).to_owned())
}

fn text(s: &str, out: &mut String) {
    out.push_str(&Value::from(s).to_string());
}

/// The keys of an object in the order of the canonical form.
fn sorted_keys(map: &Map<String, Value>) -> Vec<&String> {
    let mut keys: Vec<&String> = map.keys().collect();
    keys.sort_by(|a, b| a.encode_utf16().cmp(b.encode_utf16()));
    keys
}

fn write(v: &Value, out: &mut String, depth: usize) -> Result<(), DsiError> {
    if depth > MAX_DEPTH {
        return fail(Kind::Usage, "canonical_too_deep");
    }
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(n) => match number(n) {
            Some(s) => out.push_str(&s),
            None => return fail(Kind::Usage, "canonical_number_not_exact"),
        },
        Value::String(s) => text(s, out),
        Value::Array(list) => {
            out.push('[');
            for (i, x) in list.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write(x, out, depth + 1)?;
            }
            out.push(']');
        }
        Value::Object(map) => {
            out.push('{');
            for (i, k) in sorted_keys(map).into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                text(k, out);
                out.push(':');
                write(&map[k], out, depth + 1)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

/// Deterministic JSON text. Fails on what the text could not hold exactly.
pub fn canonical(v: &Value) -> Result<String, DsiError> {
    let mut out = String::new();
    write(v, &mut out, 0)?;
    Ok(out)
}

pub fn digest(v: &Value) -> Result<String, DsiError> {
    canonical(v).map(sha256_hex)
}

fn write_pretty(v: &Value, out: &mut String, depth: usize) -> Result<(), DsiError> {
    let line = |out: &mut String, depth: usize| {
        out.push('\n');
        out.push_str(&"  ".repeat(depth));
    };
    match v {
        Value::Array(l) if !l.is_empty() => {
            for (i, x) in l.iter().enumerate() {
                out.push(if i == 0 { '[' } else { ',' });
                line(out, depth + 1);
                write_pretty(x, out, depth + 1)?;
            }
            line(out, depth);
            out.push(']');
        }
        Value::Object(m) if !m.is_empty() => {
            // The legacy text puts keys that are array indexes first, by number.
            let mut keys = sorted_keys(m);
            keys.sort_by_key(|k| {
                k.parse::<u32>()
                    .ok()
                    .filter(|n| *n != u32::MAX && n.to_string() == **k)
                    .map_or((1, 0), |n| (0, n))
            });
            for (i, k) in keys.into_iter().enumerate() {
                out.push(if i == 0 { '{' } else { ',' });
                line(out, depth + 1);
                text(k, out);
                out.push_str(": ");
                write_pretty(&m[k], out, depth + 1)?;
            }
            line(out, depth);
            out.push('}');
        }
        x => write(x, out, depth)?,
    }
    Ok(())
}

/// Key-sorted, indented JSON for people.
pub fn pretty(v: &Value) -> Result<String, DsiError> {
    canonical(v)?;
    let mut out = String::new();
    write_pretty(v, &mut out, 0)?;
    out.push('\n');
    Ok(out)
}
