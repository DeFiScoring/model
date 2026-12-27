//! Scores verdicts against labels, for each incident family.
//!
//! Unit of recall: one label, an incident on one subject. Unit of precision: one
//! alarm, a run of verdicts with one named category on one subject. Verdicts are
//! categories and not probabilities, so calibration means only this: how often
//! is an alarm right at each stated certainty?
//!
//! Rates are for reports. No verdict, limit or label depends on one.
#![allow(clippy::float_arithmetic, clippy::cast_precision_loss)] // shares and intervals of counts in a report
use crate::Result;
use crate::calibrate::{Window, calibrate};
use crate::classify::{Category, Certainty};
use crate::config::Config;
use crate::engine::{Engine, Event, Stats};
use crate::observation::{Draft, Time, fixed, ppm};
use crate::synthetic::{Label, Scenario};
use dsi_replay::canonical::digest;
use num_bigint::BigInt;
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, BTreeSet};

/// One replay of one tape.
#[derive(Clone, Debug)]
pub struct Run {
    /// Verdicts and restatements in decision order.
    pub events: Vec<Event>,
    /// Digest over all of them.
    pub digest: String,
    /// Counters.
    pub stats: Stats,
    /// Digest of the calibration.
    pub calibration: String,
    /// Length of a tick.
    pub tick_ms: i64,
}
/// Runs one tape from calibration to the last tick.
///
/// # Errors
/// When a record is malformed or a setting is out of range.
pub fn run_scenario(x: &Scenario, config: &Config) -> Result<Run> {
    let records = x.read()?;
    let calibration = calibrate(&records, Window { from: x.from, to: x.start }, config)?;
    let (name, mut events) = (calibration.digest.clone(), vec![]);
    let mut engine = Engine::new(calibration, config.clone(), x.start, |e: &Event| events.push(e.clone()))?;
    engine.prime(&records)?;
    for r in records.into_iter().filter(|r| r.known() > x.start.ms) {
        engine.push(r)?;
    }
    engine.advance(x.end)?;
    let (digest, stats) = (engine.digest().to_owned(), engine.stats().clone());
    drop(engine);
    Ok(Run { events, digest, stats, calibration: name, tick_ms: config.tick_ms })
}

/// What a scorer sees of one decision.
#[derive(Clone, Debug)]
pub struct Said {
    /// `network|subject|metric`.
    pub subject: String,
    /// The tick.
    pub at: i64,
    /// The main explanation.
    pub category: Category,
    /// Its cause.
    pub cause: Option<&'static str>,
    /// Its support.
    pub certainty: Option<Certainty>,
    /// Categories of the further explanations.
    pub findings: Vec<Category>,
    /// The last recomputed category.
    pub restated: Option<Category>,
}
/// The decisions of a run with the last word on each.
#[must_use]
pub fn said(events: &[Event]) -> Vec<Said> {
    let after = events.iter().filter_map(Event::restatement).filter_map(|r| Some(((r.subject.as_str(), r.at?.ms), r.after.as_ref()?.category)));
    let last: BTreeMap<_, _> = after.collect();
    let one = |v: &crate::classify::Verdict| Said {
        subject: v.subject.clone(),
        at: v.at.ms,
        category: v.finding.category,
        cause: v.finding.cause,
        certainty: v.finding.certainty,
        findings: v.findings.iter().map(|f| f.category).collect(),
        restated: last.get(&(v.subject.as_str(), v.at.ms)).copied(),
    };
    events.iter().filter_map(Event::verdict).map(|d| one(&d.verdict)).collect()
}

