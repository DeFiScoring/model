//! Scores the classifier and the monitor against the same truth about each feed.
//!
//! A feed is flagged by the classifier when a finding names it with a cause that
//! says it is absent, empty or old. That mapping is generous to the classifier:
//! an abstention that names the feed counts as found.
use super::{Reorg, TICKS, Tape, tape};
use dsi_anomaly::availability::{FeedState, Monitor, Policy, Rhythms, Said};
use dsi_anomaly::config::Config;
use dsi_anomaly::evaluate::{interval, run_scenario};
use dsi_anomaly::synthetic::TICK;
use dsi_replay::canonical::digest;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub const CAUSES: &[&str] = &[
    "outage",
    "outage_partial",
    "missing_data",
    "stale_feed",
    "block_lag",
    "source_delay",
    "all_sources_failed",
    "no_independent_contrast",
    "lineage_unknown",
];
/// Ticks after an incident that count neither as quiet nor as part of it, as in `evaluate`.
const SETTLE: i64 = 12;

/// What one method said about one tape.
#[derive(Default)]
pub struct Heard {
    /// Subject, feed and tick.
    pub flags: BTreeSet<(String, String, i64)>,
    pub not_judged: BTreeSet<(String, String, i64)>,
    pub asked: bool,
    pub confirmed: bool,
    pub digest: String,
}
pub fn control(t: &Tape, config: &Config) -> Heard {
    let run = run_scenario(&t.scenario, config).unwrap();
    let mut out = Heard { digest: run.digest, ..Heard::default() };
    for v in run.events.iter().filter_map(|e| e.verdict()).map(|d| &d.verdict) {
        let i = (v.at.ms - t.scenario.start.ms) / TICK;
        for f in v.all() {
            let cause = f.cause.unwrap_or("");
            out.asked |= cause == "unconfirmed_reorganization";
            out.confirmed |= ["reorganization", "finalized_block_replaced"].contains(&cause);
            if CAUSES.contains(&cause) {
                out.flags.extend(f.providers.iter().map(|p| (v.subject.clone(), p.clone(), i)));
            }
        }
    }
    out
}
pub fn listen(t: &Tape, policy: &Policy, mut each: impl FnMut(&Said)) -> Monitor {
    let records = t.scenario.read().unwrap();
    let rhythms = Rhythms::learn(&records, t.scenario.from, t.scenario.start, policy).unwrap();
    let mut m = Monitor::new(rhythms, policy.clone(), t.scenario.start).unwrap();
    m.prime(&records);
    for r in records.into_iter().filter(|r| r.known() > t.scenario.start.ms) {
        m.push(r);
    }
    m.advance(t.scenario.end, &mut each).unwrap();
    m
}
pub fn challenger(t: &Tape, policy: &Policy) -> Heard {
    let mut out = Heard::default();
    let start = t.scenario.start.ms;
    let m = listen(t, policy, |said| {
        let i = (said.at.ms - start) / TICK;
        for s in &said.subjects {
            for (feed, state) in &s.feeds {
                let key = || (s.subject.clone(), feed.clone(), i);
                if state.fails() {
                    out.flags.insert(key());
                } else if *state == FeedState::NotJudged {
                    out.not_judged.insert(key());
                }
            }
        }
        out.asked |= said.reorganizations.iter().any(|r| r.state == "evidence_requested");
        out.confirmed |= said.reorganizations.iter().any(|r| r.state == "confirmed");
    });
    out.digest = m.digest().to_owned();
    out
}

/// Scores the read-only projection on the same per-source availability facts.
/// A report awaiting a verified replay is never counted as a confirmed removal.
pub fn shadow(t: &Tape, policy: &Policy) -> Heard {
    let records = t.scenario.read().unwrap();
    let rhythms = Rhythms::learn(&records, t.scenario.from, t.scenario.start, policy).unwrap();
    let subjects: Vec<_> = rhythms.feeds.keys().cloned().collect();
    let mut m = Monitor::new(rhythms, policy.clone(), t.scenario.start).unwrap();
    m.prime(&records);
    for r in records.into_iter().filter(|r| r.known() > t.scenario.start.ms) {
        assert!(m.push(r));
    }
    let mut out = Heard::default();
    for i in 1..=(t.scenario.end.ms - t.scenario.start.ms) / TICK {
        m.advance(t.scenario.start.plus(i * TICK), |_| {}).unwrap();
        for key in &subjects {
            let view = m.shadow(key).unwrap();
            for f in view.feeds {
                let key = (key.clone(), f.source, i);
                if f.status.fails() {
                    out.flags.insert(key);
                } else if f.status == FeedState::NotJudged {
                    out.not_judged.insert(key);
                }
            }
            out.asked |= !view.removals.is_empty();
        }
    }
    out.digest = m.digest().to_owned();
    out
}

