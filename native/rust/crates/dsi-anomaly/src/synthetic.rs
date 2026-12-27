//! Deterministic synthetic tapes with labels. Every name, price and hash is
//! invented. A draw depends only on the seed, its purpose and its position, so
//! injecting a fault into one provider leaves every other reading unchanged.
use crate::classify::Category;
use crate::observation::{Basis, Block, Chain, ChainEvent, Completeness, Draft, Finality, Observation, Record, Status, Time};
use crate::{Error, Result};
use dsi_replay::canonical::sha256;
use serde::{Deserialize, Serialize};
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::rc::Rc;

/// Length of a tick.
pub const TICK: i64 = 60_000;
/// Time between blocks.
pub const BLOCK: i64 = 12_000;
const E8: i128 = 100_000_000;
const MILLION: i128 = 1_000_000;

/// Joins the parts of a draw or an invented name.
#[macro_export]
macro_rules! parts {
    ($($x:expr),+ $(,)?) => { [$($x.to_string()),+].join("|") };
}

/// Whole number from `lo` to `hi`, both included, for one named draw.
#[must_use]
pub fn between(seed: &str, lo: i64, hi: i64, draw: &str) -> i64 {
    lo + draw_of(seed, draw) % (hi - lo + 1)
}
fn draw_of(seed: &str, draw: &str) -> i64 {
    i64::from_str_radix(&sha256(format!("{seed}|{draw}").as_bytes())[..12], 16).unwrap_or(0)
}
/// An invented hash.
#[must_use]
pub fn hash(of: &str) -> String {
    format!("0x{}", &sha256(of.as_bytes())[..40])
}
/// Decimal text of `n / 10^digits`.
#[must_use]
pub fn text(n: i128, digits: usize) -> String {
    let s = format!("{:0>width$}", n.unsigned_abs(), width = digits + 1);
    let (head, tail) = s.split_at(s.len() - digits);
    let sign = if n < 0 { "-" } else { "" };
    if digits == 0 { format!("{sign}{head}") } else { format!("{sign}{head}.{tail}") }
}
/// `n` and the given share more.
#[must_use]
pub const fn shifted(n: i128, ppm: i64) -> i128 {
    n * (MILLION + ppm as i128) / MILLION
}

/// The usual providers. The first and the last share an upstream.
pub const PROVIDERS: [(&str, &str); 4] = [("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.d", "up.one")];
/// The node sources with their upstreams.
pub const HEADS: [(&str, &str); 2] = [("node.x", "up.nodes-x"), ("node.y", "up.nodes-y")];

/// Times and blocks of one tape.
#[derive(Clone, Debug)]
pub struct Clock {
    seed: String,
    network: String,
    /// First tick of the calibration window.
    pub from: i64,
    /// First tick that is decided.
    pub start: i64,
    base: i64,
}
impl Clock {
    /// Time of a tick. Ticks of the calibration window are negative.
    #[must_use]
    pub const fn tick(&self, i: i64) -> i64 {
        self.start + i * TICK
    }
    /// The newest block at a time.
    #[must_use]
    pub fn block(&self, t: i64) -> Block {
        self.fork(t, "main")
    }
    /// The same on a named fork.
    #[must_use]
    pub fn fork(&self, t: i64, fork: &str) -> Block {
        let number = self.base + (t - self.from).div_euclid(BLOCK);
        Block { number, hash: hash(&parts![self.seed, self.network, number, fork]), time: Time::at(self.from + (number - self.base) * BLOCK) }
    }
}
/// Where a reading stands on the tape.
#[derive(Clone, Copy, Debug)]
pub struct Spot<'a> {
    /// Tick. The first decided one is 0.
    pub i: i64,
    /// Index of the subject.
    pub si: usize,
    /// Its name.
    pub subject: &'a str,
    /// Name of the provider.
    pub provider: &'a str,
    /// Its upstream.
    pub upstream: &'a str,
    /// Time of the tick.
    pub t: i64,
    /// The level in units of 10^-8.
    pub n: i128,
    /// The level at the start of the tape.
    pub level: i128,
    /// Times and blocks.
    pub clock: &'a Clock,
}
impl Spot<'_> {
    /// Whether this is the first subject and a tick from `a` to before `b`.
    #[must_use]
    pub fn one(&self, a: i64, b: i64) -> bool {
        self.si == 0 && self.during(a, b)
    }
    /// Whether this is a tick from `a` to before `b`.
    #[must_use]
    pub const fn during(&self, a: i64, b: i64) -> bool {
        self.i >= a && self.i < b
    }
}
/// Where a chain report stands on the tape.
#[derive(Clone, Copy, Debug)]
pub struct Node<'a> {
    /// Tick.
    pub i: i64,
    /// Name of the source.
    pub source: &'a str,
    /// Time of the tick.
    pub t: i64,
    /// Times and blocks.
    pub clock: &'a Clock,
}