/// The usual simple monitor, as a comparison: one main feed, one check feed,
/// fixed limits. It knows nothing about upstreams, chains, models or history.
///
/// Returns its decisions and their digest.
///
/// # Errors
/// Never for ordinary input.
pub fn fixed_threshold(records: &[Draft], start: Time, end: Time) -> Result<(Vec<Said>, String)> {
    const MOVE_PPM: i64 = 20_000;
    const APART_PPM: i64 = 20_000;
    const TICK: i64 = 60_000;
    const SILENT: i64 = 3 * TICK;
    type Row<'a> = (i64, &'a str, Option<BigInt>);
    let mut series: BTreeMap<String, Vec<Row<'_>>> = BTreeMap::new();
    for o in records.iter().filter_map(Draft::reading) {
        series.entry(o.subject_key()).or_default().push((o.first_known_at.ms, &o.provider, o.value.as_deref().and_then(fixed)));
    }
    let mut out = vec![];
    for (key, mut rows) in series {
        rows.sort_by_key(|r| r.0);
        let names: BTreeSet<&str> = rows.iter().map(|r| r.1).collect();
        let mut names = names.into_iter();
        let (main, check) = (names.next(), names.next());
        let mut last: BTreeMap<&str, (i64, &BigInt)> = BTreeMap::new();
        let mut before: Option<&BigInt> = None;
        let mut rows = rows.iter().peekable();
        let mut t = start.ms + TICK;
        while t <= end.ms {
            while let Some((known, p, n)) = rows.next_if(|r| r.0 <= t) {
                last.extend(n.as_ref().map(|n| (*p, (*known, n))));
            }
            let of = |p: Option<&str>| last.get(p?).copied();
            let far = |a: &BigInt, b: &BigInt, most| ppm(a, b, &BigInt::ZERO).abs() > most;
            let category = match (of(main), of(check)) {
                (None, _) => Category::ProviderIncident,
                (Some((known, _)), _) if t - known > SILENT => Category::ProviderIncident,
                (Some((_, a)), Some((_, b))) if far(a, b, APART_PPM) => Category::ProviderIncident,
                (Some((_, a)), _) if before.is_some_and(|b| far(a, b, MOVE_PPM)) => Category::LegitimateChange,
                _ => Category::Quiet,
            };
            before = of(main).map(|x| x.1).or(before);
            out.push(Said { subject: key.clone(), at: t, category, cause: None, certainty: None, findings: vec![], restated: None });
            t += TICK;
        }
    }
    let event = |e: &Said| json!({ "kind": "verdict", "subject": e.subject, "at": Time::long(e.at), "category": e.category, "cause": null, "certainty": null, "findings": [] });
    let digest = digest(&out.iter().map(event).collect())?;
    Ok((out, digest))
}

/// How one incident was seen.
#[derive(Clone, Debug)]
#[allow(missing_docs)] // the names say it
pub struct Seen {
    pub family: String,
    pub seed: String,
    pub subject: String,
    pub category: Category,
    pub detected: bool,
    /// It was only a further explanation.
    pub only_beside: bool,
    /// Ticks until it was named.
    pub latency_ticks: Option<i64>,
    /// Ticks until any sign of it.
    pub first_sign_ticks: Option<i64>,
    pub ticks: i64,
    pub right: i64,
    pub abstained: i64,
    pub wrong: i64,
    pub cause_right: Option<bool>,
    /// Ticks with a corrected answer, and how many of them are right.
    pub corrected: Option<(i64, i64)>,
}
/// A run of verdicts with one named category on one subject.
#[derive(Clone, Debug)]
#[allow(missing_docs)] // the names say it
pub struct Alarm {
    pub family: String,
    pub subject: String,
    pub category: Category,
    pub from: i64,
    pub to: i64,
    pub certainty: Option<Certainty>,
    pub right: bool,
}
/// The comparison of one run with its labels.
#[derive(Clone, Debug, Default)]
#[allow(missing_docs)] // the names say it
pub struct Score {
    pub family: String,
    pub labels: Vec<Seen>,
    pub alarms: Vec<Alarm>,
    /// Ticks outside incidents: all, with an alarm, with an abstention.
    pub quiet: [i64; 3],
    /// Ticks with a named category: all, right, and those shortly after an incident.
    pub claimed: [i64; 3],
}

