//! Seeded generator (`SplitMix64`) and a small property runner. The same seed
//! gives the same sequence as the old generator, so recorded cases stay valid.
use crate::{Error, Result};
use num_bigint::BigInt;
use std::fmt::Debug;

/// A seeded generator. It is for tests and simulations, never for secrets.
#[derive(Clone, Debug)]
pub struct Prng(u64);

impl Prng {
    /// A generator that starts from this seed.
    #[must_use]
    pub const fn new(seed: u64) -> Self {
        Self(seed)
    }
    /// The next 64 bits.
    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        z ^ (z >> 31)
    }
    /// A whole number between `lo` and `hi`, both included, without bias.
    ///
    /// # Errors
    /// When the range is empty.
    pub fn int(&mut self, lo: i64, hi: i64) -> Result<i64> {
        let span = i128::from(hi) - i128::from(lo) + 1;
        if span <= 0 {
            return Err(Error::usage("empty_range"));
        }
        if span == 1 {
            return Ok(lo);
        }
        let limit = ((1i128 << 64) / span) * span;
        loop {
            let v = i128::from(self.next_u64());
            if v < limit {
                return Ok(i64::try_from(i128::from(lo) + v % span).unwrap_or(hi)); // always inside the range
            }
        }
    }
    /// As [`Self::int`], for numbers of any size.
    ///
    /// # Errors
    /// When the range is empty.
    pub fn big(&mut self, lo: &BigInt, hi: &BigInt) -> Result<BigInt> {
        let (zero, one) = (BigInt::from(0), BigInt::from(1));
        let span: BigInt = hi - lo + &one;
        if span <= zero {
            return Err(Error::usage("empty_range"));
        }
        if span == one {
            return Ok(lo.clone());
        }
        let words = (&span - &one).bits().div_ceil(64);
        let limit = ((&one << (words * 64)) / &span) * &span;
        loop {
            let mut v = zero.clone();
            for _ in 0..words {
                v = (v << 64u32) | BigInt::from(self.next_u64());
            }
            if v < limit {
                return Ok(lo + v % &span);
            }
        }
    }
    /// A number from 0 up to, and without, 1.
    #[allow(clippy::cast_precision_loss, clippy::float_arithmetic)] // 53 bits fit exactly
    pub fn uniform(&mut self) -> f64 {
        (self.next_u64() >> 11) as f64 / 9_007_199_254_740_992.0
    }
    /// True with probability `p`.
    pub fn chance(&mut self, p: f64) -> bool {
        self.uniform() < p
    }
    fn index(&mut self, len: usize) -> usize {
        let last = i64::try_from(len).unwrap_or(i64::MAX) - 1;
        self.int(0, last).ok().and_then(|i| usize::try_from(i).ok()).unwrap_or(0)
    }
    /// One item.
    ///
    /// # Panics
    /// When the list is empty.
    pub fn pick<'a, T>(&mut self, xs: &'a [T]) -> &'a T {
        &xs[self.index(xs.len())]
    }
    /// Changes the order in place.
    pub fn shuffle<T>(&mut self, xs: &mut [T]) {
        for i in (1..xs.len()).rev() {
            let j = self.index(i + 1);
            xs.swap(i, j);
        }
    }
    /// A standard normal number. `libm` gives the same bits on every platform.
    #[allow(clippy::float_arithmetic)] // a sample, never an amount
    pub fn normal(&mut self) -> f64 {
        let radius = libm::sqrt(-2.0 * libm::log(1.0 - self.uniform()));
        radius * libm::cos(2.0 * std::f64::consts::PI * self.uniform())
    }
}

/// The smallest part of a list that still fails, by taking out blocks and then single items.
pub fn shrink_list<T: Clone>(xs: &[T], mut fails: impl FnMut(&[T]) -> bool) -> Vec<T> {
    let mut cur = xs.to_vec();
    let mut size = (cur.len() >> 1).max(1);
    loop {
        let mut i = 0;
        while i + size <= cur.len() {
            let candidate = [&cur[..i], &cur[i + size..]].concat();
            if fails(&candidate) {
                cur = candidate;
            } else {
                i += 1;
            }
        }
        if size == 1 {
            return cur;
        }
        size >>= 1;
    }
}

/// Runs a property on generated input.
///
/// # Panics
/// With the seed, the case and the input, when the property does not hold.
#[allow(clippy::panic)] // this is how a property fails a test
pub fn for_all<T: Debug>(seed: u64, runs: u64, mut generate: impl FnMut(&mut Prng) -> T, mut prop: impl FnMut(&T) -> std::result::Result<(), String>) {
    for i in 0..runs {
        let input = generate(&mut Prng::new(seed.wrapping_mul(1_000_003).wrapping_add(i)));
        if let Err(why) = prop(&input) {
            let text: String = format!("{input:?}").chars().take(4000).collect();
            panic!("property failed: seed={seed} case={i} reason={why} input={text}");
        }
    }
}