/// Changes a reading: none, one or several records come out.
pub type OnReading<'a> = Box<dyn FnMut(Observation, &Spot<'_>) -> Vec<Observation> + 'a>;
/// Changes a chain report.
pub type OnChain<'a> = Box<dyn FnMut(Chain, &Node<'_>) -> Vec<Chain> + 'a>;
/// Moves the level at a tick of a subject, in parts per million.
pub type OnLevel<'a> = Box<dyn Fn(i64, usize) -> i64 + 'a>;
/// Adds records.
pub type Extra<'a> = Box<dyn FnOnce(&Clock) -> Vec<Draft> + 'a>;

/// What a careful reader could conclude from a tape, in ticks.
#[derive(Clone, Debug)]
pub struct Truth {
    /// Name of the subject.
    pub subject: &'static str,
    /// The incident begins at this tick.
    pub from: i64,
    /// It ends at this one.
    pub to: i64,
    /// What it is. A cause that cannot be told apart is labelled as an abstention.
    pub category: Category,
    /// Causes that name it exactly.
    pub causes: Option<Vec<&'static str>>,
    /// Other categories that are right too.
    pub accept: Option<Vec<Category>>,
    /// The tick at which a correction became known.
    pub corrected_at: Option<i64>,
    /// What the corrected contents show.
    pub corrected: Option<Category>,
}
impl Truth {
    /// An incident on one subject.
    #[must_use]
    pub fn on(subject: &'static str, from: i64, to: i64, category: Category, causes: &[&'static str]) -> Self {
        Self { subject, from, to, category, causes: Some(causes.to_vec()), accept: None, corrected_at: None, corrected: None }
    }
}
/// A label of a tape.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Label {
    /// `network|subject|metric`.
    pub subject: String,
    /// The incident begins.
    pub from: Time,
    /// It ends.
    pub to: Time,
    /// What it is.
    pub category: Category,
    /// Causes that name it exactly.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub causes: Option<Vec<String>>,
    /// Other categories that are right too.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accept: Option<Vec<Category>>,
    /// The tick at which a correction became known.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub corrected_at: Option<i64>,
    /// What the corrected contents show.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub corrected: Option<Category>,
}

/// How a tape differs from an ordinary one.
#[allow(missing_docs)] // the types say it
pub struct Plan<'a> {
    /// Names with their upstreams. An empty upstream is an unknown one.
    pub providers: Vec<(&'a str, &'a str)>,
    pub sources: Vec<(&'a str, &'a str)>,
    /// Whether levels move at all in the usual way.
    pub noise: bool,
    /// Range of the level at the start.
    pub levels: (i64, i64),
    /// Ticks of the calibration window.
    pub calibration: i64,
    pub level: Option<OnLevel<'a>>,
    pub reading: Option<OnReading<'a>>,
    pub heads: Option<OnChain<'a>>,
    pub finals: Option<OnChain<'a>>,
    pub extra: Option<Extra<'a>>,
    pub labels: Vec<Truth>,
}
impl Default for Plan<'_> {
    fn default() -> Self {
        Self {
            providers: PROVIDERS.to_vec(),
            sources: HEADS.to_vec(),
            noise: true,
            levels: (900, 4_000),
            calibration: 90,
            level: None,
            reading: None,
            heads: None,
            finals: None,
            extra: None,
            labels: vec![],
        }
    }
}
/// The frame of a tape.
#[derive(Clone, Debug)]
pub struct Frame<'a> {
    /// Seed of every draw.
    pub seed: &'a str,
    /// First tick that is decided.
    pub start: Time,
    /// Decided ticks.
    pub ticks: i64,
    /// Names of the subjects.
    pub subjects: &'a [&'a str],
    /// Name of the network.
    pub network: &'a str,
}
impl<'a> Frame<'a> {
    /// 80 ticks of two subjects.
    #[must_use]
    pub const fn new(seed: &'a str, start: Time) -> Self {
        Self { seed, start, ticks: 80, subjects: &["market.one", "market.two"], network: "net.synthetic" }
    }
}
/// A tape with its labels.
#[derive(Clone, Debug)]
#[allow(missing_docs)] // the types say it
pub struct Scenario {
    pub family: String,
    pub seed: String,
    pub start: Time,
    pub end: Time,
    pub from: Time,
    /// In the order in which they became known.
    pub records: Vec<Draft>,
    pub labels: Vec<Label>,
}
impl Scenario {
    /// The checked records.
    ///
    /// # Errors
    /// When one is malformed.
    pub fn read(&self) -> Result<Vec<Record>> {
        self.records.iter().map(|r| r.read().map_err(|field| Error::usage("bad_anomaly_record").with(field))).collect()
    }
}

