//! Descriptive estimators. Each gives an estimate, or abstains with a reason.
//! A gap is never filled, and a return is taken only between neighbouring
//! observations on the stated grid.
//!
//! Floating point is used here for statistics, and never for an amount. Results
//! are cut to twelve significant digits, so a digest does not depend on the
//! last bits of a logarithm.
#![allow(clippy::float_arithmetic, clippy::cast_precision_loss)] // statistics, and counts far below 2^53
use crate::{Error, Result, need, one_or_less};
use dsi_replay::evidence::{instant, to_text};
use dsi_replay::prng::Prng;
use dsi_replay::rational::{Rat, Rounding};
use serde::{Deserialize, Serialize};
use std::f64::consts::{FRAC_PI_2, PI};

/// An estimate, or the reason why there is none.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum Estimate<T, U = ()> {
    /// An estimate.
    Estimated(T),
    /// There is no spread to estimate.
    Degenerate(Constant),
    /// No answer.
    Abstained {
        /// Why.
        reason: &'static str,
        /// What is known all the same.
        #[serde(flatten)]
        known: U,
    },
}
/// What is known without an estimate: nothing.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Nothing {}

/// Twelve significant digits. A tie goes away from zero.
#[must_use]
pub fn sig(x: f64) -> f64 {
    let long = format!("{:.60e}", x.abs());
    let (digits, power) = long.split_once('e').unwrap_or((&long, "0"));
    let tie = digits.get(13..).is_some_and(|rest| rest.starts_with('5') && rest[1..].bytes().all(|b| b == b'0'));
    let cut = |v: f64| format!("{v:.11e}").parse().unwrap_or(v);
    // A last digit of 6 takes a tie to the side of the larger number.
    let short = if tie { format!("{}6e{power}", &digits[..13]).parse().map_or(x, cut) } else { cut(x.abs()) };
    if short == 0.0 { 0.0 } else { short.copysign(x) }
}
/// The mean.
#[must_use]
pub fn mean(xs: &[f64]) -> f64 {
    xs.iter().fold(0.0, |a, b| a + b) / xs.len() as f64
}
/// The sample variance.
#[must_use]
pub fn variance(xs: &[f64]) -> f64 {
    let m = mean(xs);
    xs.iter().fold(0.0, |a, x| a + (x - m) * (x - m)) / (xs.len() as f64 - 1.0)
}
fn finite(xs: &[f64]) -> Result<()> {
    need(xs.iter().all(|x| x.is_finite()), "finite_number_required")
}

/// One observation of a price. `None` is a known gap.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Point {
    /// When, as an instant with a zone.
    pub t: String,
    /// The price. It has to be stated, also when there is none.
    #[serde(deserialize_with = "Option::deserialize")]
    pub price: Option<Rat>,
}
/// How much of the grid was seen.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Coverage {
    /// Prices.
    pub observations: usize,
    /// Points of the grid from first to last.
    pub expected: u64,
    /// Points without a price.
    pub missing: u64,
    /// Pairs of neighbours.
    pub returns: usize,
}
/// Prices on a grid, sorted by time.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Grid {
    held: Vec<(i64, Rat)>,
    /// Indices of prices whose predecessor is one step earlier.
    next_to: Vec<usize>,
    expected: u64,
}
impl Grid {
    /// Puts points on a grid.
    ///
    /// # Errors
    /// When a price is not positive, a time is there twice or between two steps.
    pub fn new(points: &[Point], step_seconds: u32) -> Result<Self> {
        need(step_seconds >= 1, "step_required")?;
        let step = i64::from(step_seconds) * 1_000;
        let mut all: Vec<(i64, Option<&Rat>)> = points.iter().map(|p| Ok((instant(&p.t)?, p.price.as_ref()))).collect::<Result<_>>()?;
        all.sort_by_key(|p| p.0);
        need(all.iter().all(|p| p.1.is_none_or(Rat::is_positive)), "non_positive_price")?;
        need(all.windows(2).all(|w| w[0].0 != w[1].0), "duplicate_time")?;
        let start = all.first().map_or(0, |p| p.0);
        need(all.iter().all(|p| (p.0 - start) % step == 0), "off_grid_time")?;
        let expected = all.last().map_or(0, |p| ((p.0 - start) / step).unsigned_abs() + 1);
        let held: Vec<(i64, Rat)> = all.into_iter().filter_map(|(t, p)| Some((t, p?.clone()))).collect();
        let next_to = (1..held.len()).filter(|i| held[*i].0 - held[*i - 1].0 == step).collect();
        Ok(Self { held, next_to, expected })
    }
    /// How much of the grid was seen.
    #[must_use]
    pub fn coverage(&self) -> Coverage {
        Coverage { observations: self.held.len(), expected: self.expected, missing: self.expected - self.held.len() as u64, returns: self.next_to.len() }
    }
    fn pairs(&self) -> impl Iterator<Item = (&Rat, &Rat)> {
        self.next_to.iter().map(|i| (&self.held[*i - 1].1, &self.held[*i].1))
    }
}

