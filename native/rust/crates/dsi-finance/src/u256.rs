//! Unsigned integers of 256 bits, as a contract holds them. An operation that
//! does not fit is refused, where a contract would revert. Nothing wraps, and
//! nothing is rounded without a named direction.
use dsi_replay::{Error, Result};
use num_bigint::{BigInt, BigUint};
use std::fmt;

/// An integer from 0 to 2^256 - 1. Limbs run from low to high.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Default)]
pub struct U256([u64; 4]);

/// 10^18, the scale of most factors and ratios.
pub const WAD: U256 = U256::new(1_000_000_000_000_000_000);
/// 10^27, the scale of Aave indices and rates.
pub const RAY: U256 = U256::new(1_000_000_000_000_000_000_000_000_000);
/// Basis points in one.
pub const BPS: U256 = U256::new(10_000);
/// Seconds in the year that every supported rate uses.
pub const YEAR_SECONDS: U256 = U256::new(31_536_000);

/// The direction of a division.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Direction {
    /// Down.
    Floor,
    /// Up.
    Ceil,
    /// To the nearest, a tie up. Adds `floor(c / 2)` first, as contracts do.
    HalfUp,
}

const OVERFLOW: Error = Error::usage("u256_overflow");

impl U256 {
    /// Zero.
    pub const ZERO: Self = Self([0; 4]);
    /// One.
    pub const ONE: Self = Self([1, 0, 0, 0]);
    /// 2^256 - 1.
    pub const MAX: Self = Self([u64::MAX; 4]);
    /// The largest `int256`, 2^255 - 1.
    pub const MAX_SIGNED: Self = Self([u64::MAX, u64::MAX, u64::MAX, u64::MAX >> 1]);

    /// A value that fits 128 bits.
    #[must_use]
    #[allow(clippy::cast_possible_truncation)] // the two halves, on purpose
    pub const fn new(x: u128) -> Self {
        Self([x as u64, (x >> 64) as u64, 0, 0])
    }
    /// The value, when it fits 128 bits.
    #[must_use]
    pub const fn small(self) -> Option<u128> {
        let [a, b, c, d] = self.0;
        if c | d == 0 { Some(a as u128 | (b as u128) << 64) } else { None }
    }
    /// Whether this is 0.
    #[must_use]
    pub const fn is_zero(self) -> bool {
        let [a, b, c, d] = self.0;
        a | b | c | d == 0
    }
    /// `10^n`.
    ///
    /// # Errors
    /// Above 77, because 10^78 does not fit.
    pub fn ten_to(n: u32) -> Result<Self> {
        if n > 77 {
            return Err(OVERFLOW);
        }
        let power = |n: u32| Self::new(10_u128.pow(n));
        power(n.min(38)).times(power((n - n.min(38)).min(38)))?.times(power(n - n.min(76)))
    }
    /// Reads plain decimal digits without a sign or leading zeros.
    ///
    /// # Errors
    /// `expected_uint_string` for another form, `u256_overflow` for a larger number.
    pub fn parse(s: &str) -> Result<Self> {
        if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) || (s.len() > 1 && s.starts_with('0')) {
            return Err(Error::usage("expected_uint_string"));
        }
        let mut out = Self::ZERO;
        for part in s.as_bytes().chunks(19) {
            let digits = part.iter().fold(0, |n, b| n * 10 + u128::from(b - b'0'));
            let scale = part.iter().fold(1, |n: u128, _| n * 10);
            out = out.times(Self::new(scale))?.plus(Self::new(digits))?;
        }
        Ok(out)
    }
    /// The sum.
    ///
    /// # Errors
    /// When it does not fit.
    pub fn plus(self, o: Self) -> Result<Self> {
        let (mut out, mut carry) = ([0; 4], false);
        for (x, (a, b)) in out.iter_mut().zip(self.0.into_iter().zip(o.0)) {
            let (s, c) = a.overflowing_add(b);
            let (s, d) = s.overflowing_add(u64::from(carry));
            (*x, carry) = (s, c || d);
        }
        if carry { Err(OVERFLOW) } else { Ok(Self(out)) }
    }
    /// The difference.
    ///
    /// # Errors
    /// When it is below zero.
    pub fn minus(self, o: Self) -> Result<Self> {
        let (mut out, mut borrow) = ([0; 4], false);
        for (x, (a, b)) in out.iter_mut().zip(self.0.into_iter().zip(o.0)) {
            let (s, c) = a.overflowing_sub(b);
            let (s, d) = s.overflowing_sub(u64::from(borrow));
            (*x, borrow) = (s, c || d);
        }
        if borrow { Err(Error::usage("u256_underflow")) } else { Ok(Self(out)) }
    }
    /// The difference, or zero when it would be below zero.
    #[must_use]
    pub fn minus_or_zero(self, o: Self) -> Self {
        self.minus(o).unwrap_or(Self::ZERO)
    }
    /// The product.
    ///
    /// # Errors
    /// When it does not fit.
    #[allow(clippy::cast_possible_truncation)] // the low half of a product
    pub fn times(self, o: Self) -> Result<Self> {
        let mut out = [0_u64; 8];
        for (i, a) in self.0.into_iter().enumerate() {
            let mut carry = 0_u128;
            for (j, b) in o.0.into_iter().enumerate() {
                let x = u128::from(a) * u128::from(b) + u128::from(out[i + j]) + carry;
                out[i + j] = x as u64;
                carry = x >> 64;
            }
            out[i + 4] = carry as u64;
        }
        let [a, b, c, d, high @ ..] = out;
        if high == [0; 4] { Ok(Self([a, b, c, d])) } else { Err(OVERFLOW) }
    }
    /// Quotient, rounded down, and remainder.
    ///
    /// # Errors
    /// On a division by zero.
    pub fn div_rem(self, o: Self) -> Result<(Self, Self)> {
        if o.is_zero() {
            return Err(Error::usage("division_by_zero"));
        }
        if let (Some(a), Some(b)) = (self.small(), o.small()) {
            return Ok((Self::new(a / b), Self::new(a % b)));
        }
        if let [d, 0, 0, 0] = o.0 {
            return Ok(self.div_limb(d));
        }
        let (a, b) = (self.wide(), o.wide());
        let q = &a / &b;
        let r = a - &q * b;
        Ok((Self::narrow(&q)?, Self::narrow(&r)?))
    }
    /// The quotient, rounded down.
    ///
    /// # Errors
    /// On a division by zero.
    pub fn over(self, o: Self) -> Result<Self> {
        Ok(self.div_rem(o)?.0)
    }
    #[allow(clippy::cast_possible_truncation)] // a remainder is below one limb, so each quotient fits
    fn div_limb(self, d: u64) -> (Self, Self) {
        let (mut q, mut r) = ([0; 4], 0_u128);
        for (i, limb) in self.0.into_iter().enumerate().rev() {
            let x = r << 64 | u128::from(limb);
            q[i] = (x / u128::from(d)) as u64;
            r = x % u128::from(d);
        }
        (Self(q), Self::new(r))
    }
    fn wide(self) -> BigUint {
        let half = |lo: u64, hi: u64| u128::from(lo) | u128::from(hi) << 64;
        let [a, b, c, d] = self.0;
        (BigUint::from(half(c, d)) << 128u32) | BigUint::from(half(a, b))
    }
    /// The same number without a limit.
    #[must_use]
    pub fn big(self) -> BigInt {
        self.wide().into()
    }
    /// A number that has no limit yet.
    ///
    /// # Errors
    /// When it does not fit.
    pub fn narrow(x: &BigUint) -> Result<Self> {
        let digits = x.to_u64_digits();
        let mut out = [0; 4];
        out.get_mut(..digits.len()).ok_or(OVERFLOW)?.copy_from_slice(&digits);
        Ok(Self(out))
    }
}