/// Builds one tape.
#[must_use]
pub fn world(f: &Frame<'_>, mut plan: Plan<'_>) -> Scenario {
    let Frame { seed, start, ticks, network, .. } = *f;
    let clock = Clock {
        seed: seed.to_owned(),
        network: network.to_owned(),
        from: start.ms - plan.calibration * TICK,
        start: start.ms,
        base: 18_000_000 + between(seed, 0, 100_000, "height"),
    };
    let mut records: Vec<Draft> = vec![];
    for (si, &subject) in f.subjects.iter().enumerate() {
        let mut drift = 0;
        let level = i128::from(between(seed, plan.levels.0, plan.levels.1, &parts!["level", subject])) * E8;
        for i in -plan.calibration..ticks {
            let (t, at) = (clock.tick(i), i + plan.calibration);
            drift = if plan.noise { drift * 9 / 10 + between(seed, -150, 150, &parts!["path", subject, at]) } else { 0 };
            let shift = plan.level.as_ref().map_or(0, |level| level(i, si));
            for &(provider, upstream) in &plan.providers {
                // Mirrors repeat their upstream exactly.
                let noise = if plan.noise { between(seed, -60, 60, &parts!["noise", subject, upstream, at]) } else { 0 };
                let n = shifted(level, drift + noise + shift);
                let collected = t + between(seed, 2_000, 6_000, &parts!["collect", subject, provider, at]);
                let known = collected + between(seed, 500, 2_000, &parts!["index", subject, provider, at]);
                let short = |s: &str| s.split('.').nth(1).unwrap_or("").to_owned();
                let o = Observation {
                    id: format!("obs.{}.{}.{at}", short(subject), short(provider)),
                    network: network.to_owned(),
                    protocol: Some("protocol.synthetic".into()),
                    subject: subject.to_owned(),
                    metric: "metric.level".into(),
                    provider: provider.to_owned(),
                    upstream: Some(upstream.to_owned()).filter(|u| !u.is_empty()),
                    block: Some(clock.block(t)),
                    effective_at: Time::at(t),
                    collected_at: Time::at(collected),
                    first_known_at: Time::at(known),
                    revision: 0,
                    correction_of: None,
                    correction_reason: None,
                    status: Status::Observed,
                    value: Some(text(n, 8)),
                    unit: "unit.synthetic".into(),
                    decimals: 8,
                    missing_reason: None,
                    completeness: Some(Completeness { received: 100, expected: 100 }),
                    schema_revision: "schema.v1".into(),
                    model_revision: None,
                    finality: Finality::Observed,
                };
                let out = match &mut plan.reading {
                    Some(change) => change(o, &Spot { i, si, subject, provider, upstream, t, n, level, clock: &clock }),
                    None => vec![o],
                };
                records.extend(out.into_iter().map(Draft::Observation));
            }
        }
    }
    for &(source, upstream) in &plan.sources {
        for i in -plan.calibration..ticks {
            let (t, at) = (clock.tick(i), i + plan.calibration);
            let node = Node { i, source, t, clock: &clock };
            let collected = t + between(seed, 1_000, 4_000, &parts!["head", source, at]);
            let mark = |event: ChainEvent, block: Block| Chain {
                id: format!("chain.{}.{event}.{at}", source.split('.').nth(1).unwrap_or("")),
                network: network.to_owned(),
                event,
                source: source.to_owned(),
                upstream: Some(upstream.to_owned()),
                basis: Basis::Reported,
                effective_at: block.time,
                block,
                ancestor: None,
                orphaned: vec![],
                collected_at: Time::at(collected),
                first_known_at: Time::at(collected + 500),
            };
            let mut add = |c: Chain, change: &mut Option<OnChain<'_>>| {
                let out = match change {
                    Some(change) => change(c, &node),
                    None => vec![c],
                };
                records.extend(out.into_iter().map(Draft::Chain));
            };
            add(mark(ChainEvent::Head, clock.block(t)), &mut plan.heads);
            let age = t - clock.from;
            if age >= 80 * BLOCK {
                let epoch = (age - 64 * BLOCK).div_euclid(32 * BLOCK) * 32 * BLOCK;
                add(mark(ChainEvent::Finalized, clock.block(clock.from + epoch)), &mut plan.finals);
            }
        }
    }
    records.extend(plan.extra.take().map(|extra| extra(&clock)).unwrap_or_default());
    records.sort_by(|a, b| a.known().cmp(&b.known()).then_with(|| a.id().cmp(b.id())));
    let label = |l: Truth| Label {
        subject: format!("{network}|{}|metric.level", l.subject),
        from: Time::at(clock.tick(l.from)),
        to: Time::at(clock.tick(l.to)),
        category: l.category,
        causes: l.causes.map(|c| c.into_iter().map(str::to_owned).collect()),
        accept: l.accept,
        corrected_at: l.corrected_at,
        corrected: l.corrected,
    };
    let labels = plan.labels.into_iter().map(label).collect();
    Scenario { family: String::new(), seed: seed.to_owned(), start, end: Time::at(clock.tick(ticks)), from: Time::at(clock.from), records, labels }
}