/// A naive number to compare with.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Baseline<T> {
    /// What it is.
    pub name: &'static str,
    /// Its value.
    pub value: T,
}
/// A series without movement.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Constant {
    /// Always `constant_price`.
    pub reason: &'static str,
    /// Always 0.
    pub value: u8,
    /// How much was seen.
    #[serde(flatten)]
    pub coverage: Coverage,
    /// What a reader should know.
    pub note: &'static str,
}
/// Spread of log returns.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Volatility {
    /// Unit, with the step.
    pub unit: String,
    /// Standard deviation.
    pub value: f64,
    /// Its standard error.
    pub standard_error: f64,
    /// What the error rests on.
    pub standard_error_assumes: &'static str,
    /// From absolute returns.
    pub baseline: Baseline<f64>,
    /// How much was seen.
    #[serde(flatten)]
    pub coverage: Coverage,
}
/// Standard deviation of log returns for one step. It is never annualized.
///
/// # Errors
/// As [`Grid::new`], and when `min_returns` is below 2.
pub fn volatility(points: &[Point], step_seconds: u32, min_returns: usize) -> Result<Estimate<Volatility, Coverage>> {
    need(min_returns >= 2, "min_returns_required")?;
    let g = Grid::new(points, step_seconds)?;
    let coverage = g.coverage();
    if g.next_to.len() < min_returns {
        return Ok(Estimate::Abstained { reason: "too_few_returns", known: coverage });
    }
    if g.pairs().all(|(a, b)| a == b) {
        if g.held.windows(2).any(|w| w[0].1 != w[1].1) {
            return Ok(Estimate::Abstained { reason: "movement_only_across_gaps", known: coverage });
        }
        let note = "No movement was recorded. A frozen feed looks the same.";
        return Ok(Estimate::Degenerate(Constant { reason: "constant_price", value: 0, coverage, note }));
    }
    let xs: Vec<f64> = g.pairs().map(|(a, b)| Ok(libm::log(b.div(a)?.to_f64()))).collect::<Result<_>>()?;
    let sd = variance(&xs).sqrt();
    let size: Vec<f64> = xs.iter().map(|x| x.abs()).collect();
    Ok(Estimate::Estimated(Volatility {
        unit: format!("standard deviation of log return per {step_seconds} s"),
        value: sig(sd),
        standard_error: sig(sd / (2.0 * (xs.len() as f64 - 1.0)).sqrt()),
        standard_error_assumes: "independent normal returns",
        baseline: Baseline { name: "mean absolute return, scaled for a normal", value: sig(mean(&size) * FRAC_PI_2.sqrt()) },
        coverage,
    }))
}

