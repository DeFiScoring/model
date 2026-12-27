//! Development scenarios for finality stalls. They are for choosing and testing
//! a rule, never for judging it. Each rhythm sets how fast blocks come and how
//! finality follows them. The numbers are invented.
use dsi_anomaly::classify::Category;
use dsi_anomaly::observation::{Block, Chain, Observation, Time};
use dsi_anomaly::parts;
use dsi_anomaly::synthetic::{Frame, HEADS, Node, Plan, Scenario, Spot, TICK, Truth, between, world};
use dsi_replay::canonical::sha256;
use std::collections::BTreeMap;

const S: i64 = 1_000;
/// `block`: ms per block. `step`: ms between finality updates. `depth`: age of a block when it can become final.
/// `skip`: percent of updates that do not come. `late`: largest extra delay of an update in ms.
#[derive(Clone, Copy)]
pub struct Rhythm {
    pub name: &'static str,
    block: i64,
    pub step: i64,
    depth: i64,
    skip: i64,
    pub late: i64,
    calibration: i64,
    ticks: i64,
}
const fn rhythm(name: &'static str, [block, step, depth, skip, late, calibration, ticks]: [i64; 7]) -> Rhythm {
    Rhythm { name, block, step, depth, skip, late, calibration, ticks }
}
pub const RHYTHMS: [Rhythm; 7] = [
    rhythm("epochs", [12 * S, 384 * S, 768 * S, 3, 0, 180, 120]),
    rhythm("rollup_on_epochs", [250, 384 * S, 1_000 * S, 3, 90 * S, 180, 120]),
    rhythm("certificates", [400, 400, 400, 0, 0, 120, 80]),
    rhythm("fixed_depth", [30 * S, 30 * S, 240 * S, 0, 0, 120, 80]),
    rhythm("irregular_votes", [2 * S, 45 * S, 20 * S, 30, 60 * S, 240, 120]),
    rhythm("slow_blocks", [600 * S, 600 * S, 3_600 * S, 0, 0, 600, 240]),
    rhythm("few_updates", [5 * S, 2_400 * S, 2_400 * S, 0, 0, 260, 260]), // five updates in the calibration window
];
/// A stall lasts at least six updates and 20 ticks. One or two missing updates are ordinary and carry no label.
pub const KINDS: [&str; 8] =
    ["quiet", "stall", "one_update_missing", "two_updates_missing", "half_speed", "one_node_stuck", "stall_then_halt", "nodes_share_upstream"];
/// Outside the published counts: the whole chain slows to a quarter, and finality keeps pace with it.
pub const CHAIN_SLOWS: &str = "chain_slows";
/// Outside the counts too: the chain is healthy and nobody reports its final block for a while.
pub const MARKS_MISSING: &str = "marks_missing";
/// And these: a stall after both nodes moved to one upstream, or after one moved behind the other's.
pub const MERGE: [&str; 2] = ["to_a_new_one", "to_the_others"];