/// A later revision of a reading with another level.
#[must_use]
pub fn revised(o: &Observation, n: i128, later_ms: i64) -> Observation {
    Observation {
        id: format!("{}.r{}", o.id, o.revision + 1),
        revision: o.revision + 1,
        correction_of: Some(o.id.clone()),
        correction_reason: Some("reason.restated".into()),
        value: Some(text(n, 8)),
        collected_at: o.collected_at.plus(later_ms),
        first_known_at: o.first_known_at.plus(later_ms),
        ..o.clone()
    }
}
fn valued(o: Observation, n: i128) -> Observation {
    Observation { value: Some(text(n, 8)), ..o }
}
/// A level that can be zero.
#[must_use]
pub fn signed(o: Observation, n: i128) -> Observation {
    Observation { status: if n == 0 { Status::ObservedZero } else { Status::Observed }, ..valued(o, n) }
}
/// A reading without a value.
#[must_use]
pub fn blank(o: Observation, status: Status, reason: &str) -> Observation {
    Observation { status, value: None, missing_reason: Some(reason.to_owned()), ..o }
}
/// The answer `old`, given again as the reading `o`.
#[must_use]
pub fn repeated(old: &Observation, o: &Observation) -> Observation {
    Observation { id: o.id.clone(), collected_at: o.collected_at, first_known_at: o.first_known_at, ..old.clone() }
}
/// The report `c` with another block.
#[must_use]
pub fn marked(c: Chain, block: Block) -> Chain {
    Chain { effective_at: block.time, block, ..c }
}

/// One incident on the first subject.
fn one(from: i64, to: i64, category: Category, causes: &[&'static str]) -> Vec<Truth> {
    vec![Truth::on("market.one", from, to, category, causes)]
}
/// The same incident on both.
fn both(from: i64, to: i64, category: Category, causes: &[&'static str]) -> Vec<Truth> {
    ["market.one", "market.two"].map(|subject| Truth::on(subject, from, to, category, causes)).into()
}
fn pick(names: &[&str]) -> Vec<(&'static str, &'static str)> {
    PROVIDERS.into_iter().filter(|p| names.contains(&p.0)).collect()
}
fn on_reading<'a>(f: impl FnMut(Observation, &Spot<'_>) -> Vec<Observation> + 'a) -> Option<OnReading<'a>> {
    Some(Box::new(f))
}
/// Changes the readings for which `when` holds. None drops them.
fn change<'a>(when: impl Fn(&Spot<'_>) -> bool + 'a, f: impl Fn(Observation, &Spot<'_>) -> Option<Observation> + 'a) -> Option<OnReading<'a>> {
    on_reading(move |o, x| if when(x) { f(o, x).into_iter().collect() } else { vec![o] })
}
fn drop_when<'a>(when: impl Fn(&Spot<'_>) -> bool + 'a) -> Option<OnReading<'a>> {
    change(when, |_, _| None)
}
fn on_chain<'a>(f: impl FnMut(Chain, &Node<'_>) -> Vec<Chain> + 'a) -> Option<OnChain<'a>> {
    Some(Box::new(f))
}

/// Development families, in the order in which they were written. Those after
/// `zero_dispersion` were added after the fourth set was scored, for conditions
/// that it had shown to be weak.
pub const FAMILIES: [&str; 48] = [
    "quiet",
    "provider_outage",
    "partial_outage",
    "incomplete_reading",
    "rpc_lag",
    "delayed_indexing",
    "stale_feed",
    "missing_observations",
    "duplicate_records",
    "shared_upstream_outage",
    "shared_upstream_error",
    "conflicting_sources",
    "outlier_feed",
    "market_jump",
    "low_activity",
    "reorganization",
    "unconfirmed_reorganization",
    "finality_stall",
    "chain_halt",
    "halt_with_repeats",
    "new_model_beside_outlier",
    "slow_blocks",
    "outlier_near_zero",
    "two_wrong_come_back",
    "near_zero",
    "schema_migration",
    "late_correction",
    "corrected_jump",
    "model_revision",
    "timestamp_error",
    "precision_change",
    "harmless_format_change",
    "unit_change",
    "missing_metadata",
    "recovery",
    "mirrored_jump",
    "zero_dispersion",
    "irregular_source",
    "irregular_source_stops",
    "known_outage_then_outage",
    "irregular_blocks",
    "slow_blocks_old_answer",
    "sparse_source_wrong",
    "late_batch_correction",
    "spread_grows",
    "sparse_history",
    "all_sources_failed",
    "dark",
];

/// Four providers with four upstreams.
const FOUR: [(&str, &str); 4] = [("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.e", "up.four")];

