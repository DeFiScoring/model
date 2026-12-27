//! Exploratory methods, usable only against a declared hypothesis. The
//! declaration must predate the data that it is tested on, and must fix the
//! test, its level and what was already looked at. Results are estimates or
//! modelled probabilities. None of them is an observation.
#![allow(clippy::float_arithmetic, clippy::cast_precision_loss)] // statistics, and counts far below 2^53
use crate::estimators::{Interval, constant, gamma_quantile, mean, normal_cdf, sig};
use crate::{Error, Result, need, write};
use dsi_replay::canonical::{digest, is_safe};
use dsi_replay::evidence::instant;
use dsi_replay::prng::Prng;
use serde::{Deserialize, Serialize};

/// What can be tested.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Test {
    /// [`level_change`].
    LevelChange,
    /// [`anomalies`].
    Anomaly,
    /// [`event_rate`].
    EventRate,
    /// [`simulated_breach`].
    SimulatedBreach,
}
/// What is claimed, before the data is seen.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Declaration {
    /// Its name.
    pub id: String,
    /// The claim.
    pub statement: String,
    /// What would show that it is wrong.
    pub would_refute: String,
    /// The test.
    pub test: Test,
    /// Chance of a false alarm over everything that was declared.
    pub alpha: f64,
    /// How many things are looked at.
    pub comparisons: u32,
    /// When it was declared.
    pub declared_at: String,
}
/// A declaration that was checked, with its digest.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(try_from = "Stored")]
pub struct Hypothesis {
    #[serde(flatten)]
    declaration: Declaration,
    digest: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Stored {
    id: String,
    statement: String,
    would_refute: String,
    test: Test,
    alpha: f64,
    comparisons: u32,
    declared_at: String,
    digest: String,
}
impl TryFrom<Stored> for Hypothesis {
    type Error = Error;
    fn try_from(s: Stored) -> Result<Self> {
        let Stored { id, statement, would_refute, test, alpha, comparisons, declared_at, digest } = s;
        let h = Self::declare(Declaration { id, statement, would_refute, test, alpha, comparisons, declared_at })?;
        if h.digest == digest { Ok(h) } else { Err(Error::drift("declaration_altered")) }
    }
}
/// A test passed the gate, or the declaration came too late.
type Gate = std::result::Result<f64, Late>;
/// The declaration came after the data began.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Late {
    /// The hypothesis.
    pub hypothesis: String,
}
impl Hypothesis {
    /// Checks a declaration and fixes it with a digest.
    ///
    /// # Errors
    /// When a field is empty, or the level is not above 0 and at most 0.1.
    pub fn declare(d: Declaration) -> Result<Self> {
        need(![&d.id, &d.statement, &d.would_refute].iter().any(|x| x.is_empty()), "declaration_incomplete")?;
        need(d.alpha > 0.0 && d.alpha <= 0.1, "alpha_between_0_and_0_1")?;
        need(d.comparisons >= 1, "comparisons_required")?;
        instant(&d.declared_at)?;
        Ok(Self { digest: digest(&write(&d)?)?, declaration: d })
    }
    /// What was declared.
    #[must_use]
    pub const fn declaration(&self) -> &Declaration {
        &self.declaration
    }
    /// Its digest.
    #[must_use]
    pub fn digest(&self) -> &str {
        &self.digest
    }
    /// The level of one comparison (Bonferroni over everything that was declared).
    fn gate(&self, test: Test, data_from: &str) -> Result<Gate> {
        let d = &self.declaration;
        need(d.test == test, "declared_hypothesis_required")?;
        if instant(&d.declared_at)? > instant(data_from)? {
            return Ok(Err(Late { hypothesis: d.id.clone() }));
        }
        Ok(Ok(d.alpha / f64::from(d.comparisons)))
    }
}
/// The result of a test.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum Outcome<T> {
    /// An estimate.
    Estimated(T),
    /// No answer.
    Abstained {
        /// Why.
        reason: &'static str,
        /// The hypothesis, when it was declared after the data began.
        #[serde(skip_serializing_if = "Option::is_none")]
        hypothesis: Option<String>,
        /// The calculation, when it was made and cannot be trusted.
        #[serde(flatten)]
        found: Option<T>,
    },
}
impl<T> Outcome<T> {
    const fn abstained(reason: &'static str) -> Result<Self> {
        Ok(Self::Abstained { reason, hypothesis: None, found: None })
    }
    fn late(l: Late) -> Self {
        Self::Abstained { reason: "declared_after_data_began", hypothesis: Some(l.hypothesis), found: None }
    }
}
macro_rules! level {
    ($hypothesis:expr, $test:expr, $from:expr) => {
        match $hypothesis.gate($test, $from)? {
            Ok(level) => level,
            Err(late) => return Ok(Outcome::late(late)),
        }
    };
}
const ESTIMATE: &str = "statistical_estimate";

