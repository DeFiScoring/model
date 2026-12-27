//! Shared support: tapes, changes of tapes, and runs.
#![allow(dead_code)] // each test file uses some of it
use dsi_anomaly::calibrate::{Calibration, Window, calibrate};
use dsi_anomaly::classify::{Category, Finding};
use dsi_anomaly::config::Config;
use dsi_anomaly::engine::{Decided, Engine, Event, Restatement, Stats};
use dsi_anomaly::observation::{Block, Chain, ChainEvent, Draft, Observation, Record, Time};
use dsi_anomaly::synthetic::{Frame, OnReading, Plan, Scenario, Spot, TICK, scenario, shifted, text, world};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::collections::BTreeSet;
use std::rc::Rc;
pub mod finality;
pub mod held;

pub const SUBJECT: &str = "net.synthetic|market.one|metric.level";
pub const START: Time = Time::at(1_768_003_200_000);
pub const NONE: &str = "none/null";
pub const fn tick(i: i64) -> i64 {
    START.ms + i * TICK
}
pub const fn at(i: i64) -> Time {
    Time::at(tick(i))
}
pub fn dev(family: &str) -> Scenario {
    seeded(family, "test-1")
}
pub fn seeded(family: &str, seed: &str) -> Scenario {
    scenario(family, seed, START).expect("a family")
}
pub fn custom(plan: Plan<'_>) -> Scenario {
    world(&Frame::new("test-1", START), plan)
}
pub fn config(over: &Value) -> Config {
    Config::read(over).expect("settings")
}
pub fn checked(r: &Draft) -> Record {
    r.read().expect("a good record")
}
/// The checked records. A malformed one is left out, as the calibration of the reference does.
pub fn records(x: &Scenario) -> Vec<Record> {
    x.records.iter().filter_map(|r| r.read().ok()).collect()
}
pub fn calibrated(x: &Scenario, over: &Value) -> Calibration {
    calibrate(&records(x), Window { from: x.from, to: x.start }, &config(over)).expect("a calibration")
}
/// Records after the start, by the time at which they became known.
pub fn live(x: &Scenario) -> Vec<Draft> {
    let mut out: Vec<Draft> = x.records.iter().filter(|r| r.known() > x.start.ms).cloned().collect();
    out.sort_by_key(Draft::known);
    out
}

pub type Change = Option<OnReading<'static>>;
pub type Sink = Box<dyn FnMut(&Event)>;
pub type Heard = Rc<RefCell<Vec<Event>>>;
pub fn listener(heard: &Heard) -> Sink {
    let heard = Rc::clone(heard);
    Box::new(move |e| heard.borrow_mut().push(e.clone()))
}
pub struct Started {
    pub engine: Engine<Sink>,
    pub heard: Heard,
    pub calibration: Calibration,
    pub config: Config,
}
pub fn started_with(x: &Scenario, over: &Value) -> Started {
    let (calibration, config, heard) = (calibrated(x, over), config(over), Heard::default());
    let mut engine = Engine::new(calibration.clone(), config.clone(), x.start, listener(&heard)).expect("an engine");
    engine.prime(&records(x)).expect("not started");
    Started { engine, heard, calibration, config }
}
pub fn started(x: &Scenario) -> Started {
    started_with(x, &json!({}))
}
pub struct Ran {
    pub events: Vec<Event>,
    pub digest: String,
    pub stats: Stats,
    pub calibration: Calibration,
}
pub fn finish(mut s: Started, until: Time) -> Ran {
    s.engine.advance(until).expect("a tick");
    Ran { events: s.heard.take(), digest: s.engine.digest().to_owned(), stats: s.engine.stats().clone(), calibration: s.calibration }
}
pub fn ordered(x: &Scenario, order: &[Draft], until: Time) -> Ran {
    let mut s = started(x);
    for r in order {
        s.engine.push(checked(r)).expect("no failure");
    }
    finish(s, until)
}
pub fn run(x: &Scenario) -> Ran {
    ordered(x, &live(x), x.end)
}
impl Ran {
    pub fn verdicts(&self) -> impl DoubleEndedIterator<Item = &Decided> {
        self.events.iter().filter_map(Event::verdict)
    }
    pub fn restatements(&self) -> impl DoubleEndedIterator<Item = &Restatement> {
        self.events.iter().filter_map(Event::restatement)
    }
    pub fn mine(&self) -> impl DoubleEndedIterator<Item = &Decided> {
        self.verdicts().filter(|v| v.verdict.subject == SUBJECT)
    }
    /// The verdict on the first subject at a tick.
    pub fn of(&self, i: i64) -> &Decided {
        self.mine().find(|v| v.verdict.at.ms == tick(i)).expect("a verdict")
    }
    pub fn cause(&self, i: i64) -> Option<&'static str> {
        self.of(i).verdict.finding.cause
    }
    /// `category/cause` of each verdict on the first subject.
    pub fn kinds(&self) -> Vec<String> {
        self.mine().map(|v| kind(&v.verdict.finding)).collect()
    }
    pub fn refused(&self, reason: &str) -> u64 {
        self.stats.refused.get(reason).copied().unwrap_or(0)
    }
    #[track_caller]
    pub fn has(&self, want: &[&str]) {
        let kinds: BTreeSet<String> = self.kinds().into_iter().collect();
        for k in want {
            assert!(kinds.contains(*k), "{k} not in {kinds:?}");
        }
    }
    #[track_caller]
    pub fn never(&self, prefix: &str) {
        let kinds: BTreeSet<String> = self.kinds().into_iter().collect();
        assert!(!kinds.iter().any(|k| k.starts_with(prefix)), "{prefix} in {kinds:?}");
    }
    #[track_caller]
    pub fn only(&self, allowed: &str) {
        let kinds: BTreeSet<String> = self.kinds().into_iter().collect();
        assert!(kinds.iter().all(|k| k == allowed), "only {allowed}, but {kinds:?}");
    }
}
pub fn kind(f: &Finding) -> String {
    format!("{}/{}", f.category, f.cause.unwrap_or("null"))
}
pub fn incident(d: &Decided, c: Category) -> bool {
    d.verdict.finding.category == c
}

