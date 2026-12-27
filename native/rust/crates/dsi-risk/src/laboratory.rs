//! Nine stresses on one invented lending system. Each gives a range over its
//! stated parameters. There is no probability, no score and no real market
//! here: the system and every parameter range were chosen, not measured.
use crate::cascade::{ASSUMPTIONS, Oracle, Outcome, Scenario, Shock};
use crate::contagion::Network;
use crate::mechanics::oracle::delay_effect;
use crate::mechanics::stablecoin::{Issuer, redemption_run};
use crate::{Error, Result, need, read, write};
use dsi_replay::canonical::{compare, digest};
use dsi_replay::rational::{Rat, Rounding};
use serde::Serialize;
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

const ACCOUNTS: i64 = 24;
/// Values of the parameters of a stress.
pub type Values = BTreeMap<&'static str, Rat>;

fn part(n: i64, d: i64) -> Rat {
    Rat::new(n, d).unwrap_or(Rat::zero()) // the denominators here are constants
}
/// Bids 1% apart below the price, `size` units at each level.
fn book(price: i64, size: &str, levels: i64) -> Value {
    (0..levels).map(|i| json!({ "price": part(price * (99 - i), 100), "size": size })).collect()
}
/// 24 borrowers with debts from 41% to 87% of their collateral, at a threshold
/// of 80% or 90%. Those that could be liquidated at the start are left out.
/// `largest` is the part of all collateral that the first one holds.
///
/// # Errors
/// When the part is not a fraction.
pub fn system(largest: &Rat) -> Result<Value> {
    need(crate::one_or_less(largest), "fraction_between_0_and_1")?;
    let assets = [("ether", 2_000, "0.8"), ("receipt", 2_200, "0.8"), ("stable", 1, "0.9")];
    let total = Rat::int(2_400_000);
    let big = &total * largest;
    let rest = (&total - &big).div(&Rat::int(ACCOUNTS - 1))?;
    let mut accounts = vec![];
    for (i, (asset, price, threshold)) in (0..ACCOUNTS).zip(assets.iter().cycle()) {
        let value = if i == 0 { &big } else { &rest };
        let debt = if i == 0 { part(79, 100) } else { part(41 + 2 * ((i * 7) % ACCOUNTS), 100) };
        if debt >= Rat::parse(threshold)? || value.is_zero() {
            continue;
        }
        let quantity = value.div(&Rat::int(*price))?;
        accounts.push(json!({ "id": format!("a{i:02}"), "collateral": { *asset: { "quantity": quantity, "threshold": threshold } }, "debt": value * debt }));
    }
    Ok(json!({
        "assets": {
            "ether": { "price": "2000", "oracle": "ether-feed", "bids": book(2_000, "16", 60) },
            "receipt": { "price": "2200", "oracle": "receipt-feed", "bids": book(2_200, "16", 45) },
            "stable": { "price": "1", "oracle": "stable-feed", "bids": book(1, "40000", 70) },
        },
        "oracles": { "ether-feed": "live", "receipt-feed": "live", "stable-feed": "frozen" },
        "accounts": accounts, "shock": { "prices": {}, "depth_lost": "0" }, "close_factor": "0.5", "bonus": "0.05",
        "liquidations_paused": false, "max_rounds": 60, "min_repay": "10",
    }))
}
/// The system in which nobody holds more than the others.
///
/// # Errors
/// Never in practice. The signature is that of [`system`].
pub fn even_system() -> Result<Value> {
    system(&part(1, ACCOUNTS))
}
fn stressed(mut s: Scenario, ether_and_receipt: Option<&Rat>, stable: Option<&Rat>, depth_lost: &Rat) -> Scenario {
    let falls = [("ether", ether_and_receipt), ("receipt", ether_and_receipt), ("stable", stable)];
    s.shock = Shock { prices: falls.into_iter().filter_map(|(k, f)| Some((k.into(), f?.clone()))).collect(), depth_lost: depth_lost.clone() };
    s
}

/// What a metric gives.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Measure {
    /// One number.
    Exact(Rat),
    /// Only a range is known, and this is its upper end.
    AtMost(Rat),
    /// No number.
    None,
}
impl Measure {
    fn upper(self) -> Option<Rat> {
        match self {
            Self::Exact(x) | Self::AtMost(x) => Some(x),
            Self::None => None,
        }
    }
}
/// Debt left without backing.
fn uncovered(o: Outcome) -> Measure {
    match o.shortfall.value() {
        Some(x) => Measure::Exact(x.clone()),
        None if o.state == "settled" => Measure::AtMost(o.shortfall.ends().1.clone()),
        None => Measure::None,
    }
}

