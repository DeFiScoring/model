//! Exact amounts. An amount crosses a process or language boundary as text, never as a JSON number.

fn digits(s: &str) -> bool {
    !s.is_empty() && s.len() <= 78 && s.bytes().all(|b| b.is_ascii_digit())
}

fn whole(s: &str) -> bool {
    digits(s) && (s == "0" || !s.starts_with('0'))
}

/// `integer_string` of `exact.v1`: at most 78 digits, one spelling for each value.
#[must_use]
pub fn is_integer(s: &str) -> bool {
    s == "0" || {
        let s = s.strip_prefix('-').unwrap_or(s);
        s != "0" && whole(s)
    }
}

/// `decimal_string` of `exact.v1`: an integer, or a fraction that does not end in zero.
#[must_use]
pub fn is_decimal(s: &str) -> bool {
    let Some((left, right)) = s.split_once('.') else { return is_integer(s) };
    whole(left.strip_prefix('-').unwrap_or(left)) && digits(right) && !right.ends_with('0')
}

const UINT256_MAX: &str = "115792089237316195423570985008687907853269984665640564039457584007913129639935";

/// True for a contract amount from 0 to 2^256 - 1.
#[must_use]
pub fn is_uint256(s: &str) -> bool {
    whole(s) && (s.len() < UINT256_MAX.len() || (s.len() == UINT256_MAX.len() && s <= UINT256_MAX))
}
