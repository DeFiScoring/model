//! Exact rational numbers of any size, always in lowest terms with a positive
//! denominator. No floating point enters. It leaves only through
//! [`Rat::to_f64`], which is for display.
use crate::{Error, Result};
use num_bigint::{BigInt, Sign};
use num_integer::Integer;
use num_traits::{One, Signed, ToPrimitive, Zero};
use std::cmp::Ordering;
use std::fmt;
use std::ops::{Add, Mul, Neg, Sub};

/// An exact fraction.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Rat {
    n: BigInt,
    d: BigInt,
}

/// How to round. There is no default anywhere.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Rounding {
    /// Toward minus infinity.
    Floor,
    /// Toward plus infinity.
    Ceil,
    /// To the nearest, and a tie away from zero.
    HalfUp,
}

fn digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn whole(s: &str) -> Result<BigInt> {
    s.parse().map_err(|_| Error::usage("rational_parse_invalid"))
}

impl Rat {
    /// `n / d`.
    ///
    /// # Errors
    /// When `d` is zero.
    pub fn new(n: impl Into<BigInt>, d: impl Into<BigInt>) -> Result<Self> {
        let (n, d) = (n.into(), d.into());
        if d.is_zero() { Err(Error::usage("rational_zero_denominator")) } else { Ok(Self::reduced(n, d)) }
    }
    /// `d` is not zero.
    fn reduced(mut n: BigInt, mut d: BigInt) -> Self {
        if d.is_negative() {
            n = -n;
            d = -d;
        }
        if !d.is_one() {
            let g = n.gcd(&d);
            if !g.is_one() {
                n /= &g;
                d /= g;
            }
        }
        Self { n, d }
    }
    /// A whole number.
    pub fn int(n: impl Into<BigInt>) -> Self {
        Self { n: n.into(), d: BigInt::one() }
    }
    /// 0.
    #[must_use]
    pub fn zero() -> Self {
        Self::int(0)
    }
    /// 1.
    #[must_use]
    pub fn one() -> Self {
        Self::int(1)
    }
    /// Reads `a`, `a/b` or a plain decimal such as `-1.25`. Exponents are refused.
    ///
    /// # Errors
    /// On any other text, and on a zero denominator.
    pub fn parse(s: &str) -> Result<Self> {
        let bad = Error::usage("rational_parse_invalid");
        let unsigned = s.strip_prefix('-').unwrap_or(s);
        if let Some((n, d)) = unsigned.split_once('/') {
            if !digits(n) || !digits(d) {
                return Err(bad);
            }
            let n = whole(n)?;
            return Self::new(if unsigned.len() < s.len() { -n } else { n }, whole(d)?);
        }
        let (i, f) = unsigned.split_once('.').map_or((unsigned, None), |(i, f)| (i, Some(f)));
        if !digits(i) || f.is_some_and(|f| !digits(f)) {
            return Err(bad);
        }
        let f = f.unwrap_or("");
        let n = whole(&format!("{i}{f}"))?;
        let scale = u32::try_from(f.len()).map_err(|_| bad)?;
        Ok(Self::reduced(if unsigned.len() < s.len() { -n } else { n }, BigInt::from(10).pow(scale)))
    }
    /// The numerator.
    #[must_use]
    pub fn numer(&self) -> &BigInt {
        &self.n
    }
    /// The denominator, always positive.
    #[must_use]
    pub fn denom(&self) -> &BigInt {
        &self.d
    }
    /// Whether this is 0.
    #[must_use]
    pub fn is_zero(&self) -> bool {
        self.n.is_zero()
    }
    /// Whether this is below 0.
    #[must_use]
    pub fn is_negative(&self) -> bool {
        self.n.is_negative()
    }
    /// Whether this is above 0.
    #[must_use]
    pub fn is_positive(&self) -> bool {
        self.n.is_positive()
    }
    /// `self / other`.
    ///
    /// # Errors
    /// When `other` is zero.
    pub fn div(&self, other: &Self) -> Result<Self> {
        Self::new(&self.n * &other.d, &self.d * &other.n)
    }
    /// The size without the sign.
    #[must_use]
    pub fn abs(&self) -> Self {
        Self { n: self.n.abs(), d: self.d.clone() }
    }
    /// A whole number by the given rule.
    #[must_use]
    pub fn round(&self, mode: Rounding) -> BigInt {
        match mode {
            Rounding::Floor => self.n.div_floor(&self.d),
            Rounding::Ceil => -(-&self.n).div_floor(&self.d),
            Rounding::HalfUp => {
                let (twice, step): (BigInt, BigInt) = (self.n.abs() * 2 + &self.d, &self.d * 2);
                let r = twice.div_floor(&step);
                if self.n.is_negative() { -r } else { r }
            }
        }
    }
    /// Decimal text with a fixed number of places.
    #[must_use]
    pub fn to_fixed(&self, places: u32, mode: Rounding) -> String {
        let v = Self::reduced(&self.n * BigInt::from(10).pow(places), self.d.clone()).round(mode);
        let places = places as usize;
        let s = format!("{:0>width$}", v.abs().to_string(), width = places + 1);
        let sign = if v.sign() == Sign::Minus { "-" } else { "" };
        let (i, f) = s.split_at(s.len() - places);
        if places == 0 { format!("{sign}{i}") } else { format!("{sign}{i}.{f}") }
    }
    /// A double near this value. Display only: never calculate with it.
    #[must_use]
    #[allow(clippy::cast_precision_loss, clippy::cast_possible_wrap, clippy::float_arithmetic)] // the one place where precision may go
    pub fn to_f64(&self) -> f64 {
        if self.n.is_zero() {
            return 0.0;
        }
        let n = self.n.abs();
        let shift = 60 - (n.bits() as i64 - self.d.bits() as i64); // keep about 60 significant bits
        let q = if shift >= 0 { (n << shift.unsigned_abs()) / &self.d } else { n / (&self.d << shift.unsigned_abs()) };
        let power = i32::try_from(-shift).unwrap_or(if shift > 0 { i32::MIN } else { i32::MAX });
        let v = libm::ldexp(q.to_u64().unwrap_or(u64::MAX) as f64, power);
        if self.n.is_negative() { -v } else { v }
    }
    /// The smaller one.
    #[must_use]
    pub fn min(self, other: Self) -> Self {
        if self <= other { self } else { other }
    }
    /// The larger one.
    #[must_use]
    pub fn max(self, other: Self) -> Self {
        if self >= other { self } else { other }
    }
}