#[derive(Clone, Debug, Default)]
pub struct Score {
    pub incidents: i64,
    pub found: i64,
    pub delays: Vec<i64>,
    pub alarms: i64,
    pub right: i64,
    pub quiet: i64,
    pub false_ticks: i64,
    pub incident_ticks: i64,
    pub abstained: i64,
    /// Tapes with an unconfirmed report, how many led to a question, and how many to a confirmation.
    pub unconfirmed: [i64; 3],
    /// Tapes with two independent reports, and how many were confirmed.
    pub confirmed: [i64; 2],
}
impl Score {
    pub fn add(&mut self, t: &Tape, h: &Heard) {
        let full = |s: &str| format!("net.synthetic|{s}|metric.level");
        let feeds: BTreeSet<(String, String)> = t.scenario.records.iter().filter_map(|r| r.reading()).map(|o| (o.subject_key(), o.provider.clone())).collect();
        for (subject, feed) in &feeds {
            let truth: Vec<_> = t.gone.iter().filter(|g| full(g.subject) == *subject && g.feed == feed).collect();
            let on = |i: i64| h.flags.contains(&(subject.clone(), feed.clone(), i));
            for g in &truth {
                self.incidents += 1;
                if let Some(i) = (g.from + 1..=g.to).find(|i| on(*i)) {
                    self.found += 1;
                    self.delays.push(i - g.from);
                }
            }
            let inside = |i: i64| truth.iter().any(|g| i > g.from && i <= g.to);
            let mut run: Option<bool> = None;
            for i in 1..=TICKS + 1 {
                let flagged = i <= TICKS && on(i);
                if flagged {
                    run = Some(run.unwrap_or(false) || inside(i));
                } else if let Some(right) = run.take() {
                    self.alarms += 1;
                    self.right += i64::from(right);
                }
                if i > TICKS {
                    continue;
                }
                if inside(i) {
                    self.incident_ticks += 1;
                    self.abstained += i64::from(h.not_judged.contains(&(subject.clone(), feed.clone(), i)));
                } else if !truth.iter().any(|g| i > g.to && i <= g.to + SETTLE) {
                    self.quiet += 1;
                    self.false_ticks += i64::from(flagged);
                }
            }
        }
        match t.fork {
            Reorg::Unconfirmed => {
                self.unconfirmed[0] += 1;
                self.unconfirmed[1] += i64::from(h.asked);
                self.unconfirmed[2] += i64::from(h.confirmed);
            }
            Reorg::Confirmed => {
                self.confirmed[0] += 1;
                self.confirmed[1] += i64::from(h.confirmed);
            }
            Reorg::None => {}
        }
    }
    pub fn median(&self) -> Option<i64> {
        let mut xs = self.delays.clone();
        xs.sort_unstable();
        xs.get(xs.len().checked_sub(1)? / 2).copied()
    }
    pub fn json(&self) -> Value {
        json!({
            "incidents": self.incidents, "found": self.found, "found_ci95": interval(self.found, self.incidents),
            "alarms": self.alarms, "right": self.right, "right_ci95": interval(self.right, self.alarms),
            "quiet_ticks": self.quiet, "false_ticks": self.false_ticks, "false_ci95": interval(self.false_ticks, self.quiet),
            "incident_ticks": self.incident_ticks, "abstained_ticks": self.abstained,
            "delay_median": self.median(), "delay_longest": self.delays.iter().max(),
            "unconfirmed_reports": { "tapes": self.unconfirmed[0], "asked": self.unconfirmed[1], "confirmed": self.unconfirmed[2] },
            "independent_reports": { "tapes": self.confirmed[0], "confirmed": self.confirmed[1] },
        })
    }
}
/// Scores by family, and the sum over all under `all`.
pub fn score(families: &[&'static str], seeds: &[u32], method: impl Fn(&Tape) -> Heard + Sync) -> BTreeMap<String, Score> {
    let one = |f: &'static str| {
        let mut mine = Score::default();
        let mut tapes = vec![];
        for seed in seeds {
            let t = tape(f, *seed);
            let h = method(&t);
            mine.add(&t, &h);
            tapes.push((t, h));
        }
        (f, mine, tapes)
    };
    let mut out = BTreeMap::new();
    let mut all = Score::default();
    std::thread::scope(|s| {
        let running: Vec<_> = families.iter().map(|f| s.spawn(move || one(f))).collect();
        for r in running {
            let (f, mine, tapes) = r.join().unwrap();
            tapes.iter().for_each(|(t, h)| all.add(t, h));
            out.insert(f.to_owned(), mine);
        }
    });
    out.insert("all".to_owned(), all);
    out
}

/// Digest of the records and the truth of every held-out tape. It can be frozen before anything is scored.
pub fn manifest(families: &[&'static str], seeds: &[u32]) -> String {
    let one = |f: &'static str, seed: u32| {
        let t = tape(f, seed);
        json!([f, seed, digest(&serde_json::to_value(&t.scenario.records).unwrap()).unwrap(), format!("{:?} {:?} {}", t.gone, t.fork, t.heard)])
    };
    digest(&families.iter().flat_map(|f| seeds.iter().map(move |s| one(f, *s))).collect()).unwrap()
}