/// The plan of one family for an incident on the ticks from `s` to before `e`.
fn plan(family: &str, seed: &str, s: i64, e: i64) -> Option<Plan<'static>> {
    use Category::{ChainIncident, InsufficientEvidence, LegitimateChange, ModelRevision, ProviderIncident, SharedUpstreamFailure, Unknown};
    let seed = seed.to_owned();
    let usual = Plan::default;
    let long = || Plan { calibration: 240, ..Plan::default() };
    let fault = |reading, labels| Plan { reading, labels, ..Plan::default() };
    let b = |x: &Spot<'_>| x.provider == "feed.b";
    let c = |x: &Spot<'_>| x.provider == "feed.c";
    let after_jump = e.min(s + 6);
    Some(match family {
        "quiet" => usual(),
        "provider_outage" => fault(drop_when(move |x| b(x) && x.during(s, e)), both(s, e, ProviderIncident, &["outage"])),
        "partial_outage" => fault(drop_when(move |x| b(x) && x.one(s, e)), one(s, e, ProviderIncident, &["outage_partial"])),
        "incomplete_reading" => {
            let part = Some(Completeness { received: 61, expected: 100 });
            fault(change(move |x| c(x) && x.one(s, e), move |o, _| Some(Observation { completeness: part, ..o })), one(s, e, ProviderIncident, &["incomplete"]))
        }
        "rpc_lag" => {
            // A stuck node keeps giving the answer of the block it stopped at.
            let mut held = BTreeMap::new();
            let reading = on_reading(move |o, x| {
                if b(x) && x.i == s - 1 {
                    held.insert(x.si, o.clone());
                }
                if b(x) && x.during(s, e) { held.get(&x.si).map(|old| repeated(old, &o)).into_iter().collect() } else { vec![o] }
            });
            fault(reading, both(s, e, ProviderIncident, &["block_lag"]))
        }
        "delayed_indexing" => fault(
            change(move |x| b(x) && x.during(s, e), |o, _| Some(Observation { first_known_at: o.first_known_at.plus(9 * TICK), ..o })),
            both(s, e + 9, ProviderIncident, &["delayed_indexing", "outage"]),
        ),
        "stale_feed" => {
            let slope = between(&seed, 700, 1_200, "slope");
            let mut held = None;
            let reading = on_reading(move |o, x| {
                if b(x) && x.si == 0 && x.i == s - 1 {
                    held.clone_from(&o.value);
                }
                if b(x) && x.one(s, e) { vec![Observation { value: held.clone(), ..o }] } else { vec![o] }
            });
            let level = move |i: i64, si| if si == 0 && i >= s { (i - s + 1).min(e - s) * slope } else { 0 };
            Plan { level: Some(Box::new(level)), ..fault(reading, one(s, e, ProviderIncident, &["stale_feed", "diverging"])) }
        }
        "missing_observations" => fault(
            change(move |x| c(x) && x.one(s, e), |o, _| Some(blank(o, Status::Missing, "reason.empty-answer"))),
            one(s, e, ProviderIncident, &["missing_data"]),
        ),
        "duplicate_records" => {
            let again = |o: &Observation, k: i64, ms| Observation {
                id: format!("{}.again{k}", o.id),
                collected_at: o.collected_at.plus(ms),
                first_known_at: o.first_known_at.plus(ms),
                ..o.clone()
            };
            let reading = on_reading(move |o, x| if b(x) && x.one(s, e) { vec![again(&o, 1, 5_000), again(&o, 2, 9_000), o] } else { vec![o] });
            fault(reading, one(s, e, ProviderIncident, &["duplicate_delivery"]))
        }
        "shared_upstream_outage" => fault(drop_when(move |x| x.upstream == "up.one" && x.during(s, e)), both(s, e, SharedUpstreamFailure, &["outage"])),
        "shared_upstream_error" => {
            let reading = change(move |x| x.upstream == "up.one" && x.one(s, e), |o, x| Some(valued(o, shifted(x.n, 25_000))));
            fault(reading, one(s, e, SharedUpstreamFailure, &["diverging"]))
        }
        "conflicting_sources" => {
            let reading = change(move |x| b(x) && x.one(s, e), |o, x| Some(valued(o, shifted(x.n, -30_000))));
            Plan { providers: pick(&["feed.b", "feed.c"]), ..fault(reading, one(s, e, Unknown, &["conflicting_sources"])) }
        }
        "outlier_feed" => {
            fault(change(move |x| c(x) && x.one(s, e), |o, x| Some(valued(o, shifted(x.n, 18_000)))), one(s, e, ProviderIncident, &["diverging"]))
        }
        "market_jump" => {
            let size = between(&seed, 6_000, 60_000, "jump") * if draw_of(&seed, "sign") % 2 == 1 { 1 } else { -1 };
            Plan { labels: one(s, after_jump, LegitimateChange, &["independent_agreement"]), ..step_at(s, size) }
        }
        "low_activity" => fault(change(move |x| x.one(s, e), |o, _| Some(blank(o, Status::NoActivity, "reason.no-events"))), vec![]),
        "reorganization" => forked(s, Basis::Linked, ChainIncident, "reorganization"),
        "unconfirmed_reorganization" => forked(s, Basis::Reported, InsufficientEvidence, "unconfirmed_reorganization"),
        "finality_stall" => {
            let finals = move |f, x: &Node<'_>| vec![if x.i >= s && x.i < e + 12 { marked(f, x.clock.block(x.clock.tick(s) - 80 * BLOCK)) } else { f }];
            Plan { finals: on_chain(finals), labels: both(s, e + 12, ChainIncident, &["finality_stall"]), ..usual() }
        }
        "chain_halt" => {
            let halted = move |x: &Node<'_>| x.i >= s && x.i < e;
            Plan {
                heads: on_chain(move |h, x| vec![if halted(x) { marked(h, x.clock.block(x.clock.tick(s))) } else { h }]),
                finals: on_chain(move |f, x| if halted(x) { vec![] } else { vec![f] }),
                ..fault(drop_when(move |x| x.during(s + 1, e)), both(s, e, ChainIncident, &["chain_halt"]))
            }
        }
        "halt_with_repeats" => {
            // Feeds keep giving the last block's answer while the chain stands still.
            let halted = move |x: &Node<'_>| x.i > s && x.i < e;
            let mut last = BTreeMap::new();
            let reading = on_reading(move |o, x| {
                let key = (x.si, x.provider.to_owned());
                if x.during(s + 1, e) {
                    return last.get(&key).map(|old| repeated(old, &o)).into_iter().collect();
                }
                if x.i == s {
                    last.insert(key, o.clone());
                }
                vec![o]
            });
            Plan {
                heads: on_chain(move |h, x| vec![if halted(x) { marked(h, x.clock.block(x.clock.tick(s))) } else { h }]),
                finals: on_chain(move |f, x| if halted(x) { vec![] } else { vec![f] }),
                ..fault(reading, both(s, e, ChainIncident, &["chain_halt"]))
            }
        }
        "new_model_beside_outlier" => {
            // A provider with a new model has no vote on who else is wrong.
            let model = |o, name: &str| Observation { model_revision: Some(name.to_owned()), ..o };
            let reading = on_reading(move |o, x| {
                let m = model(o, if c(x) && x.i >= -20 { "model.v2" } else { "model.v1" });
                vec![if x.si == 0 && x.i >= 0 && c(x) {
                    model(valued(m, shifted(x.n, 21_000)), "model.v3")
                } else if b(x) && x.one(s, e) {
                    valued(m, shifted(x.n, -40_000))
                } else {
                    m
                }]
            });
            let labels =
                [one(0, s, ModelRevision, &["model_revision"]), one(s, e, ProviderIncident, &["diverging"]), one(e, 80, ModelRevision, &["model_revision"])];
            Plan { providers: FOUR.to_vec(), ..fault(reading, labels.concat()) }
        }
        "slow_blocks" => paced(|i| i.rem_euclid(4) == 0, |_| 0, Numbering::Clock),
        "outlier_near_zero" => {
            let wrong = move |x: &Spot<'_>| if c(x) && x.during(s, e) { x.level / 250 } else { 0 };
            fault(change(|x| x.si == 0, move |o, x| Some(signed(o, x.n - x.level + wrong(x)))), one(s, e, ProviderIncident, &["diverging"]))
        }
        "two_wrong_come_back" => {
            // Both sides count two sources, and only the wrong ones moved.
            let wrong = move |x: &Spot<'_>| ["feed.c", "feed.e"].contains(&x.provider) && x.one(s, e);
            let reading = change(wrong, |o, x| Some(valued(o, shifted(x.n, 30_000))));
            Plan { providers: FOUR.to_vec(), ..fault(reading, one(s, e, Unknown, &["conflicting_sources"])) }
        }
        "near_zero" => fault(change(|x| x.si == 0, |o, x| Some(signed(o, x.n - x.level))), vec![]),
        "schema_migration" => {
            let reading = change(move |x| b(x) && x.during(s, e), |o, x| Some(Observation { schema_revision: "schema.v2".into(), ..valued(o, x.n * 1_000) }));
            fault(reading, both(s, e, ProviderIncident, &["schema_change"]))
        }
        "late_correction" => {
            let reading =
                on_reading(move |o, x| if c(x) && x.one(s - 5, s - 2) { vec![revised(&o, shifted(x.n, 12_000), (s - x.i) * TICK), o] } else { vec![o] });
            fault(reading, one(s, s + 9, ProviderIncident, &["historical_correction"]))
        }
        "corrected_jump" => {
            // Every source reports a jump and later restates it away.
            let reading =
                on_reading(move |o, x| if x.one(s, s + 4) { vec![revised(&o, x.n, (s + 7 - x.i) * TICK), valued(o, shifted(x.n, 30_000))] } else { vec![o] });
            fault(reading, corrected(one(s, s + 4, LegitimateChange, &["independent_agreement"]), s + 7))
        }
        "model_revision" => {
            let reading = on_reading(move |o, x| {
                let m = Observation { model_revision: Some("model.v1".into()), ..o };
                if x.si != 0 || !b(x) || x.i < s - 1 {
                    return vec![m];
                }
                let new = |o| Observation { model_revision: Some("model.v2".into()), ..o };
                if x.i >= s { vec![new(valued(m, shifted(x.n, 9_000)))] } else { vec![new(revised(&m, shifted(x.n, 9_000), TICK)), m] }
            });
            fault(reading, one(s, 80, ModelRevision, &["model_revision"]))
        }
        "timestamp_error" => fault(
            change(move |x| b(x) && x.one(s, e), |o, _| Some(Observation { effective_at: o.effective_at.plus(3_600_000), ..o })),
            one(s, e, ProviderIncident, &["timestamp_error"]),
        ),
        "precision_change" => {
            let reading = change(move |x| c(x) && x.one(s, e), |o, x| Some(Observation { decimals: 0, value: Some(text(x.n / E8, 0)), ..o }));
            Plan { levels: (20, 90), ..fault(reading, one(s, e, ProviderIncident, &["precision_change"])) }
        }
        "harmless_format_change" => {
            let reading = on_reading(move |o, x| {
                vec![if b(x) && x.i >= s {
                    Observation { schema_revision: "schema.v2".into(), ..o }
                } else if c(x) && x.i >= s + 5 {
                    Observation { decimals: 4, value: Some(text(x.n / 10_000, 4)), ..o }
                } else {
                    o
                }]
            });
            fault(reading, vec![])
        }
        "unit_change" => fault(
            change(move |x| c(x) && x.one(s, e), |o, _| Some(Observation { unit: "unit.other".into(), ..o })),
            one(s, e, ProviderIncident, &["unit_change"]),
        ),
        "missing_metadata" => {
            fault(change(move |x| x.one(s, e), |o, _| Some(Observation { protocol: None, ..o })), one(s, e, InsufficientEvidence, &["missing_metadata"]))
        }
        "recovery" => {
            let late = move |o, x: &Spot<'_>| {
                let end = x.clock.tick(e);
                Some(Observation { collected_at: Time::at(end + 2_000), first_known_at: Time::at(end + 3_000), ..o })
            };
            fault(change(move |x| b(x) && x.during(s, e), late), both(s, e, ProviderIncident, &["outage", "source_delay"]))
        }
        "mirrored_jump" => {
            let labels = one(s, after_jump, InsufficientEvidence, &["dependent_observations"]);
            Plan { providers: pick(&["feed.a", "feed.d"]), labels, ..step_at(s, 30_000) }
        }
        "zero_dispersion" => Plan { noise: false, labels: one(s, after_jump, LegitimateChange, &["independent_agreement"]), ..step_at(s, 10_000) },
        "irregular_source" => Plan { reading: drop_when(move |x| b(x) && waits(&seed, x.i)), ..long() },
        "irregular_source_stops" => {
            let labels = both(s + 12, 80, ProviderIncident, &["outage", "outage_partial"]);
            Plan { reading: drop_when(move |x| b(x) && (x.i >= s || waits(&seed, x.i))), labels, ..long() }
        }
        "known_outage_then_outage" => {
            let reading = drop_when(move |x| b(x) && (x.during(-120, -95) || x.during(s, e)));
            Plan { reading, labels: both(s, e, ProviderIncident, &["outage"]), ..long() }
        }
        // Blocks come at random, six ticks apart on average.
        "irregular_blocks" => paced(move |i| between(&seed, 0, 5, &parts!["block", i]) == 0, |_| 0, Numbering::Count),
        "slow_blocks_old_answer" => {
            // A node that stays two and more blocks behind on a chain with one block every four ticks.
            let behind = move |x: &Spot<'_>| if b(x) && x.during(s, e) { (x.i - s) / 4 + 1 } else { 0 };
            let from = (s + 4).div_euclid(4) * 4;
            Plan { labels: both(from, e, ProviderIncident, &["block_lag"]), ..paced(|i| i.rem_euclid(4) == 0, behind, Numbering::Count) }
        }
        "sparse_source_wrong" => {
            let reading = change(c, move |o, x| {
                if x.i.rem_euclid(5) != 0 {
                    return None;
                }
                Some(if x.si == 0 && x.i >= s { valued(o, shifted(x.n, 25_000)) } else { o })
            });
            Plan { calibration: 300, ..fault(reading, one((s + 4).div_euclid(5) * 5, 80, ProviderIncident, &["diverging"])) }
        }
        "late_batch_correction" => {
            // One source is wrong for a while and restates all of it at once, much later.
            let reading =
                on_reading(
                    move |o, x| {
                        if c(x) && x.one(s, s + 12) { vec![revised(&o, x.n, (s + 36 - x.i) * TICK), valued(o, shifted(x.n, 14_000))] } else { vec![o] }
                    },
                );
            fault(reading, corrected(one(s, s + 12, ProviderIncident, &["diverging"]), s + 36))
        }
        "spread_grows" => {
            // Calmer in calibration than after it, and all sources agree.
            let level = move |i: i64, si| if si == 0 && i >= s { between(&seed, -2_500, 2_500, &parts!["wide", i]) } else { 0 };
            Plan { level: Some(Box::new(level)), labels: one(s, 80, LegitimateChange, &["independent_agreement"]), ..usual() }
        }
        "sparse_history" => Plan { calibration: 20, labels: both(1, 80, InsufficientEvidence, &["insufficient_history"]), ..usual() },
        "all_sources_failed" => fault(drop_when(move |x| x.during(s, e)), both(s, e, Unknown, &["all_sources_failed"])),
        "dark" => {
            let silent = move || on_chain(move |h, x| if x.i >= s && x.i < e { vec![] } else { vec![h] });
            Plan {
                heads: silent(),
                finals: silent(),
                ..fault(drop_when(move |x| x.during(s, e)), both(s, e, InsufficientEvidence, &["no_independent_contrast"]))
            }
        }
        _ => return None,
    })
}
/// The first subject stands `size` parts per million higher from tick `s` on.
fn step_at(s: i64, size: i64) -> Plan<'static> {
    Plan { level: Some(Box::new(move |i, si| if si == 0 && i >= s { size } else { 0 })), ..Plan::default() }
}
fn corrected(mut labels: Vec<Truth>, at: i64) -> Vec<Truth> {
    for l in &mut labels {
        l.corrected_at = Some(at);
        l.corrected = Some(Category::Quiet);
    }
    labels
}
/// Whether a feed with random waits skips this tick: mostly short, now and then long.
fn waits(seed: &str, i: i64) -> bool {
    let slot = (i + 1_000).div_euclid(12);
    let short = between(seed, 0, 5, &parts!["wait", slot]) != 0;
    let wait = if short { between(seed, 0, 3, &parts!["short", slot]) } else { between(seed, 8, 11, &parts!["long", slot]) };
    (i + 1_000).rem_euclid(12) < wait
}

