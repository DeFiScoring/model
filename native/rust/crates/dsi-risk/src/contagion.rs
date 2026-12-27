//! Clearing payments in a network of obligations (Eisenberg and Noe, 2001):
//! limited liability, proportional sharing, no default costs.
//!
//! [`Network::clear`] finds the greatest clearing vector exactly.
//! [`Network::bounds`] squeezes the answer between two sequences, and says so
//! when they have not met by the iteration limit.
use crate::{Error, Result, need, read, write};
use dsi_replay::canonical::digest;
use dsi_replay::rational::{Rat, Rounding};
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

/// Largest network. The solution needs a matrix with a row and a column for each node.
pub const MAX_NODES: usize = 512;

/// One debt.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Obligation {
    /// Its name. A debt that is listed twice is refused.
    pub id: String,
    /// Who owes.
    pub from: String,
    /// To whom.
    pub to: String,
    /// How much.
    pub amount: Rat,
}
/// Who owes what, and what each one has.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Network {
    /// Names.
    pub nodes: Vec<String>,
    /// Assets from outside of the network.
    pub assets: BTreeMap<String, Rat>,
    /// Debts.
    pub owes: Vec<Obligation>,
}
/// Somebody who cannot pay everything.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Defaulter {
    /// Who.
    pub node: String,
    /// What stays unpaid.
    pub unpaid: Rat,
    /// `own_position`, when payments in full would not have helped, or `contagion`.
    pub cause: &'static str,
    /// The round in which the default appears.
    pub wave: usize,
}
/// Payments that clear the network.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Clearing {
    /// Whether no other payments clear it. A closed ring without equity can support itself at any level.
    pub unique: bool,
    /// What each one pays.
    pub payments: BTreeMap<String, Rat>,
    /// What each one keeps.
    pub equity: BTreeMap<String, Rat>,
    /// In the order of the nodes.
    pub defaults: Vec<Defaulter>,
}
/// The clearing, or why there is none.
pub type Cleared = std::result::Result<Clearing, &'static str>;

struct Parsed {
    /// Outside assets.
    e: Vec<Rat>,
    /// Debts by debtor: creditor and amount.
    owes: Vec<Vec<(usize, Rat)>>,
    /// The same by creditor: debtor and the part of the payments that arrives here.
    gets: Vec<Vec<(usize, Rat)>>,
    due: Vec<Rat>,
}
impl Parsed {
    fn inflow(&self, p: &[Rat], j: usize) -> Rat {
        self.gets[j].iter().map(|(i, share)| share * &p[*i]).sum()
    }
    fn has(&self, p: &[Rat], i: usize) -> Rat {
        &self.e[i] + self.inflow(p, i)
    }
    /// Every solution gives the same equity (theorem 1), so two solutions can
    /// differ only inside a closed ring: nodes without equity that owe only each
    /// other. Nodes are removed until such a ring, or nothing, is left.
    fn unique(&self, p: &[Rat]) -> bool {
        let mut ring: BTreeSet<usize> = (0..p.len()).filter(|i| p[*i].is_positive() && self.has(p, *i) == p[*i]).collect();
        loop {
            let out: Vec<usize> = ring.iter().copied().filter(|i| self.owes[*i].iter().any(|(j, _)| !ring.contains(j))).collect();
            if out.is_empty() {
                return ring.is_empty();
            }
            for i in out {
                ring.remove(&i);
            }
        }
    }
}
/// Gauss-Jordan elimination over exact fractions. `None` when there is no single solution.
fn solve(mut m: Vec<Vec<Rat>>) -> Option<Vec<Rat>> {
    let n = m.len();
    for c in 0..n {
        let p = (c..n).find(|i| !m[*i][c].is_zero())?;
        m.swap(c, p);
        let d = m[c][c].clone();
        let pivot: Vec<Rat> = m[c].iter().map(|x| x.div(&d)).collect::<Result<_>>().ok()?;
        for (i, row) in m.iter_mut().enumerate() {
            if i == c || row[c].is_zero() {
                continue;
            }
            let f = row[c].clone();
            for (x, y) in row.iter_mut().zip(&pivot).skip(c) {
                if !y.is_zero() {
                    *x = &*x - &f * y;
                }
            }
        }
        m[c] = pivot;
    }
    m.into_iter().map(|mut r| r.pop()).collect()
}

