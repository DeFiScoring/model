//! Small checks for values that have no shared contract.
use dsi_contracts::contract::problems;
use dsi_contracts::json::MAX_SAFE_INTEGER as MAX_SAFE;
use serde_json::Value;

fn hex(s: &str, len: usize) -> bool {
    s.len() == len && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}
/// A SHA-256 in lowercase hexadecimal.
pub fn is_digest(s: &str) -> bool {
    hex(s, 64)
}
/// A full commit ID in lowercase hexadecimal.
pub fn is_revision(s: &str) -> bool {
    hex(s, 40)
}
/// `^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$`, at most 128 characters.
pub fn is_id(s: &str) -> bool {
    let mut parts = s.split(['.', '_', ':', '-']);
    let first = parts.next().unwrap_or("");
    s.len() <= 128
        && first.starts_with(|c: char| c.is_ascii_lowercase())
        && first.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        && parts.all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_alphanumeric()))
}
/// `^[a-z][a-z0-9_]{0,79}$`
pub fn is_reason(s: &str) -> bool {
    s.len() <= 80 && s.starts_with(|c: char| c.is_ascii_lowercase()) && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}
/// `owner/name` of a repository.
pub fn is_repo(s: &str) -> bool {
    let Some((owner, name)) = s.split_once('/') else { return false };
    (1..=39).contains(&owner.len())
        && !owner.starts_with('-')
        && owner.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        && (1..=100).contains(&name.len())
        && !name.starts_with(['.', '-'])
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

/// A whole number that is exact everywhere. `1.0` is the integer 1, as in JSON Schema.
pub fn as_integer(v: &Value) -> Option<i64> {
    let n = match v {
        Value::Number(n) => n,
        _ => return None,
    };
    let i = match n.as_i64() {
        Some(i) => i,
        None => {
            let f = n.as_f64()?;
            if f.fract() != 0.0 || f.abs() > MAX_SAFE as f64 {
                return None;
            }
            f as i64
        }
    };
    (-MAX_SAFE..=MAX_SAFE).contains(&i).then_some(i)
}
/// A whole number that is not negative and exact everywhere.
pub fn as_count(v: &Value) -> Option<i64> {
    as_integer(v).filter(|n| *n >= 0)
}
/// True when the number is not negative and exact everywhere.
pub fn is_count(n: i64) -> bool {
    (0..=MAX_SAFE).contains(&n)
}
/// An object with exactly these names.
pub fn has_exact_keys(v: &Value, keys: &[&str]) -> bool {
    v.as_object().is_some_and(|o| o.len() == keys.len() && keys.iter().all(|k| o.contains_key(*k)))
}
/// A list that holds only text.
pub fn strings(v: &Value) -> Option<Vec<&str>> {
    v.as_array()?.iter().map(Value::as_str).collect()
}
/// No number is a whole number that some reader would round.
fn exact(v: &Value) -> bool {
    match v {
        Value::Number(n) => n.as_f64().is_some_and(|f| f.fract() != 0.0) || as_integer(v).is_some(),
        Value::Array(l) => l.iter().all(exact),
        Value::Object(o) => o.values().all(exact),
        _ => true,
    }
}
/// True when the value satisfies this shared contract, such as `permission` or `decision`. The schema language has no
/// limit for whole numbers, so that is asked here.
pub fn valid(contract: &str, v: &Value) -> bool {
    problems(contract, v).is_ok_and(|p| p.is_empty()) && exact(v)
}
/// The SHA-256 of a text. It stands for the text in the audit.
pub fn hash(text: &str) -> String {
    dsi_contracts::sha256(text.as_bytes())
}