/// What a score compares with.
#[derive(Clone, Copy, Debug)]
pub struct Truths<'a> {
    /// Name of the family.
    pub family: &'a str,
    /// Seed of the tape.
    pub seed: &'a str,
    /// First tick that is decided.
    pub start: Option<Time>,
    /// The incidents.
    pub labels: &'a [Label],
}
impl<'a> From<&'a Scenario> for Truths<'a> {
    fn from(x: &'a Scenario) -> Self {
        Self { family: &x.family, seed: &x.seed, start: Some(x.start), labels: &x.labels }
    }
}
/// Ticks after an incident in which windows are still emptying. They are neither quiet nor part of the incident.
const SETTLE: i64 = 12;
/// The nearest whole number of ticks, and a tie upward.
const fn ticks(ms: i64, tick_ms: i64) -> i64 {
    (2 * ms + tick_ms).div_euclid(2 * tick_ms)
}
fn count<T>(xs: impl IntoIterator<Item = T>, f: impl Fn(&T) -> bool) -> i64 {
    xs.into_iter().filter(f).fold(0, |n, _| n + 1)
}

/// Compares one run with its labels. An alarm is right only when it starts after
/// the incident does and names an accepted category while the incident lasts.
#[must_use]
pub fn score<'a>(x: impl Into<Truths<'a>>, verdicts: &[Said], tick_ms: i64) -> Score {
    let x: Truths<'_> = x.into();
    let mut out = Score { family: x.family.to_owned(), ..Score::default() };
    let subjects: BTreeSet<&str> = verdicts.iter().map(|v| v.subject.as_str()).chain(x.labels.iter().map(|l| l.subject.as_str())).collect();
    for subject in subjects {
        let mine: Vec<&Said> = verdicts.iter().filter(|v| v.subject == subject).collect();
        let truth: Vec<&Label> = x.labels.iter().filter(|l| l.subject == subject).collect();
        let accepts = |l: &Label, c: Category| l.category == c || l.accept.as_ref().is_some_and(|a| a.contains(&c));
        let mut alarms: Vec<Alarm> = vec![];
        for v in &mine {
            let during: Vec<_> = truth.iter().filter(|l| v.at > l.from.ms && v.at <= l.to.ms).collect();
            let settling = during.is_empty() && truth.iter().any(|l| v.at > l.to.ms && v.at <= l.to.ms + SETTLE * tick_ms);
            if during.is_empty() && !settling {
                // A further explanation raises an alert too.
                let alarmed = v.category.attributes() || v.findings.iter().any(|c| c.attributes());
                out.quiet[0] += 1;
                out.quiet[1] += i64::from(alarmed);
                out.quiet[2] += i64::from(!alarmed && v.category != Category::Quiet);
            }
            if !v.category.attributes() {
                continue;
            }
            if settling {
                out.claimed[2] += 1;
            } else {
                out.claimed[0] += 1;
                out.claimed[1] += i64::from(during.iter().any(|l| accepts(l, v.category)));
            }
            match alarms.last_mut() {
                Some(last) if last.category == v.category && last.to == v.at - tick_ms => last.to = v.at,
                _ => alarms.push(Alarm {
                    family: x.family.to_owned(),
                    subject: subject.to_owned(),
                    category: v.category,
                    from: v.at,
                    to: v.at,
                    certainty: v.certainty,
                    right: truth.iter().any(|l| accepts(l, v.category) && v.at > l.from.ms && v.at <= l.to.ms),
                }),
            }
        }
        out.alarms.append(&mut alarms);
        for l in truth {
            let inside: Vec<_> = mine.iter().filter(|v| v.at > l.from.ms && v.at <= l.to.ms).collect();
            let hit = inside.iter().find(|v| accepts(l, v.category));
            let first = inside.iter().find(|v| v.category != Category::Quiet);
            let beside = inside.iter().any(|v| v.findings.iter().any(|c| accepts(l, *c)));
            // The last word on every tick that was decided before the correction came.
            let corrected = l.corrected_at.map(|at| {
                let until = x.start.map_or(l.to.ms, |s| l.to.ms.min(s.ms + at * tick_ms));
                let finals: Vec<_> = inside.iter().filter(|v| v.at <= until).map(|v| v.restated.unwrap_or(v.category)).collect();
                (count(&finals, |_| true), count(&finals, |c| Some(**c) == l.corrected))
            });
            let after = |v: &&&&Said| (v.at - l.from.ms) / tick_ms;
            out.labels.push(Seen {
                family: x.family.to_owned(),
                seed: x.seed.to_owned(),
                subject: subject.to_owned(),
                category: l.category,
                detected: hit.is_some(),
                only_beside: hit.is_none() && beside,
                latency_ticks: hit.as_ref().map(after),
                first_sign_ticks: first.as_ref().map(after),
                ticks: count(&inside, |_| true).max(ticks(l.to.ms - l.from.ms, tick_ms)),
                right: count(&inside, |v| accepts(l, v.category)),
                abstained: count(&inside, |v| v.category.abstains()),
                wrong: count(&inside, |v| v.category.attributes() && !accepts(l, v.category)),
                cause_right: l
                    .causes
                    .as_ref()
                    .filter(|_| hit.is_some())
                    .map(|causes| inside.iter().any(|v| v.cause.is_some_and(|c| causes.iter().any(|x| x == c)))),
                corrected,
            });
        }
    }
    out
}