pub fn named(name: &str) -> Rhythm {
    *RHYTHMS.iter().find(|r| r.name == name).expect("a rhythm")
}
/// When the incident is, and how the two times of the chain relate.
#[derive(Clone)]
struct Tape {
    r: Rhythm,
    kind: String,
    seed: String,
    origin: i64,
    stop: i64,
    end: i64,
    halt: i64,
}
impl Tape {
    fn number(&self, t: i64) -> i64 {
        5_000_000 + (t - self.origin).div_euclid(self.r.block)
    }
    fn is(&self, kind: &str) -> bool {
        self.kind == kind
    }
    fn block(&self, n: i64) -> Block {
        let t = self.origin + (n - 5_000_000) * self.r.block;
        let made = if self.is(CHAIN_SLOWS) && t > self.stop { self.stop + (t - self.stop) * 4 } else { t };
        Block { number: n, hash: format!("0x{}", &sha256(parts![self.seed, self.r.name, n].as_bytes())[..40]), time: Time::at(made) }
    }
    fn paced(&self, t: i64) -> i64 {
        if self.is(CHAIN_SLOWS) && t > self.stop { self.stop + (t - self.stop) / 4 } else { t }
    }
    /// Newest final height in the ordinary case: the last update that was not skipped and has arrived.
    fn usual(&self, t: i64) -> i64 {
        let Rhythm { name, step, depth, skip, late, .. } = self.r;
        let mut k = (t - self.origin - depth).div_euclid(step);
        let arrived = |k: i64| self.origin + k * step + depth + if late > 0 { between(&self.seed, 0, late, &parts!["late", name, k]) } else { 0 };
        while between(&self.seed, 1, 100, &parts!["skip", name, k]) <= skip || arrived(k) > t {
            k -= 1;
        }
        self.number(self.origin + k * step)
    }
    fn finality(&self, t: i64, node: &str) -> i64 {
        let stuck = |until: i64| if t >= self.stop && t < until { self.usual(self.stop) } else { self.usual(t) };
        match self.kind.as_str() {
            CHAIN_SLOWS => self.usual(self.paced(t)),
            "stall" | "nodes_share_upstream" | "stall_then_halt" | "to_a_new_one" | "to_the_others" => stuck(self.end),
            "one_node_stuck" if node == "node.x" => stuck(self.end),
            "one_update_missing" => stuck(self.stop + self.r.step.max(TICK)),
            "two_updates_missing" => stuck(self.stop + 2 * self.r.step.max(TICK)),
            "half_speed" if t >= self.stop => self.usual(self.stop + (t - self.stop) / 2),
            _ => self.usual(t),
        }
    }
    fn head(&self, t: i64) -> i64 {
        self.number(self.paced(if t < self.end { t.min(self.halt) } else { t }))
    }
    fn mark(&self, c: Chain, n: i64) -> Chain {
        let block = self.block(n);
        Chain { effective_at: block.time, block, ..c }
    }
}
pub fn finality_scenario(r: Rhythm, kind: &str, seed: &str) -> Scenario {
    lasting(r, kind, seed, 20)
}
/// `lasts`: the least number of ticks of the incident. The tape is at least as long.
pub fn lasting(r: Rhythm, kind: &str, seed: &str, lasts: i64) -> Scenario {
    let start = super::START;
    let ticks = if lasts > 20 { lasts } else { r.ticks };
    let from = between(seed, 20, 30, &parts!["from", r.name]);
    let long = lasts.max(-(-r.step.max(TICK) * 6).div_euclid(TICK));
    let to = (ticks - 1).min(from + long);
    let at = |i: i64| start.ms + i * TICK;
    let tape = Tape {
        r,
        kind: kind.to_owned(),
        seed: seed.to_owned(),
        origin: at(-r.calibration) - 40 * r.step.max(r.depth),
        stop: at(from),
        end: at(to),
        halt: if kind == "stall_then_halt" { at(from + (long + 1) / 2) } else { i64::MAX },
    };
    let moved = |c: Chain, x: &Node<'_>| match tape.kind.as_str() {
        "to_a_new_one" if x.i >= from - 5 => Chain { upstream: Some("up.shared".into()), ..c },
        "to_the_others" if x.i >= from - 5 && x.source == "node.y" => Chain { upstream: Some("up.nodes-x".into()), ..c },
        _ => c,
    };
    let heads = |c: Chain, x: &Node<'_>| vec![tape.mark(moved(c, x), tape.head(x.t))];
    let finals = |c: Chain, x: &Node<'_>| {
        let missing = kind == MARKS_MISSING && x.t >= tape.stop && x.t < tape.end;
        if missing { vec![] } else { vec![tape.mark(moved(c, x), tape.finality(x.t, x.source))] }
    };
    // A feed repeats its reading until the next block.
    let mut kept: BTreeMap<(String, i64), Observation> = BTreeMap::new();
    let reading = |o: Observation, x: &Spot<'_>| {
        kept.insert((x.provider.to_owned(), x.i), o.clone());
        let mut i = x.i;
        while i > -r.calibration && tape.head(at(i)) == tape.head(at(i - 1)) {
            i -= 1;
        }
        let old = kept.get(&(x.provider.to_owned(), i)).unwrap_or(&o).clone();
        vec![Observation { block: Some(tape.block(tape.head(x.t))), id: o.id, collected_at: o.collected_at, first_known_at: o.first_known_at, ..old }]
    };
    let truth = |to, causes: &[&'static str]| vec![Truth::on("market.one", from, to, Category::ChainIncident, causes)];
    let plan = Plan {
        providers: super::providers(&["feed.a", "feed.b", "feed.c"]),
        // Two nodes with one upstream are one report, so nothing about the chain follows.
        sources: if kind == "nodes_share_upstream" { vec![("node.x", "up.same"), ("node.y", "up.same")] } else { HEADS.to_vec() },
        calibration: r.calibration,
        heads: Some(Box::new(heads)),
        finals: Some(Box::new(finals)),
        reading: Some(Box::new(reading)),
        labels: match kind {
            "stall" | "stall_then_halt" => truth(to, &["finality_stall", "chain_halt"]),
            "half_speed" => truth(ticks, &["finality_stall"]),
            _ => vec![],
        },
        ..Plan::default()
    };
    let x = world(&Frame { ticks, subjects: &["market.one"], ..Frame::new(&format!("{seed}.{}", r.name), start) }, plan);
    Scenario { family: format!("{}.{kind}", r.name), ..x }
}