/// Missed payments after a loss of the pool.
struct Missed {
    unpaid: Rat,
    by_contagion: Rat,
    defaults: Vec<String>,
}
/// Six lenders that also owe each other and outsiders. The first two supply most of the lending pool.
fn lenders(loss: &Rat) -> Result<Option<Missed>> {
    const LENDERS: [(&str, i64, i64); 6] = [("l1", 600, 260), ("l2", 300, 180), ("l3", 150, 160), ("l4", 90, 140), ("l5", 60, 120), ("l6", 0, 200)];
    const OWES: [(&str, &str, i64); 9] = [
        ("l1", "l3", 420),
        ("l1", "out", 380),
        ("l2", "l4", 220),
        ("l2", "out", 230),
        ("l3", "l5", 400),
        ("l3", "l6", 270),
        ("l4", "l6", 380),
        ("l5", "l6", 520),
        ("l6", "out", 1_100),
    ];
    let left = Rat::one() - loss;
    let mut assets = BTreeMap::from([("out".to_string(), Rat::zero())]);
    assets.extend(LENDERS.map(|(n, claim, other)| (n.into(), Rat::int(other * 1_000) + Rat::int(claim * 1_000) * &left)));
    let network = Network {
        nodes: LENDERS.iter().map(|l| l.0).chain(["out"]).map(Into::into).collect(),
        assets,
        owes: OWES
            .iter()
            .map(|(from, to, x)| crate::contagion::Obligation {
                id: format!("{from}-{to}"),
                from: (*from).into(),
                to: (*to).into(),
                amount: Rat::int(x * 1_000),
            })
            .collect(),
    };
    Ok(network.clear()?.ok().map(|c| Missed {
        unpaid: c.defaults.iter().map(|d| &d.unpaid).sum(),
        by_contagion: c.defaults.iter().filter(|d| d.cause == "contagion").map(|d| &d.unpaid).sum(),
        defaults: c.defaults.into_iter().map(|d| d.node).collect(),
    }))
}