/// 95% Wilson interval. Cases of one family share a design, so it is optimistic: read it as a lower bound on the uncertainty.
#[must_use]
pub fn interval(k: i64, n: i64) -> Option<[f64; 2]> {
    if n == 0 {
        return None;
    }
    let (z, n) = (1.959_964, n as f64);
    let p = k as f64 / n;
    let d = 1.0 + (z * z) / n;
    let c = (p + (z * z) / (2.0 * n)) / d;
    let h = (z * ((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n)).sqrt()) / d;
    Some([round((c - h).max(0.0)), round((c + h).min(1.0))])
}
fn round(x: f64) -> f64 {
    (x * 1_000.0 + 0.5).floor() / 1_000.0
}
/// Three decimals as a JSON number, whole when it is whole.
fn number(x: f64) -> Value {
    if x == x.trunc() { json!(if x == 0.0 { 0 } else { 1 }) } else { json!(x) }
}
fn ratio(k: i64, n: i64) -> Value {
    let rate = if n == 0 { Value::Null } else { number(round(k as f64 / n as f64)) };
    json!({ "k": k, "n": n, "rate": rate, "ci95": interval(k, n).map(|i| i.map(number)) })
}
fn middle(mut xs: Vec<i64>) -> Option<i64> {
    xs.sort_unstable();
    xs.get(xs.len().checked_sub(1)? / 2).copied()
}

