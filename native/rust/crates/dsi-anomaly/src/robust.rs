//! Location and spread estimators in exact arithmetic.
//!
//! Levels are integers and deviations are whole parts per million. The factors
//! 1.4826 and 0.7413 scale a spread to a standard deviation for normal data.
//! They enter as fractions, so a limit is the true ceiling and not the ceiling
//! of a rounded product.
use num_bigint::BigInt;
use serde::{Deserialize, Deserializer, Serialize, Serializer, de::Error as _};
use std::collections::BTreeMap;

/// A multiple of one half. The middle of an even number of integers is one.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord)]
pub struct Half(i64);

impl Half {
    /// A whole number.
    #[must_use]
    pub const fn whole(n: i64) -> Self {
        Self(n * 2)
    }
    /// `n / 2`.
    #[must_use]
    pub const fn halves(n: i64) -> Self {
        Self(n)
    }
    /// Twice the value.
    #[must_use]
    pub const fn twice(self) -> i64 {
        self.0
    }
    /// The nearest whole number, and a tie upward.
    #[must_use]
    pub const fn round(self) -> i64 {
        (self.0 + 1).div_euclid(2)
    }
    /// A multiple.
    #[must_use]
    pub const fn times(self, n: i64) -> Self {
        Self(self.0 * n)
    }
}

/// A JSON number: `3` or `2.5`.
impl Serialize for Half {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        if self.0 % 2 == 0 {
            return s.serialize_i64(self.0 / 2);
        }
        let text = format!("{}{}.5", if self.0 < 0 { "-" } else { "" }, self.0.unsigned_abs() / 2);
        s.serialize_f64(text.parse().unwrap_or(f64::NAN)) // always a number: the digits are above
    }
}
impl<'de> Deserialize<'de> for Half {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let text = serde_json::Number::deserialize(d)?.to_string();
        let bad = || D::Error::custom("not a multiple of one half");
        let (head, half) = match text.split_once('.') {
            None => (text.as_str(), 0),
            Some((head, "0")) => (head, 0),
            Some((head, "5")) => (head, 1),
            Some(_) => return Err(bad()),
        };
        let n: i64 = head.parse().map_err(|_| bad())?;
        let twice = n.checked_mul(2).ok_or_else(bad)?;
        Ok(Self(if head.starts_with('-') { twice - half } else { twice + half }))
    }
}

/// How to measure the usual level and its spread.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Estimator {
    /// Median absolute deviation.
    Mad,
    /// Distance between the quartiles.
    Iqr,
    /// Standard deviation around zero.
    Std,
    /// Moving average with weight 0.3 for the newest.
    Ewma,
    /// One limit for everything.
    Fixed,
}

impl Estimator {
    /// All of them.
    pub const ALL: [Self; 5] = [Self::Mad, Self::Iqr, Self::Std, Self::Ewma, Self::Fixed];
}

/// Middle value, or the mean of the middle two. None when empty.
#[must_use]
pub fn median(xs: &[i64]) -> Option<Half> {
    let mut s = xs.to_vec();
    s.sort_unstable();
    let m = s.len() / 2;
    let high = *s.get(m)?;
    Some(if s.len() % 2 == 1 { Half::whole(high) } else { Half(s.get(m.checked_sub(1)?)? + high) })
}

/// As [`median`] for exact levels. The mean of two is cut toward zero.
#[must_use]
pub fn median_level(xs: &[BigInt]) -> Option<BigInt> {
    let mut s: Vec<&BigInt> = xs.iter().collect();
    s.sort_unstable();
    let m = s.len() / 2;
    let high = *s.get(m)?;
    Some(if s.len() % 2 == 1 { high.clone() } else { (*s.get(m.checked_sub(1)?)? + high) / 2 })
}

/// Usual level of earlier readings, oldest first. None when empty.
#[must_use]
pub fn center(xs: &[BigInt], estimator: Estimator) -> Option<BigInt> {
    match estimator {
        Estimator::Std => (!xs.is_empty()).then(|| xs.iter().sum::<BigInt>() / xs.len()),
        Estimator::Ewma => {
            let (first, rest) = xs.split_first()?;
            Some(rest.iter().fold(first.clone(), |a, b| (a * 7 + b * 3) / 10))
        }
        _ => median_level(xs),
    }
}

/// `ceil(a / b)` for a positive `b`, held inside `i64`.
pub(crate) fn ceil_div(a: i128, b: i128) -> i64 {
    let q = a.div_euclid(b) + i128::from(a.rem_euclid(b) != 0);
    i64::try_from(q).unwrap_or(if q < 0 { i64::MIN } else { i64::MAX })
}

/// Twice the median distance from zero.
fn mad_halves(devs: &[i64]) -> i64 {
    median(&devs.iter().map(|d| d.abs()).collect::<Vec<_>>()).unwrap_or_default().twice()
}

/// The smallest whole number that is not below `k` spreads of deviations around zero.
#[must_use]
pub fn spread_limit(devs: &[i64], estimator: Estimator, k: i64) -> i64 {
    if devs.is_empty() {
        return 0;
    }
    match estimator {
        Estimator::Std | Estimator::Ewma => {
            let sum: BigInt = devs.iter().map(|d| BigInt::from(*d) * d).sum();
            let n = BigInt::from(devs.len());
            let square: BigInt = (sum * k * k + &n - 1) / n;
            let root = square.sqrt();
            let up = if &root * &root < square { root + 1 } else { root };
            i64::try_from(up).unwrap_or(i64::MAX)
        }
        Estimator::Iqr => {
            let mut s = devs.to_vec();
            s.sort_unstable();
            let at = |quarters: usize| s[(quarters * s.len() / 4).min(s.len() - 1)];
            ceil_div(i128::from(k) * 7_413 * i128::from(at(3) - at(1)), 10_000)
        }
        Estimator::Mad | Estimator::Fixed => ceil_div(i128::from(k) * 14_826 * i128::from(mad_halves(devs)), 20_000),
    }
}

/// Whether `size` is above `k` median deviations of `devs`, exactly.
pub(crate) fn beyond_mad(size: i64, devs: &[i64], k: i64) -> bool {
    i128::from(size) * 20_000 > i128::from(k) * 14_826 * i128::from(mad_halves(devs))
}

/// Usual value plus an allowance for the usual spread, at least `floor` above it, rounded up. None when empty.
#[must_use]
pub fn limit(xs: &[i64], k: i64, floor: Half) -> Option<i64> {
    let middle = median(xs)?.twice();
    let far: Vec<i64> = xs.iter().map(|x| (2 * x - middle).abs()).collect();
    let quarters = median(&far)?.twice(); // four times the median deviation
    let allowance = (i128::from(k) * 14_826 * i128::from(quarters)).max(i128::from(floor.twice()) * 20_000);
    Some(ceil_div(i128::from(middle) * 20_000 + allowance, 40_000))
}

/// Most common value. The smallest wins a tie. None when empty.
#[must_use]
pub fn mode(xs: &[i64]) -> Option<i64> {
    let mut n: BTreeMap<i64, usize> = BTreeMap::new();
    for x in xs {
        *n.entry(*x).or_default() += 1;
    }
    let most = n.values().max().copied()?;
    n.into_iter().find(|(_, c)| *c == most).map(|(x, _)| x)
}