/// Largest fall from a peak.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Drawdown {
    /// Unit.
    pub unit: &'static str,
    /// The fall.
    pub value: Rat,
    /// `exact_on_grid`, or `at_least` when a gap can hide a deeper one.
    pub relation: &'static str,
    /// Time of the peak.
    pub peak_at: String,
    /// Time of the lowest price after it.
    pub trough_at: String,
    /// From first to last.
    pub baseline: Baseline<Rat>,
    /// How much was seen.
    #[serde(flatten)]
    pub coverage: Coverage,
}
/// The exact largest fall from a peak.
///
/// # Errors
/// As [`Grid::new`].
pub fn max_drawdown(points: &[Point], step_seconds: u32) -> Result<Estimate<Drawdown, Coverage>> {
    let g = Grid::new(points, step_seconds)?;
    let coverage = g.coverage();
    let (Some(first), Some(last), true) = (g.held.first(), g.held.last(), g.held.len() >= 2) else {
        return Ok(Estimate::Abstained { reason: "too_few_observations", known: coverage });
    };
    let fall = |from: &Rat, to: &Rat| Ok::<_, Error>(Rat::one() - to.div(from)?);
    let (mut peak, mut best) = (first, (Rat::zero(), first.0, first.0));
    for p in &g.held {
        if p.1 > peak.1 {
            peak = p;
        }
        let dd = fall(&peak.1, &p.1)?;
        if dd > best.0 {
            best = (dd, peak.0, p.0);
        }
    }
    Ok(Estimate::Estimated(Drawdown {
        unit: "fraction of peak price",
        value: best.0,
        relation: if coverage.missing > 0 { "at_least" } else { "exact_on_grid" },
        peak_at: to_text(best.1),
        trough_at: to_text(best.2),
        baseline: Baseline { name: "fall from first to last", value: fall(&first.1, &last.1)?.max(Rat::zero()) },
        coverage,
    }))
}

/// P(X <= k) for k from 0 up to `last`, for X ~ Binomial(n, p) with p between 0 and 1.
fn binomial_table(last: usize, n: usize, p: f64) -> impl Iterator<Item = f64> {
    let n = n as f64;
    let mut log = n * libm::log1p(-p); // stays in logs, so a large n does not underflow to a wrong zero
    let mut total = libm::exp(log);
    std::iter::once(total.min(1.0)).chain((1..=last).map(move |i| {
        let i = i as f64;
        log += libm::log((n - i + 1.0) / i) + libm::log(p) - libm::log1p(-p);
        total += libm::exp(log);
        total.min(1.0)
    }))
}
/// P(X <= k) for X ~ Binomial(n, p).
#[must_use]
pub fn binomial_cdf(k: i64, n: usize, p: f64) -> f64 {
    let Ok(k) = usize::try_from(k) else { return 0.0 };
    if k >= n || p <= 0.0 {
        return 1.0;
    }
    if p >= 1.0 {
        return 0.0;
    }
    binomial_table(k, n, p).last().unwrap_or(1.0)
}