fn block(scores: &[&Score]) -> Value {
    let labels: Vec<&Seen> = scores.iter().flat_map(|s| &s.labels).collect();
    let alarms: Vec<&Alarm> = scores.iter().flat_map(|s| &s.alarms).collect();
    let sum = |f: &dyn Fn(&Score) -> i64| scores.iter().map(|s| f(s)).sum::<i64>();
    let of = |f: &dyn Fn(&Seen) -> i64| labels.iter().map(|l| f(l)).sum::<i64>();
    let all = |xs: usize| i64::try_from(xs).unwrap_or(i64::MAX);
    let (n, found, ticks) = (all(labels.len()), of(&|l| l.detected.into()), of(&|l| l.ticks));
    let latency: Vec<i64> = labels.iter().filter_map(|l| l.latency_ticks).collect();
    let missed = if n == 0 { Value::Null } else { number(round(1.0 - found as f64 / n as f64)) };
    let [quiet, claimed] = [&|i: usize| sum(&|s| s.quiet[i]), &|i: usize| sum(&|s| s.claimed[i])] as [&dyn Fn(usize) -> i64; 2];
    json!({
        "recall": ratio(found, n), "false_negative_rate": missed, "time_right": ratio(of(&|l| l.right), ticks), "found_only_beside": of(&|l| l.only_beside.into()),
        "precision": ratio(count(&alarms, |a| a.right), all(alarms.len())), "tick_precision": ratio(claimed(1), claimed(0)), "alarm_ticks_after_end": claimed(2),
        "false_positive_rate": ratio(quiet(1), quiet(0)),
        "latency_ticks": { "median": middle(latency.clone()), "max": latency.iter().max() },
        "abstention_in_incidents": ratio(of(&|l| l.abstained), ticks), "abstention_in_quiet": ratio(quiet(2), quiet(0)), "wrong_ticks": ratio(of(&|l| l.wrong), ticks),
        "cause_named": ratio(of(&|l| i64::from(l.cause_right == Some(true))), of(&|l| i64::from(l.cause_right.is_some()))),
        "correction_accuracy": ratio(of(&|l| l.corrected.map_or(0, |c| c.1)), of(&|l| l.corrected.map_or(0, |c| c.0))),
    })
}
/// The report over many tapes.
#[must_use]
pub fn summarize(scores: &[Score]) -> Value {
    let labels: Vec<&Seen> = scores.iter().flat_map(|s| &s.labels).collect();
    let alarms: Vec<&Alarm> = scores.iter().flat_map(|s| &s.alarms).collect();
    let kinds: BTreeSet<&str> = labels.iter().map(|l| l.category.name()).chain(alarms.iter().map(|a| a.category.name())).collect();
    let by_category = kinds.into_iter().map(|c| {
        let mine = |x: Category| x.name() == c;
        let recall = ratio(count(&labels, |l| mine(l.category) && l.detected), count(&labels, |l| mine(l.category)));
        let precision = ratio(count(&alarms, |a| mine(a.category) && a.right), count(&alarms, |a| mine(a.category)));
        let abstains = Category::from_name(c).is_some_and(Category::abstains);
        (c.to_owned(), json!({ "recall": recall, "precision": if abstains { Value::Null } else { precision } }))
    });
    let by_category: Map<String, Value> = by_category.collect();
    let families: BTreeSet<&str> = scores.iter().map(|s| s.family.as_str()).collect();
    let by_family: Map<String, Value> =
        families.into_iter().map(|f| (f.to_owned(), block(&scores.iter().filter(|s| s.family == f).collect::<Vec<_>>()))).collect();
    let by_certainty: Map<String, Value> = Certainty::ALL
        .iter()
        .map(|c| (c.name().to_owned(), ratio(count(&alarms, |a| a.certainty == Some(*c) && a.right), count(&alarms, |a| a.certainty == Some(*c)))))
        .collect();
    let overall = block(&scores.iter().collect::<Vec<_>>());
    json!({ "scenarios": scores.len(), "overall": overall, "by_category": by_category, "by_family": by_family, "by_certainty": by_certainty })
}

/// Ticks by which `ours` names an incident correctly before `other` shows any sign of it. Both must see it.
#[must_use]
pub fn lead_time(ours: &[Score], other: &[Score]) -> Value {
    fn key(l: &Seen) -> (&str, &str, &str, Category) {
        (&l.family, &l.seed, &l.subject, l.category)
    }
    let theirs: BTreeMap<_, _> = other.iter().flat_map(|s| &s.labels).map(|l| (key(l), l.first_sign_ticks)).collect();
    let (mut leads, mut only_ours, mut only_other) = (vec![], 0, 0);
    for l in ours.iter().flat_map(|s| &s.labels) {
        match (l.latency_ticks, theirs.get(&key(l)).copied().flatten()) {
            (Some(mine), Some(sign)) => leads.push(sign - mine),
            (Some(_), None) => only_ours += 1,
            (None, Some(_)) => only_other += 1,
            (None, None) => {}
        }
    }
    json!({
        "both": leads.len(), "median_lead_ticks": middle(leads.clone()), "earlier": count(&leads, |x| **x > 0), "same": count(&leads, |x| **x == 0),
        "later": count(&leads, |x| **x < 0), "only_ours": only_ours, "only_other": only_other,
    })
}