impl Stress {
    /// The result at one point.
    ///
    /// # Errors
    /// When a parameter is missing or the system cannot be calculated.
    pub fn at(&self, values: &Values) -> Result<Measure> {
        need(self.ranges.iter().all(|r| values.contains_key(r.0)), "parameter_required")?;
        (self.metric)(values)
    }
}
/// One parameter: name, and its lowest, base and highest value.
pub type Range = (&'static str, [&'static str; 3]);
/// One stress. The system and all ranges were chosen.
#[derive(Clone, Copy, Debug)]
pub struct Stress {
    /// Its name.
    pub id: &'static str,
    /// The question.
    pub asks: &'static str,
    /// Its parameters, sorted by name.
    pub ranges: &'static [Range],
    /// Parameters that are whole numbers.
    integer: &'static [&'static str],
    metric: fn(&Values) -> Result<Measure>,
    /// What it rests on.
    pub assumptions: &'static [&'static str],
}
fn base_with(prices: Option<&Rat>, stable: Option<&Rat>, depth_lost: &Rat) -> Result<Scenario> {
    Ok(stressed(read(&even_system()?)?, prices, stable, depth_lost))
}
/// All nine.
pub const STRESSES: [Stress; 9] = [
    Stress {
        id: "collateral_price",
        asks: "Debt left without backing when crypto collateral falls",
        ranges: &[("depth_lost", ["0", "0.3", "0.7"]), ("fall", ["0.1", "0.25", "0.45"])],
        integer: &[],
        metric: |v| Ok(uncovered(base_with(Some(&v["fall"]), None, &v["depth_lost"])?.run()?)),
        assumptions: &["ether and the receipt fall together", "feeds follow the market at once"],
    },
    Stress {
        id: "liquidity",
        asks: "Eligible debt that liquidators could not repay",
        ranges: &[("depth_lost", ["0", "0.5", "0.95"]), ("fall", ["0.15", "0.25", "0.35"])],
        integer: &[],
        metric: |v| Ok(Measure::Exact(base_with(Some(&v["fall"]), None, &v["depth_lost"])?.run()?.debt.still_eligible)),
        assumptions: &["lost depth does not come back"],
    },
    Stress {
        id: "stablecoin_depeg",
        asks: "Debt left without backing when a feed keeps a stablecoin at one",
        ranges: &[("depth_lost", ["0", "0.5", "0.9"]), ("fall", ["0.02", "0.12", "0.3"])],
        integer: &[],
        metric: |v| Ok(uncovered(base_with(None, Some(&v["fall"]), &v["depth_lost"])?.run()?)),
        assumptions: &["the feed reports one throughout", "nobody repays or adds collateral"],
    },
    Stress {
        id: "stablecoin_run",
        asks: "Backing of each coin that is not redeemed",
        ranges: &[("demand", ["5", "35", "80"]), ("discount", ["0.02", "0.1", "0.3"])],
        integer: &[],
        metric: |v| {
            let issuer = Issuer { supply: Rat::int(100), liquid: Rat::int(25), illiquid: Rat::int(76), fire_discount: v["discount"].clone() };
            Ok(redemption_run(&issuer, &v["demand"])?.backing_of_the_rest.map_or(Measure::None, Measure::Exact))
        },
        assumptions: &["first come, first served, at par", "illiquid reserves are sold at one discount"],
    },
    Stress {
        id: "oracle_delay",
        asks: "Debt that should be liquidated and that the late price hides",
        ranges: &[("fall", ["0.05", "0.2", "0.4"]), ("passed_on", ["0", "0.3", "0.9"])],
        integer: &[],
        metric: |v| {
            let s: Scenario = read(&even_system()?)?;
            let one = Rat::one();
            // `left` is the part of the price that is left.
            let eligible = |a: &&crate::cascade::Account, left: &Rat| {
                let worth =
                    |(k, c): (&String, &crate::cascade::Collateral)| &c.quantity * &s.assets[k].price * &c.threshold * if k == "stable" { &one } else { left };
                Some(a.collateral.iter().map(worth).sum::<Rat>() < a.debt)
            };
            let (market, seen) = (Rat::one() - &v["fall"], Rat::one() - &v["fall"] * &v["passed_on"]);
            let accounts: Vec<(&str, &crate::cascade::Account)> = s.accounts.iter().map(|a| (a.id.as_str(), a)).collect();
            let hidden = delay_effect(&accounts, eligible, &seen, &market).hidden;
            Ok(Measure::Exact(s.accounts.iter().filter(|a| hidden.contains(&a.id)).map(|a| &a.debt).sum()))
        },
        assumptions: &["one moment in time", "`passed_on` is the part of the fall that the feed has shown"],
    },
    Stress {
        id: "borrowing_rate",
        asks: "Debt that becomes eligible through interest alone",
        ranges: &[("days", ["1", "14", "60"]), ("yearly_rate", ["0.03", "0.2", "1.5"])],
        integer: &[],
        metric: |v| {
            let growth = Rat::one() + (&v["yearly_rate"] * &v["days"]).div(&Rat::int(365))?;
            let mut s: Scenario = read(&even_system()?)?;
            for a in &mut s.accounts {
                a.debt = &a.debt * &growth;
            }
            s.liquidations_paused = true;
            Ok(Measure::Exact(s.run()?.debt.eligible_at_shock))
        },
        assumptions: &["simple interest at one rate", "prices do not move", "nobody repays"],
    },
    Stress {
        id: "shared_protocol",
        asks: "Payments missed among lenders after one pool loses money",
        ranges: &[("pool_loss", ["0.02", "0.2", "0.6"])],
        integer: &[],
        metric: |v| Ok(lenders(&v["pool_loss"])?.map_or(Measure::None, |m| Measure::Exact(m.unpaid))),
        assumptions: &["six lenders, fixed debts", "one clearing date and no default costs"],
    },
    Stress {
        id: "provider_failure",
        asks: "Debt left without backing when feed upstreams stop during a fall",
        ranges: &[("failed_upstreams", ["0", "1", "2"]), ("fall", ["0.1", "0.25", "0.4"])],
        integer: &["failed_upstreams"],
        metric: |v| {
            let quarter = v["fall"].div(&Rat::int(4))?;
            let mut s = base_with(Some(&v["fall"]), Some(&quarter), &part(3, 10))?;
            let failed = &v["failed_upstreams"];
            for (feed, stops_at) in [("ether-feed", 1), ("receipt-feed", 1), ("stable-feed", 2)] {
                s.oracles.insert(feed.into(), if *failed >= Rat::int(stops_at) { Oracle::Frozen } else { Oracle::Live });
            }
            Ok(uncovered(s.run()?))
        },
        assumptions: &["a failed feed keeps its last price", "two crypto feeds share one upstream", "the stablecoin falls a quarter as far"],
    },
    Stress {
        id: "concentration",
        asks: "Debt left without backing as one borrower holds more of the collateral",
        ranges: &[("fall", ["0.05", "0.15", "0.3"]), ("largest", ["0.05", "0.25", "0.6"])],
        integer: &[],
        metric: |v| Ok(uncovered(stressed(read(&system(&v["largest"])?)?, Some(&v["fall"]), None, &part(3, 10)).run()?)),
        assumptions: &["total collateral and total bids stay the same"],
    },
];