/// How blocks of a slow chain are numbered.
#[derive(Clone, Copy, PartialEq)]
enum Numbering {
    /// As if one came every twelve seconds.
    Clock,
    /// One by one.
    Count,
}
/// Blocks only at the ticks where `fresh(i)`. Every feed repeats the newest block's answer, and `behind(x)` holds one back by whole blocks.
fn paced(fresh: impl Fn(i64) -> bool + 'static, behind: impl Fn(&Spot<'_>) -> i64 + 'static, numbering: Numbering) -> Plan<'static> {
    let fresh = Rc::new(fresh);
    let back = {
        let fresh = Rc::clone(&fresh);
        move |mut i: i64| {
            while !fresh(i) && i > -10_000 {
                i -= 1;
            }
            i
        }
    };
    let numbers: RefCell<BTreeMap<i64, i64>> = RefCell::default();
    let block = Rc::new(move |clock: &Clock, i: i64| {
        let b = clock.block(clock.tick(i));
        if numbering == Numbering::Clock {
            return b;
        }
        let number = *numbers.borrow_mut().entry(i).or_insert_with(|| 1_000_000 + (-300..=i).map(|j| i64::from(fresh(j))).sum::<i64>());
        Block { number, time: Time::at(clock.tick(i)), ..b }
    });
    let mut kept: BTreeMap<(usize, String, i64), Observation> = BTreeMap::new();
    let (head_block, head_back) = (Rc::clone(&block), back.clone());
    let reading = on_reading(move |o, x| {
        let mut i = back(x.i);
        for _ in 0..behind(x) {
            i = back(i - 1);
        }
        kept.insert((x.si, x.provider.to_owned(), x.i), o.clone());
        let old = repeated(kept.get(&(x.si, x.provider.to_owned(), i)).unwrap_or(&o), &o);
        vec![if numbering == Numbering::Clock { old } else { Observation { block: Some(block(x.clock, i)), ..old } }]
    });
    Plan {
        calibration: 240,
        heads: on_chain(move |h, x| vec![marked(h, head_block(x.clock, head_back(x.i)))]),
        finals: on_chain(|_, _| vec![]),
        reading,
        ..Plan::default()
    }
}
/// The blocks of the two ticks before `s` are replaced.
fn forked(s: i64, basis: Basis, category: Category, cause: &'static str) -> Plan<'static> {
    let reading = on_reading(move |o, x| {
        if !x.during(s - 2, s) {
            return vec![o];
        }
        let fix = revised(&o, x.n, (s - x.i) * TICK + 10_000);
        vec![Observation { block: Some(x.clock.fork(x.t, "fork")), correction_reason: Some("reason.reorganization".into()), ..fix }, o]
    });
    let extra = move |clock: &Clock| {
        let (from, to) = (clock.tick(s - 2), clock.tick(s));
        let at = to + 1_000;
        let orphaned = (0..(to - from) / BLOCK).map(|k| clock.block(from + k * BLOCK).hash).collect();
        let block = Block { hash: clock.fork(to - BLOCK, "fork").hash, ..clock.block(to - BLOCK) };
        vec![Draft::Chain(Chain {
            id: "chain.x.reorg.1".into(),
            network: clock.network.clone(),
            event: ChainEvent::Reorg,
            source: "node.x".into(),
            upstream: Some("up.nodes-x".into()),
            basis,
            block,
            ancestor: Some(clock.block(from).number - 1),
            orphaned,
            effective_at: Time::at(at),
            collected_at: Time::at(at + 500),
            first_known_at: Time::at(at + 1_000),
        })]
    };
    Plan { reading, extra: Some(Box::new(extra)), labels: both(s, s + 9, category, &[cause]), ..Plan::default() }
}

/// One tape of a development family.
///
/// # Errors
/// When nobody knows the family.
pub fn scenario(family: &str, seed: &str, start: Time) -> Result<Scenario> {
    let s = between(seed, 20, 34, "from");
    let e = s + between(seed, 14, 26, "length");
    let plan = plan(family, seed, s, e).ok_or(Error::usage("unknown_family"))?;
    Ok(Scenario { family: family.to_owned(), ..world(&Frame::new(seed, start), plan) })
}