/// When [`Network::bounds`] stops.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct Limits {
    /// Rounds.
    pub max_iterations: u64,
    /// The width that is good enough.
    pub tolerance: Rat,
    /// Decimals. Numbers are rounded outward to them.
    #[serde(default = "thirty")]
    pub digits: u32,
}
const fn thirty() -> u32 {
    30
}
/// A payment lies between these.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Between {
    /// At least.
    pub lower: Rat,
    /// At most.
    pub upper: Rat,
}
/// Bounds of the payments.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Bounds {
    /// `bounded` or `not_converged`.
    pub state: &'static str,
    /// Rounds that were needed.
    pub iterations: u64,
    /// The largest width.
    pub widest: Rat,
    /// By node.
    pub bounds: BTreeMap<String, Between>,
}

impl Network {
    fn parse(&self) -> Result<Parsed> {
        let n = self.nodes.len();
        need(n <= MAX_NODES, "too_many_nodes")?;
        let at: HashMap<&str, usize> = self.nodes.iter().enumerate().map(|(i, x)| (x.as_str(), i)).collect();
        need(at.len() == n, "duplicate_node")?;
        let mut e = vec![];
        for x in &self.nodes {
            let v = self.assets.get(x).ok_or_else(|| Error::usage("assets_unknown").with(x.clone()))?;
            need(!v.is_negative(), "negative_assets")?;
            e.push(v.clone());
        }
        let (mut debts, mut seen) = (vec![BTreeMap::new(); n], HashSet::new());
        for o in &self.owes {
            let (Some(&i), Some(&j)) = (at.get(o.from.as_str()), at.get(o.to.as_str())) else { return Err(Error::usage("bad_obligation")) };
            need(i != j && !o.amount.is_negative(), "bad_obligation")?;
            if !seen.insert(&o.id) {
                return Err(Error::usage("obligation_counted_twice").with(o.id.clone()));
            }
            let old = debts[i].entry(j).or_insert_with(Rat::zero);
            *old = &*old + &o.amount;
        }
        let owes: Vec<Vec<(usize, Rat)>> = debts.into_iter().map(|d| d.into_iter().filter(|(_, v)| v.is_positive()).collect()).collect();
        let due: Vec<Rat> = owes.iter().map(|d| d.iter().map(|(_, v)| v).sum()).collect();
        let mut gets = vec![vec![]; n];
        for (i, d) in owes.iter().enumerate() {
            for (j, v) in d {
                gets[*j].push((i, v.div(&due[i])?));
            }
        }
        Ok(Parsed { e, owes, gets, due })
    }
    /// The greatest payments that clear the network.
    ///
    /// # Errors
    /// When the network is malformed.
    pub fn clear(&self) -> Result<Cleared> {
        let g = self.parse()?;
        let n = self.nodes.len();
        let (mut p, mut wave) = (g.due.clone(), BTreeMap::new());
        for round in 1..=n + 1 {
            let before = wave.len();
            for i in 0..n {
                if g.has(&p, i) < g.due[i] {
                    wave.entry(i).or_insert(round);
                }
            }
            if wave.len() == before {
                return Ok(Ok(self.report(&g, &p, &wave)));
            }
            let known: Vec<usize> = wave.keys().copied().collect();
            let column: HashMap<usize, usize> = known.iter().enumerate().map(|(k, i)| (*i, k)).collect();
            let rows = known.iter().enumerate().map(|(k, i)| {
                let mut row = vec![Rat::zero(); known.len() + 1];
                row[k] = Rat::one();
                let mut fixed = g.e[*i].clone();
                for (j, share) in &g.gets[*i] {
                    match column.get(j) {
                        Some(c) => row[*c] = &row[*c] - share,
                        None => fixed = fixed + share * &g.due[*j],
                    }
                }
                row[known.len()] = fixed;
                row
            });
            let Some(x) = solve(rows.collect()) else { return Ok(Err("no_unique_solution")) };
            p.clone_from(&g.due);
            for (i, v) in known.into_iter().zip(x) {
                p[i] = v;
            }
        }
        Ok(Err("no_fixed_point_found"))
    }
    fn report(&self, g: &Parsed, p: &[Rat], wave: &BTreeMap<usize, usize>) -> Clearing {
        let by_name = |f: &dyn Fn(usize) -> Rat| self.nodes.iter().enumerate().map(|(i, x)| (x.clone(), f(i))).collect();
        let defaults = wave.iter().filter(|(i, _)| p[**i] < g.due[**i]).map(|(&i, &wave)| {
            // Payments in full would not have been enough either.
            let bare = g.has(&g.due, i) < g.due[i];
            Defaulter { node: self.nodes[i].clone(), unpaid: &g.due[i] - &p[i], cause: if bare { "own_position" } else { "contagion" }, wave }
        });
        Clearing { unique: g.unique(p), payments: by_name(&|i| p[i].clone()), equity: by_name(&|i| g.has(p, i) - &p[i]), defaults: defaults.collect() }
    }
    /// Steps down from full payment and up from nothing, rounded outward.
    ///
    /// # Errors
    /// When the network or the limits are malformed.
    pub fn bounds(&self, limits: &Limits) -> Result<Bounds> {
        need(limits.max_iterations >= 1, "max_iterations_required")?;
        need(limits.digits <= 1_000, "too_many_digits")?;
        let g = self.parse()?;
        let scale = BigInt::from(10).pow(limits.digits);
        let step = |p: &[Rat], mode: Rounding| -> Result<Vec<Rat>> {
            let one = |(i, due): (usize, &Rat)| {
                let x = due.clone().min(g.has(p, i)) * Rat::int(scale.clone());
                Ok(due.clone().min(Rat::new(x.round(mode), scale.clone())?))
            };
            g.due.iter().enumerate().map(one).collect()
        };
        let (mut high, mut low, mut n) = (g.due.clone(), vec![Rat::zero(); g.due.len()], 0);
        let widest = |high: &[Rat], low: &[Rat]| high.iter().zip(low).map(|(x, y)| x - y).fold(Rat::zero(), Rat::max);
        let mut wide = widest(&high, &low);
        while n < limits.max_iterations && limits.tolerance < wide {
            high = step(&high, Rounding::Ceil)?;
            low = step(&low, Rounding::Floor)?;
            n += 1;
            wide = widest(&high, &low);
        }
        let bounds = self.nodes.iter().zip(low.into_iter().zip(high)).map(|(x, (lower, upper))| (x.clone(), Between { lower, upper })).collect();
        Ok(Bounds { state: if limits.tolerance < wide { "not_converged" } else { "bounded" }, iterations: n, widest: wide, bounds })
    }
}
/// Reads a network and gives its record, with the digest of the input.
///
/// # Errors
/// When the input is malformed.
pub fn clear(input: &Value) -> Result<Value> {
    let c = match read::<Network>(input)?.clear()? {
        Ok(c) => c,
        Err(reason) => return Ok(json!({ "state": "abstained", "reason": reason })),
    };
    Ok(json!({
        "schema": "dsi-clearing/1", "evidence_class": "deterministic_calculation", "input_digest": digest(input)?, "state": "cleared",
        "unique": c.unique, "payments": write(&c.payments)?, "equity": write(&c.equity)?, "defaults": write(&c.defaults)?,
        "assumptions": ["no default costs", "creditors share in proportion to what they are owed", "one clearing date"],
    }))
}