/// One parameter alone.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Single {
    /// Its name.
    pub parameter: String,
    /// The metric with the lowest value.
    pub at_low: Option<Rat>,
    /// The metric with the highest value.
    pub at_high: Option<Rat>,
    /// The difference without its sign.
    pub swing: Option<Rat>,
}
/// Every combination of lowest and highest values.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Corners {
    /// Combinations.
    pub evaluated: usize,
    /// Combinations without a number.
    pub undefined: usize,
    /// The least number.
    pub lowest: Option<Rat>,
    /// The greatest number.
    pub highest: Option<Rat>,
}
/// What drives a metric.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Sensitivity {
    /// With every parameter at its base value.
    pub base: Option<Rat>,
    /// The strongest first. A swing that is not known comes before all others.
    pub single: Vec<Single>,
    /// All corners.
    pub corners: Corners,
    /// What a reader should know.
    pub caution: &'static str,
}
/// Sensitivity of an exact metric, one parameter at a time and in every corner.
/// Each range is the lowest, the base and the highest value.
///
/// # Errors
/// Without a parameter, with more than ten, when a range is not in order, or when the metric refuses.
pub fn sensitivity<K: Ord + Clone + AsRef<str>>(
    metric: impl Fn(&BTreeMap<K, Rat>) -> Result<Option<Rat>>,
    ranges: &BTreeMap<K, [Rat; 3]>,
) -> Result<Sensitivity> {
    need((1..=10).contains(&ranges.len()), "one_to_ten_parameters")?;
    if let Some((k, _)) = ranges.iter().find(|(_, [a, b, c])| b < a || c < b) {
        return Err(Error::usage("range_not_ordered").with(k.as_ref()));
    }
    let base: BTreeMap<K, Rat> = ranges.iter().map(|(k, r)| (k.clone(), r[1].clone())).collect();
    let with = |k: &K, x: &Rat| {
        let mut v = base.clone();
        v.insert(k.clone(), x.clone());
        metric(&v)
    };
    let mut single = vec![];
    for (k, [low, _, high]) in ranges {
        let (at_low, at_high) = (with(k, low)?, with(k, high)?);
        let swing = at_low.as_ref().zip(at_high.as_ref()).map(|(a, b)| (b - a).abs());
        single.push(Single { parameter: k.as_ref().into(), at_low, at_high, swing });
    }
    single.sort_by(|a, b| {
        let by_swing = match (&a.swing, &b.swing) {
            (Some(x), Some(y)) => y.cmp(x),
            (x, y) => x.is_some().cmp(&y.is_some()),
        };
        by_swing.then_with(|| compare(&a.parameter, &b.parameter))
    });
    let evaluated = 1usize << ranges.len();
    let corners = (0..evaluated).map(|m| metric(&ranges.iter().enumerate().map(|(i, (k, r))| (k.clone(), r[(m >> i & 1) * 2].clone())).collect()));
    let known: Vec<Rat> = corners.collect::<Result<Vec<_>>>()?.into_iter().flatten().collect();
    let corners = Corners { evaluated, undefined: evaluated - known.len(), lowest: known.iter().min().cloned(), highest: known.iter().max().cloned() };
    Ok(Sensitivity { base: metric(&base)?, single, corners, caution: "Corners bound the metric only where it is monotone in every parameter." })
}