/// Bounds from order statistics. An end is `None` when the sample does not reach it.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct QuantileInterval {
    /// Its confidence.
    pub confidence: f64,
    /// At least.
    pub lower: Option<Rat>,
    /// At most.
    pub upper: Option<Rat>,
    /// What it rests on.
    pub assumes: &'static str,
    /// Whether an end is missing.
    pub open_ended: bool,
}
/// Quantile of losses, and the mean of what lies beyond it.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Tail {
    /// Unit.
    pub unit: &'static str,
    /// The quantile.
    pub level: Rat,
    /// Losses.
    pub observations: usize,
    /// Expected number of losses in the tail, exact.
    pub tail_observations: Rat,
    /// Loss at the quantile.
    pub value_at_risk: Rat,
    /// Mean loss in the tail.
    pub expected_shortfall: Rat,
    /// For the quantile.
    pub value_at_risk_interval: QuantileInterval,
    /// There is none.
    pub expected_shortfall_interval: Option<QuantileInterval>,
}
/// The worst loss that was seen.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Worst {
    /// Its size.
    pub worst_observed: Rat,
    /// What it means.
    pub meaning: &'static str,
}
/// What is known when the tail is too thin.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct ThinTail {
    /// Losses.
    pub observations: usize,
    /// Expected number of losses in the tail.
    pub tail_observations: Rat,
    /// The number that is needed.
    pub needed: usize,
    /// The worst loss.
    pub known: Option<Worst>,
}
fn count(x: &Rat, mode: Rounding) -> usize {
    usize::try_from(x.round(mode)).unwrap_or(0)
}
fn level_of(level: &Rat) -> Result<()> {
    need(level.is_positive() && *level < Rat::one(), "level_between_0_and_1")
}
/// Historical value at risk and expected shortfall of simple losses. The tail
/// must hold at least `min_tail` observations. Nothing is extrapolated.
///
/// # Errors
/// When a level or limit is out of range.
pub fn historical_tail(losses: &[Rat], level: &Rat, min_tail: usize, confidence: f64) -> Result<Estimate<Tail, ThinTail>> {
    level_of(level)?;
    need(min_tail >= 1, "min_tail_required")?;
    need(confidence > 0.0 && confidence < 1.0, "confidence_between_0_and_1")?;
    let n = losses.len();
    let mut xs = losses.to_vec();
    xs.sort();
    let mass = Rat::int(n) * (Rat::one() - level);
    if mass < Rat::int(min_tail) {
        let worst = xs.pop().map(|x| Worst { worst_observed: x, meaning: "A lower bound on the largest possible loss. Not a quantile estimate." });
        return Ok(Estimate::Abstained {
            reason: "tail_too_thin",
            known: ThinTail { observations: n, tail_observations: mass, needed: min_tail, known: worst },
        });
    }
    let (at, whole) = (count(&(Rat::int(n) * level), Rounding::Ceil), count(&mass, Rounding::Floor));
    // The fraction of the next loss makes the tail mass exact.
    let part = &mass - Rat::int(whole);
    let tail = xs[n - whole..].iter().sum::<Rat>() + part * xs.get((n - whole).wrapping_sub(1)).unwrap_or(&Rat::zero());
    let (p, miss) = (level.to_f64(), (1.0 - confidence) / 2.0);
    let (mut lower, mut upper) = (None, None);
    for (x, below) in xs.iter().zip(binomial_table(n - 1, n, p)) {
        if below <= miss {
            lower = Some(x);
        }
        if upper.is_none() && 1.0 - below <= miss {
            upper = Some(x);
        }
    }
    Ok(Estimate::Estimated(Tail {
        unit: "fraction of starting value lost",
        level: level.clone(),
        observations: n,
        value_at_risk: xs[at.saturating_sub(1)].clone(),
        expected_shortfall: tail.div(&mass)?,
        tail_observations: mass,
        value_at_risk_interval: QuantileInterval {
            confidence,
            open_ended: lower.is_none() || upper.is_none(),
            lower: lower.cloned(),
            upper: upper.cloned(),
            assumes: "independent, identically distributed losses",
        },
        expected_shortfall_interval: None,
    }))
}

/// How often a limit was passed.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Exceedances {
    /// Times that a loss was above the limit.
    pub exceedances: usize,
    /// Times that it should have been.
    pub expected: f64,
    /// Two-sided, from the binomial distribution.
    pub p_value: f64,
}
/// A rolling check.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Backtest {
    /// Losses that were checked.
    pub trials: usize,
    /// The historical quantile.
    pub historical: Exceedances,
    /// A normal quantile.
    pub normal_baseline: Exceedances,
    /// What the p-values rest on.
    pub assumes: &'static str,
}
/// Checks the historical quantile one step ahead, next to a normal baseline.
///
/// # Errors
/// As [`historical_tail`].
#[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)] // a rank inside the window
pub fn tail_backtest(losses: &[Rat], level: &Rat, window: usize, min_tail: usize) -> Result<Estimate<Backtest, Nothing>> {
    let abstained = |reason| Ok(Estimate::Abstained { reason, known: Nothing {} });
    if !matches!(historical_tail(&losses[..window.min(losses.len())], level, min_tail, 0.95)?, Estimate::Estimated(_)) {
        return abstained("tail_too_thin");
    }
    let xs: Vec<f64> = losses.iter().map(Rat::to_f64).collect();
    let p = level.to_f64();
    let (z, rank) = (normal_quantile(p)?, sig(window as f64 * p).ceil() as usize);
    let (mut historical, mut baseline, mut trials) = (0, 0, 0);
    for (w, x) in xs.windows(window).zip(xs.iter().skip(window)) {
        let mut s = w.to_vec();
        s.sort_by(f64::total_cmp);
        trials += 1;
        historical += usize::from(*x > s[rank.saturating_sub(1)]);
        baseline += usize::from(*x > mean(w) + z * variance(w).sqrt());
    }
    if trials == 0 {
        return abstained("nothing_held_out");
    }
    let judge = |k: usize| {
        let at = |k: i64| binomial_cdf(k, trials, 1.0 - p);
        let k_ = i64::try_from(k).unwrap_or(i64::MAX);
        Exceedances { exceedances: k, expected: sig(trials as f64 * (1.0 - p)), p_value: sig((2.0 * at(k_).min(1.0 - at(k_ - 1))).min(1.0)) }
    };
    Ok(Estimate::Estimated(Backtest { trials, historical: judge(historical), normal_baseline: judge(baseline), assumes: "exceedances are independent" }))
}