impl Ord for U256 {
    fn cmp(&self, o: &Self) -> std::cmp::Ordering {
        self.0.iter().rev().cmp(o.0.iter().rev())
    }
}
impl PartialOrd for U256 {
    fn partial_cmp(&self, o: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(o))
    }
}
impl From<u64> for U256 {
    fn from(x: u64) -> Self {
        Self::new(x.into())
    }
}
impl From<u128> for U256 {
    fn from(x: u128) -> Self {
        Self::new(x)
    }
}
impl fmt::Display for U256 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(x) = self.small() {
            return f.pad_integral(true, "", &x.to_string());
        }
        const TEN_19: u64 = 10_000_000_000_000_000_000;
        let (mut left, mut parts) = (*self, vec![]);
        while !left.is_zero() {
            let (q, r) = left.div_limb(TEN_19);
            parts.push(r.0[0]);
            left = q;
        }
        let mut text = String::with_capacity(78);
        for (i, p) in parts.iter().rev().enumerate() {
            text.push_str(&if i == 0 { p.to_string() } else { format!("{p:019}") });
        }
        f.pad_integral(true, "", &text)
    }
}
impl fmt::Debug for U256 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Display::fmt(self, f)
    }
}

/// `a * b / c` in the given direction.
///
/// # Errors
/// On a division by zero, and when the product does not fit.
pub fn mul_div(a: U256, b: U256, c: U256, direction: Direction) -> Result<U256> {
    if c.is_zero() {
        return Err(Error::usage("division_by_zero"));
    }
    let p = a.times(b)?;
    match direction {
        Direction::Floor => p.over(c),
        Direction::Ceil => {
            let (q, r) = p.div_rem(c)?;
            if r.is_zero() { Ok(q) } else { q.plus(U256::ONE) }
        }
        Direction::HalfUp => p.plus(c.div_limb(2).0)?.over(c),
    }
}
/// `a * b / c`, rounded down.
///
/// # Errors
/// As [`mul_div`].
pub fn down(a: U256, b: U256, c: U256) -> Result<U256> {
    mul_div(a, b, c, Direction::Floor)
}
/// `a * b / c`, rounded up.
///
/// # Errors
/// As [`mul_div`].
pub fn up(a: U256, b: U256, c: U256) -> Result<U256> {
    mul_div(a, b, c, Direction::Ceil)
}

/// As text, because a JSON number would lose digits.
impl serde::Serialize for U256 {
    fn serialize<S: serde::Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
        s.collect_str(self)
    }
}
impl<'de> serde::Deserialize<'de> for U256 {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        let text = <std::borrow::Cow<'de, str>>::deserialize(d)?;
        Self::parse(&text).map_err(|e| serde::de::Error::custom(e.code))
    }
}
