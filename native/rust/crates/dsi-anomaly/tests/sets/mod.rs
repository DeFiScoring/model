//! The four frozen evaluation sets, translated from the reference generators.
//! `tests/evaluation.rs` compares every record and label with the frozen manifests,
//! so a slip in the translation cannot pass. Every name, price and hash is invented.
#![allow(dead_code)] // each test file uses some of it
use dsi_anomaly::classify::Category;
use dsi_anomaly::observation::{Block, Chain, ChainEvent, Draft, Observation, Status, Time};
use dsi_anomaly::synthetic::{BLOCK, Clock, Frame, Node, OnChain, OnReading, Plan, Scenario, Spot, Truth, between, text, world};
use std::collections::BTreeMap;

pub mod first;
pub mod fourth;
pub mod report;
pub mod second;
pub mod third;

pub const ONE: &str = "market.one";
pub const TWO: &str = "market.two";
pub const FAR: &str = "market.far";
pub type Names = &'static [(&'static str, &'static str)];
pub const DUO: Names = &[("feed.a", "up.one"), ("feed.b", "up.two")];
pub const TRIO: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three")];
pub const QUARTET: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.e", "up.four")];
pub const PAIRED: Names = &[("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.d", "up.one")];
pub const FAR_NODES: Names = &[("node.p", "up.nodes-p"), ("node.q", "up.nodes-q")];

/// Draws of one case.
#[derive(Clone)]
pub struct Draws(pub String);
impl Draws {
    pub fn get(&self, lo: i64, hi: i64, tag: impl std::fmt::Display) -> i64 {
        between(&self.0, lo, hi, &format!("plan|{tag}"))
    }
}
/// What a family is built from: the incident lasts from tick `s` to before `e`.
pub struct Case {
    pub s: i64,
    pub e: i64,
    pub r: Draws,
    pub incident: bool,
}
/// One family: what is usual on its tape, and what goes wrong in `plan`.
pub struct Family {
    pub subjects: &'static [&'static str],
    pub plan: Plan<'static>,
    pub habit: Option<OnReading<'static>>,
    pub head_habit: Option<OnChain<'static>>,
    pub final_habit: Option<OnChain<'static>>,
    pub second: Option<Box<(&'static str, Family)>>,
}
impl Default for Family {
    fn default() -> Self {
        Self { subjects: &[ONE, TWO], plan: Plan::default(), habit: None, head_habit: None, final_habit: None, second: None }
    }
}
impl Family {
    /// Builds the tape. Without the incident it has the same draws and no labels.
    pub fn build(self, name: &str, key: &str, network: &str, start: Time, ticks: i64, incident: bool) -> Scenario {
        let Self { subjects, plan, mut habit, mut head_habit, mut final_habit, second } = self;
        let Plan { providers, sources, noise, levels, calibration, mut level, mut reading, mut heads, mut finals, mut extra, mut labels } = plan;
        if !incident {
            (level, reading, heads, finals, extra, labels) = (None, None, None, None, None, vec![]);
        }
        let reading: OnReading<'static> = Box::new(move |o, x| {
            let usual = habit.as_mut().map_or_else(|| vec![o.clone()], |f| f(o.clone(), x));
            usual.into_iter().flat_map(|o| if let Some(f) = &mut reading { f(o, x) } else { vec![o] }).collect()
        });
        let both = |mut a: Option<OnChain<'static>>, mut b: Option<OnChain<'static>>| -> OnChain<'static> {
            Box::new(move |h, x| {
                let usual = a.as_mut().map_or_else(|| vec![h.clone()], |f| f(h.clone(), x));
                usual.into_iter().flat_map(|h| if let Some(f) = &mut b { f(h, x) } else { vec![h] }).collect()
            })
        };
        let (heads, finals) = (both(head_habit.take(), heads.take()), both(final_habit.take(), finals.take()));
        let plan =
            Plan { providers, sources, noise, levels, calibration, level, reading: Some(reading), heads: Some(heads), finals: Some(finals), extra, labels };
        let mut out = world(&Frame { seed: key, start, ticks, subjects, network }, plan);
        if let Some(second) = second {
            let far = second.1.build(name, key, second.0, start, ticks, incident);
            out.records.extend(far.records);
            out.records.sort_by(|a, b| a.known().cmp(&b.known()).then_with(|| a.id().cmp(b.id())));
            out.labels.extend(far.labels);
        }
        Scenario { family: name.to_owned(), ..out }
    }
}
/// One frozen set.
pub struct Set {
    pub name: &'static str,
    pub families: &'static [&'static str],
    pub seeds: &'static [u32],
    pub scenario: fn(&str, u32, bool) -> Scenario,
}
pub const SETS: [Set; 4] = [first::SET, second::SET, third::SET, fourth::SET];
impl Set {
    pub fn cases(&self) -> impl Iterator<Item = (&'static str, u32)> {
        let seeds = self.seeds;
        self.families.iter().flat_map(move |f| seeds.iter().map(|s| (*f, *s)))
    }
}
/// The start of a case that has its own part of the year.
pub fn slot(set: &Set, family: &str, seed: u32) -> i64 {
    i64::try_from(set.cases().position(|c| c == (family, seed)).expect("a frozen case")).expect("a small number")
}
pub fn at(s: &str) -> i64 {
    Time::parse(s).expect("a time").ms
}