/// Standard normal distribution function: a series near zero, and a continued fraction far from it.
#[must_use]
pub fn normal_cdf(x: f64) -> f64 {
    if x.is_nan() {
        return x;
    }
    let a = x.abs();
    let d = libm::exp(-a * a / 2.0) / (2.0 * PI).sqrt();
    let upper = if a < 3.0 {
        let (mut term, mut s) = (a, a);
        for k in 1..400 {
            if term.abs() <= 1e-18 * s {
                break;
            }
            term *= (a * a) / f64::from(2 * k + 1);
            s += term;
        }
        0.5 - d * s
    } else if a > 38.0 {
        0.0
    } else {
        d / (a + (1..=120).rev().fold(0.0, |f, k| f64::from(k) / (a + f)))
    };
    if x > 0.0 { 1.0 - upper } else { upper }
}
/// Its inverse.
///
/// # Errors
/// When `p` is not between 0 and 1.
pub fn normal_quantile(p: f64) -> Result<f64> {
    need(p > 0.0 && p < 1.0, "probability")?;
    let (mut low, mut high) = (-40.0, 40.0);
    for _ in 0..200 {
        let m = f64::midpoint(low, high);
        *(if normal_cdf(m) < p { &mut low } else { &mut high }) = m;
    }
    Ok(f64::midpoint(low, high))
}

/// Logarithm of the gamma function for a positive number (Lanczos).
fn ln_gamma(z: f64) -> f64 {
    const C: [f64; 8] = [
        676.520_368_121_885_1,
        -1_259.139_216_722_402_8,
        771.323_428_777_653_1,
        -176.615_029_162_140_6,
        12.507_343_278_686_905,
        -0.138_571_095_265_720_12,
        9.984_369_578_019_572e-6,
        1.505_632_735_149_311_6e-7,
    ];
    let s = C.iter().zip(1u32..).fold(0.999_999_999_999_809_9, |s, (c, i)| s + c / (z + f64::from(i)));
    let t = z + 7.5;
    0.5 * libm::log(2.0 * PI) + (z + 0.5) * libm::log(t) - t + libm::log(s) - libm::log(z)
}
/// P(X <= x) for a gamma variable with this shape and rate 1.
///
/// # Errors
/// When the shape is not above 0 and at most 1e9.
pub fn gamma_cdf(shape: f64, x: f64) -> Result<f64> {
    const STEPS: u32 = 10_000_000;
    need(shape > 0.0 && shape <= 1e9, "shape_out_of_range")?;
    if x <= 0.0 {
        return Ok(0.0);
    }
    let front = libm::exp(shape * libm::log(x) - x - ln_gamma(shape));
    if x < shape + 1.0 {
        let (mut t, mut s) = (1.0 / shape, 1.0 / shape);
        for k in 1..STEPS {
            if t <= s * 1e-17 {
                break;
            }
            t *= x / (shape + f64::from(k));
            s += t;
        }
        return Ok((front * s).min(1.0));
    }
    let (mut b, mut c) = (x + 1.0 - shape, 1e300);
    let mut d = 1.0 / b;
    let mut h = d;
    for i in 1..STEPS {
        let i = f64::from(i);
        let a = -i * (i - shape);
        b += 2.0;
        d = 1.0 / (a * d + b);
        c = b + a / c;
        let step = d * c;
        h *= step;
        if (step - 1.0).abs() < 1e-15 {
            break;
        }
    }
    Ok(1.0 - front * h)
}
/// Its inverse.
///
/// # Errors
/// When `p` is not between 0 and 1, or as [`gamma_cdf`].
pub fn gamma_quantile(p: f64, shape: f64) -> Result<f64> {
    need(p > 0.0 && p < 1.0, "probability")?;
    let (mut low, mut high) = (0.0, shape + 10.0);
    while gamma_cdf(shape, high)? < p {
        high *= 2.0;
    }
    for _ in 0..1_100 {
        if high - low <= 1e-15 * high {
            break;
        }
        let m = f64::midpoint(low, high);
        *(if gamma_cdf(shape, m)? < p { &mut low } else { &mut high }) = m;
    }
    Ok(f64::midpoint(low, high))
}