impl Ord for Rat {
    fn cmp(&self, other: &Self) -> Ordering {
        if self.d == other.d { self.n.cmp(&other.n) } else { (&self.n * &other.d).cmp(&(&other.n * &self.d)) }
    }
}
impl PartialOrd for Rat {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}
impl fmt::Display for Rat {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.d.is_one() { write!(f, "{}", self.n) } else { write!(f, "{}/{}", self.n, self.d) }
    }
}
impl From<BigInt> for Rat {
    fn from(n: BigInt) -> Self {
        Self::int(n)
    }
}

impl Add for &Rat {
    type Output = Rat;
    fn add(self, o: Self) -> Rat {
        if self.d == o.d { Rat::reduced(&self.n + &o.n, self.d.clone()) } else { Rat::reduced(&self.n * &o.d + &o.n * &self.d, &self.d * &o.d) }
    }
}
impl Sub for &Rat {
    type Output = Rat;
    fn sub(self, o: Self) -> Rat {
        if self.d == o.d { Rat::reduced(&self.n - &o.n, self.d.clone()) } else { Rat::reduced(&self.n * &o.d - &o.n * &self.d, &self.d * &o.d) }
    }
}
impl Mul for &Rat {
    type Output = Rat;
    fn mul(self, o: Self) -> Rat {
        Rat::reduced(&self.n * &o.n, &self.d * &o.d)
    }
}
impl Neg for &Rat {
    type Output = Rat;
    fn neg(self) -> Rat {
        Rat { n: -&self.n, d: self.d.clone() }
    }
}
macro_rules! by_value {
    ($($op:ident $f:ident),*) => {$(
        impl $op for Rat { type Output = Rat; fn $f(self, o: Rat) -> Rat { (&self).$f(&o) } }
        impl $op<&Rat> for Rat { type Output = Rat; fn $f(self, o: &Rat) -> Rat { (&self).$f(o) } }
        impl $op<Rat> for &Rat { type Output = Rat; fn $f(self, o: Rat) -> Rat { self.$f(&o) } }
    )*};
}
by_value!(Add add, Sub sub, Mul mul);
impl Neg for Rat {
    type Output = Rat;
    fn neg(self) -> Rat {
        -&self
    }
}
impl<'a> std::iter::Sum<&'a Rat> for Rat {
    fn sum<I: Iterator<Item = &'a Rat>>(iter: I) -> Rat {
        iter.fold(Rat::zero(), |a, b| &a + b)
    }
}
impl std::iter::Sum for Rat {
    fn sum<I: Iterator<Item = Rat>>(iter: I) -> Rat {
        iter.fold(Rat::zero(), |a, b| &a + &b)
    }
}

/// As text, because a JSON number would lose digits.
impl serde::Serialize for Rat {
    fn serialize<S: serde::Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
        s.collect_str(self)
    }
}
impl<'de> serde::Deserialize<'de> for Rat {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        let text = <std::borrow::Cow<'de, str>>::deserialize(d)?;
        Self::parse(&text).map_err(|e| serde::de::Error::custom(e.code))
    }
}