// Readings.
pub fn put(o: Observation, n: i128) -> Observation {
    Observation { status: if n == 0 { Status::ObservedZero } else { Status::Observed }, value: Some(text(n, 8)), ..o }
}
pub const fn scaled(n: i128, ppm: i64) -> i128 {
    n * (1_000_000 + ppm as i128) / 1_000_000
}
/// Moves the value that a reading already has, which may belong to an older block.
pub fn bent(o: Observation, ppm: i64) -> Observation {
    let n: i128 = o.value.as_ref().expect("a value").replace('.', "").parse().expect("a number");
    put(o, scaled(n, ppm))
}
pub fn blank(o: Observation, status: Status, reason: &str) -> Observation {
    Observation { status, value: None, missing_reason: Some(reason.into()), ..o }
}
pub fn down(o: Observation) -> Observation {
    blank(o, Status::Unavailable, "endpoint_down")
}
pub fn idle(o: Observation) -> Observation {
    blank(o, Status::NoActivity, "no_trades")
}
pub fn model(o: Observation, name: &str) -> Observation {
    Observation { model_revision: Some(name.into()), ..o }
}
/// Cuts decimals off.
pub fn trim(o: Observation, decimals: usize) -> Observation {
    let value = o.value.map(|v| v[..v.find('.').expect("a point") + 1 + decimals].to_owned());
    Observation { decimals: i64::try_from(decimals).expect("few"), value, ..o }
}
pub fn known(o: Observation, ms: i64, wait: i64) -> Observation {
    Observation { collected_at: Time::at(ms), first_known_at: Time::at(ms + wait), ..o }
}
/// Revision `nth` of reading `base` with the content of `o`.
pub fn restate(o: Observation, base: &Observation, nth: i64, ms: i64) -> Observation {
    let earlier = if nth == 1 { base.id.clone() } else { format!("{}.r{}", base.id, nth - 1) };
    let fix = Observation {
        id: format!("{}.r{nth}", base.id),
        revision: nth,
        correction_of: Some(earlier),
        correction_reason: Some("source_restatement".into()),
        ..o
    };
    known(fix, ms, 900)
}
/// The content of an older reading under the ID and the times of a new one.
pub fn older(o: Observation, past: &Observation) -> Observation {
    Observation { value: past.value.clone(), status: past.status, block: past.block.clone(), effective_at: past.effective_at, ..o }
}
/// Remembers the readings of a tape, so that a later one can repeat an older one.
#[derive(Default)]
pub struct Memory(BTreeMap<(usize, String, i64), Observation>);
impl Memory {
    pub fn save(&mut self, o: &Observation, x: &Spot<'_>) {
        self.0.insert((x.si, x.provider.to_owned(), x.i), o.clone());
    }
    pub fn at(&self, x: &Spot<'_>, i: i64) -> &Observation {
        &self.0[&(x.si, x.provider.to_owned(), i)]
    }
}