/// A range of numbers.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Interval {
    /// At least.
    pub lower: f64,
    /// At most.
    pub upper: f64,
}
/// Everything that a correlation can be. Unknown dependence is not zero.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Unknown {
    /// The full range.
    pub interval: Interval,
    /// Pairs without a gap.
    pub pairs: usize,
    /// Pairs with one.
    pub dropped: usize,
}
/// Correlation of two series.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Correlation {
    /// Unit.
    pub unit: &'static str,
    /// Pearson's coefficient.
    pub value: f64,
    /// By Fisher's transformation.
    pub interval: FisherInterval,
    /// Pairs without a gap.
    pub pairs: usize,
    /// Pairs with one.
    pub dropped: usize,
    /// What a reader should know.
    pub caution: &'static str,
}
/// An interval with what it rests on.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct FisherInterval {
    /// Its confidence.
    pub confidence: f64,
    /// At least.
    pub lower: f64,
    /// At most.
    pub upper: f64,
    /// What it rests on.
    pub assumes: &'static str,
}
/// Correlation of paired returns. `None` is a gap.
///
/// # Errors
/// When the lengths differ, a number is not finite, or a limit is out of range.
pub fn correlation(xs: &[Option<f64>], ys: &[Option<f64>], min_pairs: usize, confidence: f64) -> Result<Estimate<Correlation, Unknown>> {
    need(xs.len() == ys.len(), "length_mismatch")?;
    need(min_pairs >= 4, "min_pairs_required")?;
    need(confidence > 0.0 && confidence < 1.0, "confidence_between_0_and_1")?;
    let (a, b): (Vec<f64>, Vec<f64>) = xs.iter().zip(ys).filter_map(|(x, y)| Some(((*x)?, (*y)?))).unzip();
    finite(&a)?;
    finite(&b)?;
    let (pairs, dropped) = (a.len(), xs.len() - a.len());
    let abstained = |reason| Ok(Estimate::Abstained { reason, known: Unknown { interval: Interval { lower: -1.0, upper: 1.0 }, pairs, dropped } });
    if pairs < min_pairs {
        return abstained("too_few_pairs");
    }
    if constant(&a) || constant(&b) {
        return abstained("constant_series");
    }
    let (ma, mb) = (mean(&a), mean(&b));
    let square = |v: &[f64], m: f64| v.iter().fold(0.0, |s, x| s + (x - m) * (x - m));
    let both = a.iter().zip(&b).fold(0.0, |s, (x, y)| s + (x - ma) * (y - mb));
    let r = (both / (square(&a, ma) * square(&b, mb)).sqrt()).clamp(-1.0, 1.0);
    if r.is_nan() || r.abs() > 1.0 - 1e-12 {
        return abstained("collinear_sample"); // the interval would claim certainty
    }
    let (h, f) = (normal_quantile(0.5 + confidence / 2.0)? / (pairs as f64 - 3.0).sqrt(), libm::atanh(r));
    Ok(Estimate::Estimated(Correlation {
        unit: "correlation of returns",
        value: sig(r),
        interval: FisherInterval { confidence, lower: sig(libm::tanh(f - h)), upper: sig(libm::tanh(f + h)), assumes: "independent pairs, joint normality" },
        pairs,
        dropped,
        caution: "Calm-period correlation does not bound correlation under stress.",
    }))
}
#[allow(clippy::float_cmp)] // the same number again
pub(crate) fn constant(xs: &[f64]) -> bool {
    xs.windows(2).all(|w| w[0] == w[1])
}

