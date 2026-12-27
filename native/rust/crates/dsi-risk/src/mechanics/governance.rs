//! Changes of the rules: when a scheduled one can take effect, and whether a
//! user can leave before it. See the methods `upgrade-window` and `parameter-change`.
use super::need;
use crate::{Result, U256};
use dsi_replay::canonical::compare;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

/// One scheduled change. A field is `None` where the step did not happen. Times are in seconds.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Operation {
    /// When it was announced.
    pub scheduled_at: Option<u64>,
    /// How long it has to wait.
    pub delay: u64,
    /// When it ran.
    pub executed_at: Option<u64>,
    /// When it was called off.
    pub cancelled_at: Option<u64>,
}
/// Where an operation stands.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Stage {
    /// Not announced, or called off.
    Unset,
    /// Announced, and its time has not come.
    Waiting,
    /// It can run.
    Ready,
    /// It ran.
    Done,
}
/// State of an operation at the time `at`, from what was known then, and the moment from which it can run.
///
/// # Errors
/// When the record contradicts itself or the minimum delay.
pub fn operation_state(op: &Operation, at: u64, min_delay: u64) -> Result<(Stage, Option<u64>)> {
    let Some(scheduled) = op.scheduled_at.filter(|s| *s <= at) else { return Ok((Stage::Unset, None)) };
    need(op.delay >= min_delay, "delay_below_minimum")?;
    let ready = scheduled.saturating_add(op.delay);
    need(op.executed_at.is_none_or(|x| x >= ready && op.cancelled_at.is_none()), "executed_early_or_cancelled")?;
    need(op.cancelled_at.is_none_or(|x| x >= scheduled), "bad_operation")?;
    let happened = |x: Option<u64>| x.is_some_and(|x| x <= at);
    let stage = match () {
        () if happened(op.executed_at) => Stage::Done,
        () if happened(op.cancelled_at) => Stage::Unset,
        () if ready > at => Stage::Waiting,
        () => Stage::Ready,
    };
    Ok((stage, Some(ready)))
}

/// One way to change the rules. The delay is in seconds, or `None` when it is unknown.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Path {
    /// Its name.
    pub id: String,
    /// How long a change over this path waits. It has to be stated, also when it is unknown.
    #[serde(deserialize_with = "Option::deserialize")]
    pub delay: Option<u64>,
}
/// The path with the shortest known delay.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Shortest {
    /// Its name.
    pub id: String,
    /// Its delay.
    pub delay: u64,
}
/// Whether a user can leave before a change.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Window {
    /// `cannot_leave_in_time`, `unknown` or `can_leave_in_time`.
    pub state: &'static str,
    /// Seconds that notice and exit take.
    pub needed: u64,
    /// The path that decides.
    pub shortest: Option<Shortest>,
    /// Seconds that are left over on it.
    pub spare: Option<i128>,
    /// Paths with an unknown delay, sorted.
    pub unknown: Vec<String>,
    /// Paths without any delay, sorted.
    pub without_delay: Vec<String>,
}
/// The shortest known path decides. One unknown path makes a good answer impossible.
///
/// # Errors
/// Without any path.
pub fn exit_window(paths: &[Path], exit_seconds: u64, notice_seconds: u64) -> Result<Window> {
    need(!paths.is_empty(), "path_required")?;
    let needed = exit_seconds.saturating_add(notice_seconds);
    let mut order: Vec<&Path> = paths.iter().collect();
    order.sort_by(|a, b| a.delay.cmp(&b.delay).then_with(|| compare(&a.id, &b.id)));
    let ids = |keep: fn(Option<u64>) -> bool| order.iter().filter(|p| keep(p.delay)).map(|p| p.id.clone()).collect::<Vec<_>>();
    let (unknown, without_delay) = (ids(|d| d.is_none()), ids(|d| d == Some(0)));
    let shortest = order.iter().find_map(|p| Some(Shortest { id: p.id.clone(), delay: p.delay? }));
    let state = match &shortest {
        Some(s) if s.delay < needed => "cannot_leave_in_time",
        _ if !unknown.is_empty() => "unknown",
        _ => "can_leave_in_time",
    };
    let spare = shortest.as_ref().map(|s| i128::from(s.delay) - i128::from(needed));
    Ok(Window { state, needed, shortest, spare, unknown, without_delay })
}

/// Whom a change of parameters hurts. Each list is sorted.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Change {
    /// They can be liquidated the moment the change takes effect, although no price moved.
    pub exposed: Vec<String>,
    /// They no longer can.
    pub relieved: Vec<String>,
    /// They could before and after.
    pub already: Vec<String>,
    /// The test could not tell.
    pub unknown: Vec<String>,
}
/// `eligible(account, parameters)` is the protocol's own test. It gives `None` when it cannot tell.
///
/// # Errors
/// When an account is listed twice.
pub fn parameter_change<A, P>(accounts: &[(&str, A)], eligible: impl Fn(&A, &P) -> Option<bool>, before: &P, after: &P) -> Result<Change> {
    need(accounts.iter().map(|a| a.0).collect::<HashSet<_>>().len() == accounts.len(), "account_listed_twice")?;
    let mut out = Change::default();
    for (id, a) in accounts {
        let list = match (eligible(a, before), eligible(a, after)) {
            (Some(true), Some(true)) => &mut out.already,
            (Some(false), Some(true)) => &mut out.exposed,
            (Some(true), Some(false)) => &mut out.relieved,
            (Some(false), Some(false)) => continue,
            _ => &mut out.unknown,
        };
        list.push((*id).into());
    }
    for list in [&mut out.exposed, &mut out.relieved, &mut out.already, &mut out.unknown] {
        list.sort_by(|a, b| compare(a, b));
    }
    Ok(out)
}
/// The least repayment that keeps an account safe, or `None` when not even full
/// repayment does. `eligible_with(debt)` must not turn true as the debt falls.
pub fn repayment_to_stay_safe(debt: U256, eligible_with: impl Fn(U256) -> bool) -> Option<U256> {
    if !eligible_with(debt) {
        return Some(U256::ZERO);
    }
    if eligible_with(U256::ZERO) {
        return None;
    }
    let (mut safe, mut broken) = (U256::ZERO, debt);
    loop {
        let half = broken.minus_or_zero(safe).over(U256::new(2)).ok()?;
        if half.is_zero() {
            return debt.minus(safe).ok();
        }
        let mid = safe.plus(half).ok()?;
        *(if eligible_with(mid) { &mut broken } else { &mut safe }) = mid;
    }
}