/// One point of a grid.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Cell {
    /// Its parameters.
    pub at: Values,
    /// The metric.
    pub value: Option<Rat>,
    /// Whether this is the upper end of a range.
    pub only_a_range: bool,
}
type Parsed = BTreeMap<&'static str, [Rat; 3]>;
fn parsed(ranges: &[Range]) -> Result<Parsed> {
    ranges.iter().map(|(k, [a, b, c])| Ok((*k, [Rat::parse(a)?, Rat::parse(b)?, Rat::parse(c)?]))).collect()
}
/// The metric on an even grid between low and high. It finds extremes inside a range, which corners miss.
fn grid(stress: &Stress, ranges: &Parsed, points: i64) -> Result<Vec<Cell>> {
    let mut cells = vec![Values::new()];
    for (k, [low, _, high]) in ranges {
        let steps = if stress.integer.contains(k) { i64::try_from((high - low).round(Rounding::Floor)).unwrap_or(0) } else { points - 1 };
        let step = (high - low).div(&Rat::int(steps))?;
        let axis: Vec<Rat> = (0..=steps).map(|i| low + &step * Rat::int(i)).collect();
        cells = cells.into_iter().flat_map(|c| axis.iter().map(move |x| c.clone().into_iter().chain([(*k, x.clone())]).collect())).collect();
    }
    cells
        .into_iter()
        .map(|at: Values| {
            let m = (stress.metric)(&at)?;
            Ok(Cell { only_a_range: matches!(m, Measure::AtMost(_)), value: m.upper(), at })
        })
        .collect()
}
/// One stress with its range, what drives it, and what is not known.
///
/// # Errors
/// For an unknown stress, and with fewer than two or more than nine points on an axis.
pub fn assess_stress(id: &str, points: i64) -> Result<Value> {
    let x = STRESSES.iter().find(|s| s.id == id).ok_or_else(|| Error::usage("unknown_stress").with(id))?;
    need((2..=9).contains(&points), "two_to_nine_points")?;
    let ranges = parsed(x.ranges)?;
    let s = sensitivity(|v| Ok((x.metric)(v)?.upper()), &ranges)?;
    let cells = grid(x, &ranges, points)?;
    let known: Vec<(&Rat, &Cell)> = cells.iter().filter_map(|c| Some((c.value.as_ref()?, c))).collect();
    // The first of equal points counts.
    let least = known.iter().min_by(|a, b| a.0.cmp(b.0));
    let most = known.iter().rev().max_by(|a, b| a.0.cmp(b.0));
    let inner = |c: Option<&(&Rat, &Cell)>| c.is_some_and(|(_, c)| c.at.iter().any(|(k, v)| ranges[k][0] != *v && ranges[k][2] != *v));
    let outside = match (least, most, &s.corners.lowest, &s.corners.highest) {
        (Some(least), Some(most), Some(low), Some(high)) => high < most.0 || least.0 < low,
        _ => false,
    };
    let ranges: Map<String, Value> = x.ranges.iter().map(|(k, r)| ((*k).into(), json!(r))).collect();
    Ok(json!({
        "schema": "dsi-stress/1", "stress": id, "evidence_class": "hypothesis", "asks": x.asks,
        "unit": if id == "stablecoin_run" { "units of backing for each coin" } else { "quote currency" },
        "input_digest": digest(&json!({ "id": id, "ranges": ranges, "points": points, "system": even_system()? }))?,
        "base": s.base, "ranges": ranges,
        "range": {
            "lowest": write(&least.map(|c| c.1))?, "highest": write(&most.map(|c| c.1))?, "evaluated": cells.len(),
            "without_number": cells.len() - known.len(), "upper_end_of_a_range": cells.iter().filter(|c| c.only_a_range).count(),
        },
        "strongest": s.single.first().map(|x| &x.parameter), "single": write(&s.single)?,
        "corners_missed_an_extreme": outside && (inner(most) || inner(least)),
        "uncertainty": {
            "probability": null, "reason": "Synthetic system and chosen ranges. How likely any point is was not estimated.",
            "not_covered": ["values between the evaluated points", "behaviour outside the ranges", "parameters that are not listed"],
        },
        "assumptions": x.assumptions,
    }))
}

/// One shock followed through the system: price, liquidations, pool loss, missed payments.
///
/// # Errors
/// When the pool has no size or the shock is not a fraction.
pub fn transmission(fall: &Rat, depth_lost: &Rat, pool: &Rat) -> Result<Value> {
    need(pool.is_positive(), "pool_size_required")?;
    let r = base_with(Some(fall), None, depth_lost)?.run()?;
    let through = |short: &Rat| -> Result<Value> {
        let loss = short.div(pool)?.min(Rat::one());
        let m = lenders(&loss)?;
        let m = m.as_ref();
        Ok(
            json!({ "pool_loss": loss, "missed_payments": m.map(|m| &m.unpaid), "caused_by_others": m.map(|m| &m.by_contagion), "defaults": m.map(|m| &m.defaults) }),
        )
    };
    let (low, high) = r.shortfall.ends();
    let assumptions: Vec<&str> = ASSUMPTIONS.into_iter().chain(["the pool's loss falls on lenders by share", "no default costs"]).collect();
    Ok(json!({
        "schema": "dsi-transmission/1", "evidence_class": "hypothesis", "probability": null, "eligible_debt": r.debt.eligible_at_any_time, "repaid": r.debt.repaid,
        "shortfall": { "lower": low, "upper": high }, "lower": through(low)?, "upper": through(high)?, "assumptions": assumptions,
    }))
}