/// How a change in level is tested.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Permutations {
    /// Start of the generator.
    pub seed: i64,
    /// Length of a block. Dependence up to it is kept.
    pub block: usize,
    /// Number of orders that are tried.
    pub count: u32,
    /// The least number of points on each side.
    pub min_each: usize,
}
/// One change in level.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct LevelChange {
    /// Always `statistical_estimate`.
    pub evidence_class: &'static str,
    /// The hypothesis.
    pub hypothesis: String,
    /// Start of the generator.
    pub seed: i64,
    /// Part of the orders with a change as large.
    pub p_value: f64,
    /// Level of this comparison.
    pub level: f64,
    /// Whether the data speak against no change.
    pub rejects_no_change: bool,
    /// First point after the change.
    pub candidate_index: usize,
    /// Mean after it less mean before it.
    pub shift: f64,
}
/// Is there one change in level? The largest standardized sum of deviations is
/// compared with block permutations of the same data.
///
/// # Errors
/// When the declaration is for another test, a limit is out of range, or a number is not finite.
pub fn level_change(xs: &[f64], h: &Hypothesis, data_from: &str, how: Permutations) -> Result<Outcome<LevelChange>> {
    let level = level!(h, Test::LevelChange, data_from);
    need(how.block >= 1 && is_safe(how.seed), "block_seed_and_permutations_required")?;
    need(how.min_each >= 2, "min_each_required")?;
    need(xs.iter().all(|x| x.is_finite()), "finite_number_required")?;
    let n = xs.len();
    if n / 2 < how.min_each || n / how.block < 8 {
        return Outcome::abstained("too_few_observations");
    }
    let orders = f64::from(how.count) + 1.0;
    need(1.0 / orders <= level, "too_few_permutations_for_level")?;
    if constant(xs) {
        return Outcome::abstained("constant_series");
    }
    let scan = |v: &[f64]| {
        let m = mean(v);
        let (mut s, mut best, mut at) = (0.0, 0.0, None);
        for (k, x) in (1..n).zip(v) {
            s += x - m;
            if k < how.min_each || n - k < how.min_each {
                continue;
            }
            let stat = f64::abs(s) / ((k as f64 * (n - k) as f64) / n as f64).sqrt();
            if stat > best {
                (best, at) = (stat, Some(k));
            }
        }
        (best, at)
    };
    let (seen, Some(at)) = scan(xs) else { return Outcome::abstained("no_candidate") };
    let blocks: Vec<&[f64]> = xs.chunks(how.block).collect();
    let mut r = Prng::new(how.seed.cast_unsigned());
    let mut over = 1.0;
    for _ in 0..how.count {
        let mut order = blocks.clone();
        r.shuffle(&mut order);
        if scan(&order.concat()).0 >= seen - 1e-12 {
            over += 1.0;
        }
    }
    let p = over / orders;
    Ok(Outcome::Estimated(LevelChange {
        evidence_class: ESTIMATE,
        hypothesis: h.declaration.id.clone(),
        seed: how.seed,
        p_value: sig(p),
        level: sig(level),
        rejects_no_change: p <= level,
        candidate_index: at,
        shift: sig(mean(&xs[at..]) - mean(&xs[..at])),
    }))
}