// Changes of tapes.
/// The reading with its level moved by parts per million.
pub fn scaled(o: Observation, ppm: i64) -> Observation {
    let n: i128 = o.value.as_ref().expect("a value").replace('.', "").parse().expect("a number");
    Observation { value: Some(text(shifted(n, ppm), 8)), ..o }
}
/// The reading, known so much later.
pub fn later(o: Observation, ms: i64) -> Observation {
    Observation { collected_at: o.collected_at.plus(ms), first_known_at: o.first_known_at.plus(ms), ..o }
}
/// The reading with all three times.
pub fn timed(o: Observation, eff: i64, collected: i64, known: i64) -> Observation {
    Observation { effective_at: Time::at(eff), collected_at: Time::at(collected), first_known_at: Time::at(known), ..o }
}
pub fn named(o: &Observation, more: &str) -> Observation {
    Observation { id: format!("{}{more}", o.id), ..o.clone() }
}
/// A correction of `o` with the same content.
pub fn fix(o: &Observation, revision: i64) -> Observation {
    Observation { revision, correction_of: Some(o.id.clone()), correction_reason: Some("reason.x".into()), ..named(o, &format!(".r{revision}")) }
}
pub fn reading<'a>(f: impl FnMut(Observation, &Spot<'_>) -> Vec<Observation> + 'a) -> Option<OnReading<'a>> {
    Some(Box::new(f))
}
pub fn edit<'a>(when: impl Fn(&Spot<'_>) -> bool + 'a, f: impl Fn(Observation, &Spot<'_>) -> Observation + 'a) -> Option<OnReading<'a>> {
    reading(move |o, x| vec![if when(x) { f(o, x) } else { o }])
}
pub fn providers(names: &[&str]) -> Vec<(&'static str, &'static str)> {
    let all = [("feed.a", "up.one"), ("feed.b", "up.two"), ("feed.c", "up.three"), ("feed.d", "up.one"), ("feed.e", "up.four")];
    all.into_iter().filter(|p| names.contains(&p.0)).collect()
}
pub fn add(x: &Scenario, more: impl IntoIterator<Item = Draft>) -> Scenario {
    let mut x = x.clone();
    x.records.extend(more);
    x
}
pub fn map(x: &Scenario, f: impl Fn(Draft) -> Draft) -> Scenario {
    Scenario { records: x.records.iter().cloned().map(f).collect(), ..x.clone() }
}
pub fn keep(x: &Scenario, f: impl Fn(&Draft) -> bool) -> Scenario {
    Scenario { records: x.records.iter().filter(|r| f(r)).cloned().collect(), ..x.clone() }
}
pub fn on_readings(x: &Scenario, f: impl Fn(Observation) -> Observation) -> Scenario {
    map(x, |r| if let Draft::Observation(o) = r { Draft::Observation(f(o)) } else { r })
}
pub fn on_chain(x: &Scenario, f: impl Fn(Chain) -> Chain) -> Scenario {
    map(x, |r| if let Draft::Chain(c) = r { Draft::Chain(f(c)) } else { r })
}
/// The first reading that fits.
pub fn find(rows: &[Draft], f: impl Fn(&Observation) -> bool) -> Observation {
    rows.iter().filter_map(Draft::reading).find(|o| f(o)).cloned().expect("a reading")
}
/// The reading of a provider for a tick of the first subject.
pub fn row(x: &Scenario, provider: &str, i: i64) -> Observation {
    find(&x.records, |o| o.provider == provider && o.subject == "market.one" && o.effective_at.ms == tick(i))
}
pub fn mark(rows: &[Draft], event: ChainEvent) -> Chain {
    rows.iter().filter_map(Draft::chain).find(|c| c.event == event).cloned().expect("a mark")
}
pub fn heard(c: Chain, ms: i64) -> Chain {
    Chain { collected_at: Time::at(ms), first_known_at: Time::at(ms), ..c }
}
pub fn moved(c: Chain, block: Block) -> Chain {
    Chain { effective_at: block.time, block, ..c }
}
