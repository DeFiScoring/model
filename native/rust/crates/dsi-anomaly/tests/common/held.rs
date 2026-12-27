//! What is known at one moment, with the calibration and every stored value open to change.
use super::{SUBJECT, calibrated, checked, custom, kind, tick};
use dsi_anomaly::calibrate::{Calibration, NetworkCalibration, ProviderCalibration, Rhythm, SubjectCalibration};
use dsi_anomaly::classify::{Features, Finding, Measured, Moment, Verdict, assess};
use dsi_anomaly::config::Config;
use dsi_anomaly::state::{Bounds, Network, Provider, Source, State};
use dsi_anomaly::synthetic::{Plan, Scenario, TICK};
use serde_json::json;
use std::cell::Cell;

pub const NET: &str = "net.synthetic";
/// Every record of tick 30 is known by then.
pub const NOW: i64 = tick(30) + 10_000;
/// A limit that nothing reaches.
pub const FAR: i64 = 1 << 40;

/// What is known at one moment.
pub struct Held {
    pub state: State,
    pub cal: Calibration,
    pub config: Config,
    pub at: i64,
}
impl Held {
    pub fn new(x: &Scenario, at: i64) -> Self {
        let config = Config::default();
        let mut state = State::default();
        for r in x.records.iter().filter(|r| r.known() <= at) {
            state.apply(&checked(r), Bounds { skew_ms: config.skew_ms, max_subjects: 8, tick_ms: TICK });
        }
        Self { state, cal: calibrated(x, &json!({})), config, at }
    }
    pub fn at(&self, at: i64) -> Verdict {
        self.judged(at).0
    }
    /// The verdict, and whether it needed something that is no longer stored.
    pub fn judged(&self, at: i64) -> (Verdict, bool) {
        let evicted = Cell::new(false);
        let moment = Moment { at, known_by: at, calibration: &self.cal, config: &self.config, evicted: &evicted };
        (assess(&self.state.subjects[SUBJECT], &self.state.networks[NET], moment), evicted.get())
    }
    pub fn say(&self) -> Verdict {
        self.at(self.at)
    }
    pub fn kinds(&self) -> Vec<String> {
        self.say().all().map(kind).collect()
    }
    pub fn subject(&mut self) -> &mut SubjectCalibration {
        self.cal.subjects.get_mut(SUBJECT).unwrap()
    }
    pub fn chain(&mut self) -> &mut Network {
        self.state.networks.get_mut(NET).unwrap()
    }
    pub fn provider(&mut self, name: &str) -> &mut Provider {
        self.state.subjects.get_mut(SUBJECT).unwrap().providers.get_mut(name).unwrap()
    }
    pub fn net(&mut self) -> &mut NetworkCalibration {
        self.cal.networks.get_mut(NET).unwrap()
    }
    pub fn rhythm(&mut self) -> &mut Rhythm {
        self.net().finality.as_mut().unwrap()
    }
    pub fn feed(&mut self, name: &str) -> &mut ProviderCalibration {
        self.subject().providers.get_mut(name).unwrap()
    }
    pub fn measured(&self, name: &str) -> Measured {
        match &self.say().features[name] {
            Features::Present(m) => m.clone(),
            Features::Absent { .. } => panic!("{name} is absent"),
        }
    }
    /// Every node repeats its newest head now, so it is not silent and only the age of the head counts.
    pub fn poll(&mut self) {
        for s in self.chain().sources.values_mut() {
            s.head.last_mut().unwrap().seen.push(NOW);
        }
    }
    /// The newest reading of `feed.b` names this height.
    pub fn answered_from(&mut self, number: i64) {
        let slots = &mut self.provider("feed.b").slots;
        slots.iter_mut().rev().find(|s| s.eff <= NOW).unwrap().revs[0].record.block.as_mut().unwrap().number = number;
    }
    pub fn sources(&self) -> impl Iterator<Item = &Source> {
        self.state.networks[NET].sources.values()
    }
}
pub fn quiet() -> Held {
    Held::new(&custom(Plan::default()), NOW)
}
pub fn named<'a>(v: &'a Verdict, k: &str) -> &'a Finding {
    v.all().find(|f| kind(f) == k).unwrap_or_else(|| panic!("{k} not in {:?}", v.all().map(kind).collect::<Vec<_>>()))
}
pub fn ids(f: &Finding, role: &str) -> Vec<String> {
    f.evidence.iter().filter(|e| e.role == role).map(|e| e.id.clone()).collect()
}
