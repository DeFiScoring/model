//! Reads JSON without a silent change.
//!
//! [`parse`] is for every new document. It refuses what another reader could understand in a different way.
//! [`parse_legacy`] reads a stored document as the JavaScript version did. Use it only to repeat an old digest.
use serde_json::{Map, Number, Value};

use crate::error::{DsiError, Kind, Result};

/// The largest integer that every language of this repository can hold in a JSON number.
pub const MAX_SAFE_INTEGER: i64 = 9_007_199_254_740_991;
/// Deepest nesting of arrays and objects.
pub const MAX_DEPTH: usize = 64;
/// Largest document in bytes.
pub const MAX_BYTES: usize = 64 * 1024 * 1024;

/// Reads one JSON document. It refuses duplicate names, unsafe integers, numbers that lose digits, lone surrogates,
/// a byte order mark, bytes that are not UTF-8, deep nesting and text after the document.
///
/// # Errors
/// `usage` with the reason.
pub fn parse(bytes: &[u8]) -> Result<Value> {
    read(bytes, false, MAX_DEPTH)
}

/// Reads one JSON document as `JSON.parse` does: the last of two equal names wins and a number becomes the nearest
/// double. It still refuses a lone surrogate, because Rust text cannot hold one.
///
/// # Errors
/// `usage` with the reason.
pub fn parse_legacy(bytes: &[u8]) -> Result<Value> {
    read(bytes, true, 512)
}

fn no<T>(code: &str) -> Result<T> {
    Err(DsiError::new(Kind::Usage, code))
}

fn read(bytes: &[u8], legacy: bool, depth: usize) -> Result<Value> {
    if bytes.len() > MAX_BYTES {
        return no("document_too_large");
    }
    let Ok(text) = std::str::from_utf8(bytes) else { return no("invalid_utf8") };
    if text.starts_with('\u{feff}') {
        return no("byte_order_mark");
    }
    let mut p = Parser { text, at: 0, legacy, left: depth };
    let value = p.value()?;
    p.space();
    if p.at == text.len() { Ok(value) } else { no("malformed_json") }
}

struct Parser<'a> {
    text: &'a str,
    at: usize,
    legacy: bool,
    left: usize,
}