/// One point against the reference.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Unusual {
    /// Its place.
    pub index: usize,
    /// Distance from the median in robust standard deviations.
    pub robust_z: f64,
    /// Two-sided, for a normal reference.
    pub p_value: f64,
    /// Whether it is below the level.
    pub flagged: bool,
}
/// Points against a reference window.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Anomalies {
    /// Always `statistical_estimate`.
    pub evidence_class: &'static str,
    /// The hypothesis.
    pub hypothesis: String,
    /// Level of one point.
    pub level: f64,
    /// What it rests on.
    pub assumes: &'static str,
    /// Every point.
    pub points: Vec<Unusual>,
    /// What a flag means.
    pub meaning: &'static str,
}
fn median(v: impl Iterator<Item = f64>) -> f64 {
    let mut s: Vec<f64> = v.collect();
    s.sort_by(f64::total_cmp);
    let m = s.len() / 2;
    if s.len() % 2 == 1 { s[m] } else { f64::midpoint(s[m - 1], s[m]) }
}
/// Distance of new points from a reference window, by median and median
/// deviation. A short window misjudges the spread, so it needs at least 100 points.
///
/// # Errors
/// When the declaration is for another test, `min_reference` is below 100, or a number is not finite.
pub fn anomalies(reference: &[f64], points: &[f64], h: &Hypothesis, data_from: &str, min_reference: usize) -> Result<Outcome<Anomalies>> {
    let level = level!(h, Test::Anomaly, data_from);
    need(min_reference >= 100, "min_reference_of_100_required")?;
    need(reference.iter().chain(points).all(|x| x.is_finite()), "finite_number_required")?;
    if reference.len() < min_reference {
        return Outcome::abstained("reference_too_short");
    }
    let m = median(reference.iter().copied());
    let mad = median(reference.iter().map(|x| (x - m).abs()));
    if mad == 0.0 {
        return Outcome::abstained("no_spread_in_reference");
    }
    if points.is_empty() {
        return Outcome::abstained("no_points");
    }
    let level = level / points.len() as f64;
    let judge = |(index, x): (usize, &f64)| {
        let z = (x - m) / (mad * 1.482_602_218_505_602);
        let p = 2.0 * normal_cdf(-z.abs());
        Unusual { index, robust_z: sig(z), p_value: sig(p), flagged: p <= level }
    };
    Ok(Outcome::Estimated(Anomalies {
        evidence_class: ESTIMATE,
        hypothesis: h.declaration.id.clone(),
        level: sig(level),
        assumes: "normal, independent reference values; the level is approximate because the spread is estimated",
        points: points.iter().enumerate().map(judge).collect(),
        meaning: "Unusual against the window. The cause is not known.",
    }))
}

/// What is believed about a rate before the data.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Prior {
    /// Shape of a gamma distribution.
    pub shape: f64,
    /// Its rate.
    pub rate: f64,
    /// Where it comes from.
    pub basis: String,
}
/// Events that were counted.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct Events {
    /// How many.
    pub events: u32,
    /// Over how much time or how many units.
    pub exposure: f64,
    /// At least two.
    pub priors: Vec<Prior>,
    /// How much the answers under different priors can differ, as a factor.
    pub max_spread: f64,
    /// The least weight of the data.
    pub min_data_weight: f64,
}
/// The answer under one prior.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct ByPrior {
    /// Where the prior comes from.
    pub basis: String,
    /// Its mean.
    pub prior_mean: f64,
    /// The mean with the data.
    pub posterior_mean: f64,
    /// Weight of the data in it.
    pub weight_of_data: f64,
    /// 95% credible interval.
    pub interval_95: [f64; 2],
}
/// The lowest and the highest mean.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Means {
    /// Under the lowest prior.
    pub lowest: f64,
    /// Under the highest prior.
    pub highest: f64,
}
/// A rate of events.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Rate {
    /// Always `statistical_estimate`.
    pub evidence_class: &'static str,
    /// The hypothesis.
    pub hypothesis: String,
    /// Unit.
    pub unit: &'static str,
    /// Events.
    pub events: u32,
    /// Exposure.
    pub exposure: f64,
    /// Over all priors.
    pub posterior_means: Means,
    /// Over all priors.
    pub interval_95: Interval,
    /// Under each prior.
    pub by_prior: Vec<ByPrior>,
    /// Without a prior.
    pub observed_rate: f64,
    /// What it rests on.
    pub assumes: &'static str,
}
/// Rate of events under several declared priors. It abstains when priors
/// disagree, and when the data carry less weight than declared: similar priors
/// that agree with each other are not evidence.
///
/// # Errors
/// When the declaration is for another test, there are fewer than two priors, or a number is out of range.
pub fn event_rate(e: &Events, h: &Hypothesis, data_from: &str) -> Result<Outcome<Rate>> {
    level!(h, Test::EventRate, data_from);
    let positive = |x: f64| x.is_finite() && x > 0.0;
    let sound = positive(e.exposure) && e.max_spread > 1.0 && e.min_data_weight > 0.0 && e.min_data_weight < 1.0;
    need(sound, "events_exposure_spread_and_data_weight_required")?;
    let priors = e.priors.len() >= 2 && e.priors.iter().all(|p| positive(p.shape) && positive(p.rate) && !p.basis.is_empty());
    need(priors, "two_or_more_priors_with_a_basis_required")?;
    let one = |p: &Prior| {
        let (shape, rate) = (p.shape + f64::from(e.events), p.rate + e.exposure);
        let q = |q| Ok::<_, Error>(sig(gamma_quantile(q, shape)? / rate));
        Ok(ByPrior {
            basis: p.basis.clone(),
            prior_mean: sig(p.shape / p.rate),
            posterior_mean: sig(shape / rate),
            weight_of_data: sig(e.exposure / rate),
            interval_95: [q(0.025)?, q(0.975)?],
        })
    };
    let by_prior: Vec<ByPrior> = e.priors.iter().map(one).collect::<Result<_>>()?;
    let least = |f: fn(&ByPrior) -> f64| by_prior.iter().map(f).fold(f64::INFINITY, f64::min);
    let most = |f: fn(&ByPrior) -> f64| by_prior.iter().map(f).fold(f64::NEG_INFINITY, f64::max);
    let means = Means { lowest: least(|x| x.posterior_mean), highest: most(|x| x.posterior_mean) };
    let reason = if by_prior.iter().any(|x| x.weight_of_data < e.min_data_weight) {
        Some("too_little_data")
    } else if means.highest / means.lowest > e.max_spread {
        Some("prior_dominates")
    } else {
        None
    };
    let found = Rate {
        evidence_class: ESTIMATE,
        hypothesis: h.declaration.id.clone(),
        unit: "events per unit of exposure",
        events: e.events,
        exposure: e.exposure,
        posterior_means: means,
        interval_95: Interval { lower: least(|x| x.interval_95[0]), upper: most(|x| x.interval_95[1]) },
        by_prior,
        observed_rate: sig(f64::from(e.events) / e.exposure),
        assumes: "a constant rate and independent events",
    };
    Ok(match reason {
        None => Outcome::Estimated(found),
        Some(reason) => Outcome::Abstained { reason, hypothesis: None, found: Some(found) },
    })
}