// Changes.
pub fn reading(f: impl FnMut(Observation, &Spot<'_>) -> Vec<Observation> + 'static) -> Option<OnReading<'static>> {
    Some(Box::new(f))
}
/// Changes the readings for which `when` holds.
pub fn when(when: impl Fn(&Spot<'_>) -> bool + 'static, f: impl Fn(Observation, &Spot<'_>) -> Observation + 'static) -> Option<OnReading<'static>> {
    reading(move |o, x| vec![if when(x) { f(o, x) } else { o }])
}
pub fn dropped(when: impl Fn(&Spot<'_>) -> bool + 'static) -> Option<OnReading<'static>> {
    reading(move |o, x| if when(x) { vec![] } else { vec![o] })
}
/// Changes every reading.
pub fn all(f: impl Fn(Observation, &Spot<'_>) -> Observation + 'static) -> Option<OnReading<'static>> {
    when(|_| true, f)
}
/// Remembers every reading, and lets `f` answer with an older one.
pub fn recalled(mut f: impl FnMut(Observation, &Spot<'_>, &Memory) -> Observation + 'static) -> Option<OnReading<'static>> {
    let mut past = Memory::default();
    reading(move |o, x| {
        past.save(&o, x);
        vec![f(o, x, &past)]
    })
}
pub const fn during(i: i64, s: i64, e: i64) -> bool {
    i >= s && i < e
}
pub const fn phase(i: i64, n: i64) -> i64 {
    i.rem_euclid(n)
}
pub const fn next(s: i64, n: i64) -> i64 {
    (s + n - 1).div_euclid(n) * n
}
pub fn level(f: impl Fn(i64, usize) -> i64 + 'static) -> Option<dsi_anomaly::synthetic::OnLevel<'static>> {
    Some(Box::new(f))
}

// The chain.
pub fn heads(f: impl FnMut(Chain, &Node<'_>) -> Vec<Chain> + 'static) -> Option<OnChain<'static>> {
    Some(Box::new(f))
}
pub fn mark(h: Chain, block: Block) -> Chain {
    Chain { effective_at: block.time, block, ..h }
}
/// Marks that stand still on the ticks from `s` to before `e`, of one source or of all.
pub fn stop(s: i64, e: i64, only: Option<&'static str>) -> Option<OnChain<'static>> {
    let mut last: BTreeMap<(String, ChainEvent), Block> = BTreeMap::new();
    heads(move |h, x| {
        if only.is_some_and(|o| o != x.source) {
            return vec![h];
        }
        let key = (x.source.to_owned(), h.event);
        if x.i < s {
            last.insert(key.clone(), h.block.clone());
        }
        vec![match last.get(&key) {
            Some(b) if during(x.i, s, e) => mark(h, b.clone()),
            _ => h,
        }]
    })
}
/// The height at which the finalized mark of a tick stands.
pub const fn epoch(i: i64, calibration: i64) -> i64 {
    ((i + calibration) * 5 - 64).div_euclid(32)
}
pub fn next_epoch(s: i64, calibration: i64) -> i64 {
    (s..).find(|i| epoch(*i, calibration) != epoch(s - 1, calibration)).expect("one comes")
}
/// A report that the `depth` blocks before tick `at` were removed, collected and known at these waits after tick `heard`.
pub struct Fork {
    pub source: &'static str,
    pub linked: bool,
    pub at: i64,
    pub depth: i64,
    pub heard: i64,
    pub waits: [i64; 2],
}
impl Fork {
    pub fn report(&self, clock: &Clock, network: &str) -> Draft {
        let top = clock.tick(self.at);
        let short = self.source.split('.').nth(1).expect("a name");
        let block = clock.block(top);
        Draft::Chain(Chain {
            id: format!("chain.{short}.reorg.{}", self.at),
            network: network.into(),
            event: ChainEvent::Reorg,
            source: self.source.into(),
            upstream: Some(format!("up.nodes-{short}")),
            basis: if self.linked { dsi_anomaly::observation::Basis::Linked } else { dsi_anomaly::observation::Basis::Reported },
            ancestor: Some(clock.block(top - (self.depth + 1) * BLOCK).number),
            orphaned: (0..self.depth).map(|k| clock.fork(top - (self.depth - k) * BLOCK, "old").hash).collect(),
            effective_at: block.time,
            block,
            collected_at: Time::at(clock.tick(self.heard) + self.waits[0]),
            first_known_at: Time::at(clock.tick(self.heard) + self.waits[1]),
        })
    }
}
pub fn forks(reports: Vec<Fork>) -> Option<dsi_anomaly::synthetic::Extra<'static>> {
    Some(Box::new(move |clock| reports.iter().map(|f| f.report(clock, "net.synthetic")).collect()))
}
/// Readings and heads that use the branch `old` when `when` holds.
pub fn on_old(when: impl Fn(i64) -> bool + Clone + 'static) -> (Option<OnReading<'static>>, Option<OnChain<'static>>) {
    let also = when.clone();
    let r = reading(move |o, x| vec![if when(x.i) { Observation { block: Some(x.clock.fork(x.t, "old")), ..o } } else { o }]);
    (r, heads(move |h, x| vec![if also(x.i) { Chain { block: x.clock.fork(x.t, "old"), ..h } } else { h }]))
}

// Labels.
pub fn label(subject: &'static str, from: i64, to: i64, category: Category, causes: &[&'static str]) -> Truth {
    Truth::on(subject, from, to, category, causes)
}
pub fn both(from: i64, to: i64, category: Category, causes: &[&'static str]) -> Vec<Truth> {
    [ONE, TWO].map(|s| label(s, from, to, category, causes)).into()
}
pub fn accept(l: Truth, other: Category) -> Truth {
    Truth { accept: Some(vec![other]), ..l }
}
pub fn accepting(ls: Vec<Truth>, other: Category) -> Vec<Truth> {
    ls.into_iter().map(|l| accept(l, other)).collect()
}
pub fn corrected(l: Truth, at: i64, to: Category) -> Truth {
    Truth { corrected_at: Some(at), corrected: Some(to), ..l }
}