impl Parser<'_> {
    fn peek(&self) -> Option<u8> {
        self.text.as_bytes().get(self.at).copied()
    }

    fn space(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.at += 1;
        }
    }

    fn take(&mut self, want: u8) -> bool {
        let found = self.peek() == Some(want);
        self.at += usize::from(found);
        found
    }

    fn word(&mut self, word: &str, value: Value) -> Result<Value> {
        if !self.text[self.at..].starts_with(word) {
            return no("malformed_json");
        }
        self.at += word.len();
        Ok(value)
    }

    fn value(&mut self) -> Result<Value> {
        self.space();
        match self.peek() {
            Some(b'{') => self.nested(Self::object),
            Some(b'[') => self.nested(Self::array),
            Some(b'"') => Ok(Value::String(self.string()?)),
            Some(b't') => self.word("true", Value::Bool(true)),
            Some(b'f') => self.word("false", Value::Bool(false)),
            Some(b'n') => self.word("null", Value::Null),
            Some(b'-' | b'0'..=b'9') => self.number(),
            _ => no("malformed_json"),
        }
    }

    fn nested(&mut self, read: fn(&mut Self) -> Result<Value>) -> Result<Value> {
        if self.left == 0 {
            return no("nested_too_deep");
        }
        self.left -= 1;
        self.at += 1;
        let value = read(self);
        self.left += 1;
        value
    }

    fn array(&mut self) -> Result<Value> {
        let mut out = Vec::new();
        self.space();
        if self.take(b']') {
            return Ok(Value::Array(out));
        }
        loop {
            out.push(self.value()?);
            self.space();
            if self.take(b']') {
                return Ok(Value::Array(out));
            }
            if !self.take(b',') {
                return no("malformed_json");
            }
        }
    }

    fn object(&mut self) -> Result<Value> {
        let mut out = Map::new();
        self.space();
        if self.take(b'}') {
            return Ok(Value::Object(out));
        }
        loop {
            self.space();
            if self.peek() != Some(b'"') {
                return no("malformed_json");
            }
            let name = self.string()?;
            self.space();
            if !self.take(b':') {
                return no("malformed_json");
            }
            let value = self.value()?;
            if out.insert(name, value).is_some() && !self.legacy {
                return no("duplicate_name");
            }
            self.space();
            if self.take(b'}') {
                return Ok(Value::Object(out));
            }
            if !self.take(b',') {
                return no("malformed_json");
            }
        }
    }

    fn string(&mut self) -> Result<String> {
        self.at += 1;
        let mut out = String::new();
        loop {
            let rest = &self.text[self.at..];
            let Some(stop) = rest.bytes().position(|b| b == b'"' || b == b'\\' || b < 0x20) else { return no("malformed_json") };
            out.push_str(&rest[..stop]);
            self.at += stop + 1;
            match rest.as_bytes()[stop] {
                b'"' => return Ok(out),
                b'\\' => out.push(self.escape()?),
                _ => return no("malformed_json"),
            }
        }
    }

    fn escape(&mut self) -> Result<char> {
        let c = self.peek();
        self.at += 1;
        Ok(match c {
            Some(c @ (b'"' | b'\\' | b'/')) => char::from(c),
            Some(b'b') => '\u{8}',
            Some(b'f') => '\u{c}',
            Some(b'n') => '\n',
            Some(b'r') => '\r',
            Some(b't') => '\t',
            Some(b'u') => {
                let first = self.unit()?;
                let mut code = u32::from(first);
                if (0xd800..0xdc00).contains(&first) {
                    if !(self.take(b'\\') && self.take(b'u')) {
                        return no("lone_surrogate");
                    }
                    let second = self.unit()?;
                    if !(0xdc00..0xe000).contains(&second) {
                        return no("lone_surrogate");
                    }
                    code = 0x10000 + ((code - 0xd800) << 10) + (u32::from(second) - 0xdc00);
                }
                match char::from_u32(code) {
                    Some(c) => c,
                    None => return no("lone_surrogate"),
                }
            }
            _ => return no("malformed_json"),
        })
    }

    fn unit(&mut self) -> Result<u16> {
        let digits = self.text.as_bytes().get(self.at..self.at + 4).filter(|d| d.iter().all(u8::is_ascii_hexdigit));
        let Some(value) = digits.and_then(|d| std::str::from_utf8(d).ok()).and_then(|d| u16::from_str_radix(d, 16).ok()) else {
            return no("malformed_json");
        };
        self.at += 4;
        Ok(value)
    }

    fn digits(&mut self) -> usize {
        let from = self.at;
        while matches!(self.peek(), Some(b'0'..=b'9')) {
            self.at += 1;
        }
        self.at - from
    }

    fn number(&mut self) -> Result<Value> {
        let from = self.at;
        self.take(b'-');
        let lead = self.at;
        let whole = self.digits();
        if whole == 0 || (whole > 1 && self.text.as_bytes()[lead] == b'0') {
            return no("malformed_json");
        }
        if self.take(b'.') && self.digits() == 0 {
            return no("malformed_json");
        }
        let mantissa = &self.text[lead..self.at];
        if self.take(b'e') || self.take(b'E') {
            let _ = self.take(b'+') || self.take(b'-');
            if self.digits() == 0 {
                return no("malformed_json");
            }
        }
        let Ok(value) = self.text[from..self.at].parse::<f64>() else { return no("malformed_json") };
        if !value.is_finite() {
            return no("number_out_of_range");
        }
        if !self.legacy {
            check_exact(value, mantissa)?;
        }
        number(value)
    }
}

/// Refuses a number that would come back with another value.
fn check_exact(value: f64, mantissa: &str) -> Result<()> {
    if value.fract() == 0.0 && value.abs() > 9_007_199_254_740_991.0 {
        return no("unsafe_integer");
    }
    let digits: String = mantissa.chars().filter(char::is_ascii_digit).collect();
    let significant = digits.trim_matches('0');
    if value == 0.0 && !significant.is_empty() {
        return no("number_out_of_range");
    }
    // Every double has a spelling with at most 17 digits. More digits than that are lost.
    if significant.len() > 17 { no("inexact_number") } else { Ok(()) }
}

/// A whole number in the safe range is held as an integer, so `1.0` and `1` are the same value, as in the contracts.
#[allow(clippy::cast_possible_truncation, clippy::cast_precision_loss)]
fn number(value: f64) -> Result<Value> {
    if value.fract() == 0.0 && value.abs() <= MAX_SAFE_INTEGER as f64 {
        return Ok(Value::from(value as i64));
    }
    Number::from_f64(value).map_or_else(|| no("number_out_of_range"), |n| Ok(Value::Number(n)))
}