/// A price path without drift.
#[derive(Clone, Copy, Debug, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Path {
    /// Standard deviation of one step.
    pub sigma: f64,
    /// Steps.
    pub periods: u32,
    /// The fall that is asked for.
    pub fall: f64,
    /// Number of paths.
    pub draws: u32,
}
/// A modelled probability.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Breach {
    /// Always `hypothesis`.
    pub evidence_class: &'static str,
    /// Part of the paths that fall as far.
    pub modelled_probability: f64,
    /// The same from the formula.
    pub closed_form: f64,
    /// Of the part.
    pub standard_error: f64,
    /// Paths that fall as far.
    pub hits: u32,
    /// Number of paths.
    pub draws: u32,
    /// Start of the generator.
    pub seed: i64,
    /// The hypothesis.
    pub hypothesis: String,
    /// What a reader should know.
    pub caution: &'static str,
}
/// Seeded simulation of the chance that a price falls by at least `fall` at the
/// end, under a log-normal without drift, next to its closed form. It is
/// trusted only when it reproduces the closed form.
///
/// # Errors
/// When the declaration is for another test or a number is out of range.
pub fn simulated_breach(x: &Path, seed: i64, h: &Hypothesis, data_from: &str) -> Result<Outcome<Breach>> {
    level!(h, Test::SimulatedBreach, data_from);
    let sound = x.sigma.is_finite() && x.sigma > 0.0 && x.periods >= 1 && x.fall > 0.0 && x.fall < 1.0 && x.draws >= 1_000 && is_safe(seed);
    need(sound, "simulation_inputs")?;
    let sd = x.sigma * f64::from(x.periods).sqrt();
    let cut = libm::log(1.0 - x.fall);
    let exact = normal_cdf((cut + (sd * sd) / 2.0) / sd);
    let mut r = Prng::new(seed.cast_unsigned());
    let mut hits = 0u32;
    for _ in 0..x.draws {
        let end = (0..x.periods).fold(0.0, |a, _| a + (x.sigma * r.normal() - (x.sigma * x.sigma) / 2.0));
        hits += u32::from(end <= cut);
    }
    let draws = f64::from(x.draws);
    let p = f64::from(hits) / draws;
    let se = ((exact * (1.0 - exact)) / draws).sqrt();
    let found = Breach {
        evidence_class: "hypothesis",
        modelled_probability: sig(p),
        closed_form: sig(exact),
        standard_error: sig(se),
        hits,
        draws: x.draws,
        seed,
        hypothesis: h.declaration.id.clone(),
        caution: "A probability under a log-normal model, not an observed frequency. Real tails are usually heavier.",
    };
    let reason = if (p - exact).abs() > 4.0 * se + 1.0 / draws { "simulation_disagrees_with_closed_form" } else { "too_few_simulated_events" };
    Ok(if hits >= 30 && reason == "too_few_simulated_events" {
        Outcome::Estimated(found)
    } else {
        Outcome::Abstained { reason, hypothesis: None, found: Some(found) }
    })
}
