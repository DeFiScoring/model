//! Research defaults. They are not product thresholds and nothing outside this
//! crate reads them. Every calibration and every verdict carries the digest of
//! the configuration that produced it.
use crate::{Error, Result, observation, robust::Estimator, state::LIMITS};
use dsi_replay::canonical::digest;
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// The settings of calibration and classification.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Config {
    /// One decision for each subject in each tick.
    pub tick_ms: i64,
    /// How long the replay waits for records delivered out of order.
    pub lateness_ms: i64,
    /// Records that may wait.
    pub max_buffer: i64,
    /// Subjects that may be held.
    pub max_subjects: i64,
    /// A record further ahead than this many ticks is refused.
    pub max_gap_ticks: i64,
    /// Earlier readings that define the usual level.
    pub window: i64,
    /// Fewer calibration samples than this give no threshold.
    pub min_history: i64,
    /// Measure of the usual level and its spread.
    pub estimator: Estimator,
    /// Spreads that are still usual.
    pub k: i64,
    /// The limit of [`Estimator::Fixed`].
    pub fixed_ppm: i64,
    /// The smallest move that can matter, also when the spread is zero.
    pub move_floor_ppm: i64,
    /// The smallest distance between sources that can matter.
    pub divergence_floor_ppm: i64,
    /// A reading dated later than its own collection by more than this is a clock error.
    pub skew_ms: i64,
    /// The smallest delay that can matter.
    pub delay_floor_ms: i64,
    /// Blocks behind that can matter on a fast chain.
    pub lag_floor_blocks: i64,
    /// Time behind that can matter on a slow chain.
    pub lag_floor_ms: i64,
    /// The shortest stop that can matter.
    pub stall_floor_ms: i64,
    /// A finality stall is claimed only when more than this many usual updates are missing.
    pub finality_missed: i64,
    /// Fewer updates than this in the calibration window support an abstention and not a claim. Fewer than 3 support nothing.
    pub finality_min_updates: i64,
    /// Usual waits after which a source is silent.
    pub silence_cadences: i64,
    /// Share of a complete answer that may be missing.
    pub complete_slack_ppm: i64,
    /// Repeats of one reading inside `hold_ticks` before it counts as a fault.
    pub repeat_limit: i64,
    /// Equal values in a row that make a diverging feed a stale one.
    pub frozen: i64,
    /// How long a dated event (reorganization, correction, bad clock) stays the explanation.
    pub hold_ticks: i64,
    /// A record further ahead than this moves the clock only when a second source confirms it.
    pub jump_ticks: i64,
    /// Our own header replay: the one source of linked reorganizations that needs no calibration.
    pub replay_source: String,
    /// Verdicts of one subject that a correction can still recompute.
    pub retain_verdicts: i64,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            tick_ms: 60_000,
            lateness_ms: 120_000,
            max_buffer: 20_000,
            max_subjects: 512,
            max_gap_ticks: 10_080,
            window: 12,
            min_history: 30,
            estimator: Estimator::Mad,
            k: 6,
            fixed_ppm: 20_000,
            move_floor_ppm: 1_500,
            divergence_floor_ppm: 1_500,
            skew_ms: 5_000,
            delay_floor_ms: 60_000,
            lag_floor_blocks: 10,
            lag_floor_ms: 120_000,
            stall_floor_ms: 180_000,
            finality_missed: 2,
            finality_min_updates: 8,
            silence_cadences: 3,
            complete_slack_ppm: 10_000,
            repeat_limit: 3,
            frozen: 4,
            hold_ticks: 10,
            jump_ticks: 10,
            replay_source: "replay.local".into(),
            retain_verdicts: 40,
        }
    }
}

impl Config {
    /// Changes to the defaults from a JSON object.
    ///
    /// # Errors
    /// On an unknown setting or one outside its range.
    pub fn read(over: &Value) -> Result<Self> {
        let defaults = Self::default().to_value()?;
        if over.as_object().is_none_or(|o| o.keys().any(|k| defaults.get(k).is_none())) {
            return Err(Error::usage("unknown_setting"));
        }
        let c: Self = serde_json::from_value(over.clone()).map_err(|_| Error::usage("bad_setting"))?;
        c.checked()
    }
    /// This configuration, when every setting is in its range.
    ///
    /// # Errors
    /// Otherwise.
    pub fn checked(self) -> Result<Self> {
        for (name, v) in self.to_value()?.as_object().into_iter().flatten() {
            let least = i64::from(!matches!(name.as_str(), "lateness_ms" | "skew_ms" | "complete_slack_ppm"));
            // The upper bound keeps every product of settings inside the integers.
            if v.as_i64().is_some_and(|n| n < least || n > 1 << 30) {
                return Err(Error::usage("bad_setting").with(name));
            }
        }
        if !observation::is_replay_name(&self.replay_source) {
            return Err(Error::usage("bad_setting").with("replay_source"));
        }
        // What one read may scan plus the retained verdicts must fit in the stored history,
        // or a recomputed verdict could rest on less than the first one.
        let fits = |n: i64, most: usize| usize::try_from(n).is_ok_and(|n| n <= most);
        if !fits(self.window, LIMITS.scan - 1) || !fits(self.retain_verdicts, LIMITS.slots - LIMITS.scan) {
            return Err(Error::usage("history_too_short"));
        }
        Ok(self)
    }
    fn to_value(&self) -> Result<Value> {
        serde_json::to_value(self).map_err(|_| Error::usage("bad_setting"))
    }
    /// Names this configuration.
    ///
    /// # Errors
    /// When a setting is not a safe integer.
    pub fn digest(&self) -> Result<String> {
        digest(&self.to_value()?)
    }
    /// How long a dated event stays the explanation.
    pub(crate) const fn hold(&self) -> i64 {
        self.hold_ticks * self.tick_ms
    }
    pub(crate) fn window(&self) -> usize {
        usize::try_from(self.window).unwrap_or(usize::MAX)
    }
    pub(crate) fn enough(&self, n: usize) -> bool {
        i64::try_from(n).is_ok_and(|n| n >= self.min_history)
    }
}