/// Bounds of a probability.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct JointRange {
    /// At least.
    pub lower: Rat,
    /// At most.
    pub upper: Rat,
}
/// What the events would do if they were independent.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Independent {
    /// Every event happens.
    pub all: Rat,
    /// At least one happens.
    pub any: Rat,
}
/// Bounds on joint events.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Joint {
    /// Every event happens.
    pub all: JointRange,
    /// At least one happens.
    pub any: JointRange,
    /// Always the same.
    pub assumes: &'static str,
    /// For comparison only.
    pub independent_reference: Independent,
}
/// Sharp bounds on joint events when only the single probabilities are known.
///
/// # Errors
/// Without a probability, or when one is not a fraction.
pub fn joint_bounds(probabilities: &[Rat]) -> Result<Joint> {
    need(!probabilities.is_empty() && probabilities.iter().all(one_or_less), "probabilities")?;
    let sum: Rat = probabilities.iter().sum();
    let product = |xs: &mut dyn Iterator<Item = Rat>| xs.fold(Rat::one(), |a, b| a * b);
    let extreme = |pick: fn(Rat, Rat) -> Rat, start: Rat| probabilities.iter().cloned().fold(start, pick);
    Ok(Joint {
        all: JointRange { lower: (&sum - Rat::int(probabilities.len() - 1)).max(Rat::zero()), upper: extreme(Rat::min, Rat::one()) },
        any: JointRange { lower: extreme(Rat::max, Rat::zero()), upper: sum.min(Rat::one()) },
        assumes: "nothing about dependence",
        independent_reference: Independent {
            all: product(&mut probabilities.iter().cloned()),
            any: Rat::one() - product(&mut probabilities.iter().map(|p| Rat::one() - p)),
        },
    })
}

/// How a bootstrap is drawn.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Draws {
    /// Start of the generator.
    pub seed: i64,
    /// Length of a block.
    pub block: usize,
    /// Number of samples.
    pub draws: usize,
    /// Confidence of the interval.
    pub confidence: f64,
}
/// An interval, with how it was drawn.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Bootstrap {
    /// How it was drawn.
    #[serde(flatten)]
    pub draws: Draws,
    /// The interval.
    #[serde(flatten)]
    pub interval: Interval,
}
/// Circular block bootstrap interval for any statistic. The same seed gives the same interval.
///
/// # Errors
/// Below 100 samples or 8 blocks, and when a number is not finite.
#[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)] // a rank, at most the number of samples
pub fn block_bootstrap(xs: &[f64], statistic: impl Fn(&[f64]) -> f64, d: Draws) -> Result<Bootstrap> {
    let n = xs.len();
    need(d.block >= 1 && d.block <= n && d.draws >= 100, "seed_block_and_draws_required")?;
    need(d.confidence > 0.0 && d.confidence < 1.0, "confidence_between_0_and_1")?;
    need(n / d.block >= 8, "at_least_eight_blocks_required")?;
    finite(xs)?;
    let mut r = Prng::new(d.seed.cast_unsigned());
    let last = i64::try_from(n - 1).map_err(|_| Error::usage("too_many_numbers"))?;
    let mut out = Vec::with_capacity(d.draws);
    let mut sample = Vec::with_capacity(n);
    for _ in 0..d.draws {
        sample.clear();
        while sample.len() < n {
            let at = usize::try_from(r.int(0, last)?).unwrap_or(0);
            let room = d.block.min(n - sample.len());
            sample.extend((0..room).map(|i| xs[(at + i) % n]));
        }
        out.push(statistic(&sample));
    }
    finite(&out)?;
    out.sort_by(f64::total_cmp);
    let q = |p: f64| sig(out[((p * d.draws as f64).ceil() as usize).clamp(1, d.draws) - 1]);
    Ok(Bootstrap { draws: d, interval: Interval { lower: q((1.0 - d.confidence) / 2.0), upper: q(f64::midpoint(1.0, d.confidence)) } })
}
