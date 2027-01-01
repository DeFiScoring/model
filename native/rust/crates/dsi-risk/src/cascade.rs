//! Liquidation cascade in exact arithmetic. It keeps apart three quantities
//! that are often merged: debt that is eligible, debt that was repaid, and debt
//! left without backing.
//!
//! In each round every account is valued at oracle prices. Each eligible
//! account, worst first, offers up to `close_factor` of its debt. A liquidator
//! takes only the part that sells at break-even or better, that is, into bids
//! at or above oracle / (1 + bonus). Bids are one shared pool, used once and
//! never refilled. Live oracles then move to the best remaining bid.
//!
//! This is a scenario under stated assumptions. It carries no probability.
use crate::liquidity::{Level, book, proceeds, take_bids};
use crate::{Error, Result, need, one_or_less, read, write};
use dsi_replay::canonical::{compare, digest};
use dsi_replay::rational::Rat;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashSet};

/// Whether a price feed still moves.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Oracle {
    /// It follows the market.
    Live,
    /// It keeps the price from before the shock.
    Frozen,
}
/// One asset before the shock.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Asset {
    /// Market price.
    pub price: Rat,
    /// The feed that prices it.
    pub oracle: String,
    /// Recorded bids.
    pub bids: Vec<Level>,
}
/// Collateral of one asset.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Collateral {
    /// Units.
    pub quantity: Rat,
    /// The part of its value that counts.
    pub threshold: Rat,
}
/// One borrower.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Account {
    /// Its name.
    pub id: String,
    /// By asset.
    pub collateral: BTreeMap<String, Collateral>,
    /// In the quote currency.
    pub debt: Rat,
}
/// What happens at the start.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Shock {
    /// The fraction that each asset loses.
    pub prices: BTreeMap<String, Rat>,
    /// The fraction of all bids that disappears.
    pub depth_lost: Rat,
}
/// Everything that a cascade depends on.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    /// By name.
    pub assets: BTreeMap<String, Asset>,
    /// By name of the feed.
    pub oracles: BTreeMap<String, Oracle>,
    /// The borrowers.
    pub accounts: Vec<Account>,
    /// What happens at the start.
    pub shock: Shock,
    /// The part of a debt that one liquidation can repay.
    pub close_factor: Rat,
    /// What a liquidator earns.
    pub bonus: Rat,
    /// Whether nobody can be liquidated.
    pub liquidations_paused: bool,
    /// Limit of the calculation.
    pub max_rounds: u64,
    /// A smaller repayment closes the whole debt.
    pub min_repay: Rat,
}

/// Maximum rounds admitted by either liquidation cascade.
pub const MAX_ROUNDS: u32 = 1_000;

/// One round.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Round {
    /// Its number, from 1.
    pub round: u64,
    /// Accounts that could be liquidated at its start.
    pub eligible_accounts: usize,
    /// Debt repaid in it.
    pub repaid: Rat,
}
/// Debt in the quote currency.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Debt {
    /// Before the shock.
    pub at_start: Rat,
    /// Of accounts that the shock makes eligible.
    pub eligible_at_shock: Rat,
    /// Of accounts that were eligible at some time.
    pub eligible_at_any_time: Rat,
    /// By liquidators.
    pub repaid: Rat,
    /// Eligible at the end.
    pub still_eligible: Rat,
    /// All debt at the end.
    pub remaining: Rat,
}
/// Borrowers that the shortfall does not count.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct LeftOut {
    /// How many.
    pub accounts: usize,
    /// Their debt.
    pub debt: Rat,
}
/// Debt left without backing. What is left has no single value. At best every
/// unit is worth the best remaining bid. At worst it must be sold into the
/// remaining bids, by every borrower who may have to sell, in the worst order.
/// That is a borrower past the limit at the feed price or at the market price,
/// which a late feed hides, and one whose collateral would not repay the debt
/// even if nobody else sold. The others are in `left_out`: each of them could
/// repay alone, and nothing is said about all of them selling at once.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(untagged)]
pub enum Shortfall {
    /// Both ends agree.
    Exact {
        /// The shortfall.
        value: Rat,
        /// Why it is one number.
        basis: &'static str,
        /// Not counted.
        left_out: LeftOut,
    },
    /// Only a range is known.
    Range {
        /// Always `None`.
        value: Option<Rat>,
        /// `not_converged`, `bids_too_thin`, or `no_bid:` and the assets.
        reason: String,
        /// The range.
        bounds: Range,
        /// Not counted.
        left_out: LeftOut,
    },
}
/// Both ends of a range.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Range {
    /// At least.
    pub lower: Rat,
    /// At most.
    pub upper: Rat,
}
impl Shortfall {
    /// The one number, if there is one.
    #[must_use]
    pub const fn value(&self) -> Option<&Rat> {
        match self {
            Self::Exact { value, .. } => Some(value),
            Self::Range { .. } => None,
        }
    }
    /// The borrowers that it does not count.
    #[must_use]
    pub const fn left_out(&self) -> &LeftOut {
        match self {
            Self::Exact { left_out, .. } | Self::Range { left_out, .. } => left_out,
        }
    }
    /// The lowest and the highest shortfall.
    #[must_use]
    pub const fn ends(&self) -> (&Rat, &Rat) {
        match self {
            Self::Exact { value, .. } => (value, value),
            Self::Range { bounds, .. } => (&bounds.lower, &bounds.upper),
        }
    }
}
/// Accounts that are eligible at the end and that nobody liquidates.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Stuck {
    /// Sorted.
    pub accounts: Vec<String>,
    /// What all their collateral would give at once.
    pub joint_sale_proceeds: Rat,
    /// The debt that this would leave.
    pub joint_sale_shortfall: Rat,
}
/// One asset at the end.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct AssetEnd {
    /// `None` when no bid is left.
    pub best_bid: Option<Rat>,
    /// Market price.
    pub last_price: Rat,
    /// Price of the feed.
    pub oracle_price: Rat,
    /// Units that liquidators sold.
    pub sold: Rat,
    /// Units that are still bid for.
    pub depth_left: Rat,
}
/// One account at the end.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct AccountEnd {
    /// Its name.
    pub id: String,
    /// Whether it could be liquidated at some time.
    pub eligible_at_any_time: bool,
    /// Debt that liquidators repaid.
    pub repaid: Rat,
    /// Debt that is left.
    pub debt: Rat,
}
/// The result.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Outcome {
    /// `settled` or `not_converged`.
    pub state: &'static str,
    /// Every round.
    pub rounds: Vec<Round>,
    /// What happened to the debt.
    pub debt: Debt,
    /// Debt left without backing.
    pub shortfall: Shortfall,
    /// What nobody liquidates.
    pub stuck: Stuck,
    /// By name.
    pub assets: BTreeMap<String, AssetEnd>,
    /// In the order of the input.
    pub accounts: Vec<AccountEnd>,
}
/// What every result rests on.
pub const ASSUMPTIONS: [&str; 4] = [
    "bids are not refilled",
    "liquidators sell at break-even or better and hold no inventory",
    "no new collateral, repayment or borrowing",
    "liquidated collateral is sold in the same asset's recorded bids",
];

struct Market {
    market: Rat,
    oracle: Rat,
    live: bool,
    bids: Vec<Level>,
    sold: Rat,
}
struct Held {
    asset: usize,
    quantity: Rat,
    threshold: Rat,
}
struct Borrower<'a> {
    id: &'a str,
    debt: Rat,
    repaid: Rat,
    was_eligible: bool,
    held: Vec<Held>,
}
impl Borrower<'_> {
    fn sum(&self, f: impl Fn(&Held) -> Rat) -> Rat {
        self.held.iter().map(f).sum()
    }
    fn adjusted(&self, assets: &[Market]) -> Rat {
        self.sum(|h| &h.quantity * &assets[h.asset].oracle * &h.threshold)
    }
    fn eligible(&self, assets: &[Market]) -> bool {
        self.debt.is_positive() && self.adjusted(assets) < self.debt
    }
}
fn above(x: &Rat, y: &Rat) -> Rat {
    (x - y).max(Rat::zero())
}

impl Scenario {
    fn markets(&self) -> Result<Vec<Market>> {
        need(self.shock.prices.keys().all(|a| self.assets.contains_key(a)), "shock_on_unknown_asset")?;
        need(self.shock.prices.values().chain([&self.shock.depth_lost, &self.close_factor]).all(one_or_less), "fraction_between_0_and_1")?;
        let thin = Rat::one() - &self.shock.depth_lost;
        let one = |(id, a): (&String, &Asset)| {
            need(a.price.is_positive(), "price")?;
            need(a.bids.iter().all(|l| !l.price.is_negative() && !l.size.is_negative()), "bids")?;
            let left = Rat::one() - self.shock.prices.get(id).unwrap_or(&Rat::zero());
            let mode = self.oracles.get(&a.oracle).ok_or_else(|| Error::usage("oracle_mode").with(a.oracle.clone()))?;
            let bids: Vec<Level> = a.bids.iter().map(|l| Level { price: &l.price * &left, size: &l.size * &thin }).filter(|l| l.price.is_positive()).collect();
            let (market, live) = (&a.price * &left, *mode == Oracle::Live);
            Ok(Market { oracle: if live { market.clone() } else { a.price.clone() }, market, live, bids: book(&bids), sold: Rat::zero() })
        };
        self.assets.iter().map(one).collect()
    }
    fn borrowers(&self) -> Result<Vec<Borrower<'_>>> {
        let at: BTreeMap<&str, usize> = self.assets.keys().enumerate().map(|(i, k)| (k.as_str(), i)).collect();
        let mut seen = HashSet::new();
        let one = |a: &Account| {
            need(!a.debt.is_negative(), "debt")?;
            let held = a.collateral.iter().map(|(k, c)| {
                let asset = *at.get(k.as_str()).ok_or_else(|| Error::usage("unknown_collateral").with(k.clone()))?;
                need(!c.quantity.is_negative(), "quantity")?;
                need(one_or_less(&c.threshold), "fraction_between_0_and_1")?;
                Ok(Held { asset, quantity: c.quantity.clone(), threshold: c.threshold.clone() })
            });
            held.collect::<Result<Vec<_>>>()
        };
        self.accounts
            .iter()
            .map(|a| {
                need(seen.insert(&a.id), "duplicate_account")?;
                Ok(Borrower { id: &a.id, debt: a.debt.clone(), repaid: Rat::zero(), was_eligible: false, held: one(a)? })
            })
            .collect()
    }
    /// One round of liquidations. It gives the debt that was repaid.
    fn liquidate(&self, assets: &mut [Market], accounts: &mut [Borrower], now: &[usize]) -> Result<Rat> {
        let names: Vec<&String> = self.assets.keys().collect();
        let margin = Rat::one() + &self.bonus;
        let mut order: Vec<(Rat, usize)> = now.iter().map(|i| Ok((accounts[*i].adjusted(assets).div(&accounts[*i].debt)?, *i))).collect::<Result<_>>()?;
        order.sort_by(|(x, i), (y, j)| x.cmp(y).then_with(|| compare(accounts[*i].id, accounts[*j].id)));
        let mut paid = Rat::zero();
        for (_, i) in order {
            let a = &mut accounts[i];
            let mut budget = &a.debt * &self.close_factor;
            if budget < self.min_repay {
                budget = a.debt.clone(); // close what is left once it is small
            }
            let mut held: Vec<(Rat, usize)> = a.held.iter().enumerate().map(|(n, h)| (&h.quantity * &assets[h.asset].oracle, n)).collect();
            held.sort_by(|(x, i), (y, j)| y.cmp(x).then_with(|| compare(names[a.held[*i].asset], names[a.held[*j].asset])));
            for (_, n) in held {
                let h = &mut a.held[n];
                let m = &mut assets[h.asset];
                if !budget.is_positive() || !h.quantity.is_positive() || !m.oracle.is_positive() {
                    continue;
                }
                let each = m.oracle.div(&margin)?;
                if m.bids.first().is_none_or(|b| b.price < each) {
                    continue;
                }
                let t = take_bids(&m.bids, &h.quantity.clone().min(budget.div(&each)?), &each);
                let pay = &t.filled * &each;
                m.bids = t.rest;
                m.sold = &m.sold + &t.filled;
                h.quantity = &h.quantity - &t.filled;
                a.debt = &a.debt - &pay;
                a.repaid = &a.repaid + &pay;
                budget = budget - &pay;
                paid = paid + pay;
            }
        }
        Ok(paid)
    }
    /// Runs the cascade.
    ///
    /// # Errors
    /// When the scenario contradicts itself or requests more than [`MAX_ROUNDS`] rounds.
    pub fn run(&self) -> Result<Outcome> {
        need((1..=u64::from(MAX_ROUNDS)).contains(&self.max_rounds), "max_rounds_required")?;
        need(!self.bonus.is_negative() && self.min_repay.is_positive() && self.close_factor.is_positive(), "bonus_dust_or_close_factor")?;
        let (mut assets, mut accounts) = (self.markets()?, self.borrowers()?);
        let at_start: Rat = accounts.iter().map(|a| &a.debt).sum();
        let (mut rounds, mut settled, mut eligible_at_shock) = (vec![], false, Rat::zero());
        for round in 1..=self.max_rounds {
            let now: Vec<usize> = (0..accounts.len()).filter(|i| accounts[*i].eligible(&assets)).collect();
            for i in &now {
                accounts[*i].was_eligible = true;
            }
            if round == 1 {
                eligible_at_shock = now.iter().map(|i| &accounts[*i].debt).sum();
            }
            let repaid = if self.liquidations_paused { Rat::zero() } else { self.liquidate(&mut assets, &mut accounts, &now)? };
            let mut moved = false;
            for m in assets.iter_mut().filter(|m| m.sold.is_positive()) {
                if let Some(best) = m.bids.first().filter(|b| b.price < m.market) {
                    m.market = best.price.clone();
                    if m.live {
                        m.oracle = m.market.clone();
                    }
                    moved = true;
                }
            }
            settled = repaid.is_zero() && !moved;
            rounds.push(Round { round, eligible_accounts: now.len(), repaid });
            if settled {
                break;
            }
        }
        for a in &mut accounts {
            a.was_eligible |= a.eligible(&assets);
        }
        let stuck: Vec<&Borrower> = accounts.iter().filter(|a| a.eligible(&assets)).collect();
        let still_eligible: Rat = stuck.iter().map(|a| &a.debt).sum();
        let repaid: Rat = accounts.iter().map(|a| &a.repaid).sum();
        let eligible_at_any_time = accounts.iter().filter(|a| a.was_eligible).map(|a| &a.debt + &a.repaid).sum();
        let remaining = &at_start - &repaid;
        let debt = Debt { at_start, eligible_at_shock, eligible_at_any_time, repaid, still_eligible, remaining };
        Ok(Outcome {
            state: if settled { "settled" } else { "not_converged" },
            rounds,
            shortfall: self.shortfall(settled, &assets, &accounts, &debt.remaining),
            stuck: joint_sale(&stuck, &assets, &debt.still_eligible),
            debt,
            assets: self
                .assets
                .keys()
                .zip(&assets)
                .map(|(k, m)| {
                    let best_bid = m.bids.first().map(|b| b.price.clone());
                    (
                        k.clone(),
                        AssetEnd {
                            best_bid,
                            last_price: m.market.clone(),
                            oracle_price: m.oracle.clone(),
                            sold: m.sold.clone(),
                            depth_left: m.bids.iter().map(|l| &l.size).sum(),
                        },
                    )
                })
                .collect(),
            accounts: accounts
                .iter()
                .map(|a| AccountEnd { id: a.id.into(), eligible_at_any_time: a.was_eligible, repaid: a.repaid.clone(), debt: a.debt.clone() })
                .collect(),
        })
    }
    fn shortfall(&self, settled: bool, assets: &[Market], accounts: &[Borrower], remaining: &Rat) -> Shortfall {
        if !settled {
            let bounds = Range { lower: Rat::zero(), upper: remaining.clone() };
            return Shortfall::Range { value: None, reason: "not_converged".into(), bounds, left_out: LeftOut { accounts: 0, debt: Rat::zero() } };
        }
        let owing: Vec<&Borrower> = accounts.iter().filter(|a| a.debt.is_positive()).collect();
        let without_bid = |h: &Held| h.quantity.is_positive() && assets[h.asset].bids.is_empty();
        let unmarked: BTreeSet<usize> = owing.iter().flat_map(|a| a.held.iter().filter(|h| without_bid(h)).map(|h| h.asset)).collect();
        let (mut gap, mut certain) = (Rat::zero(), Rat::zero());
        for a in &owing {
            let mark = a.sum(|h| assets[h.asset].bids.first().map_or(Rat::zero(), |b| &h.quantity * &b.price));
            let short = above(&a.debt, &mark);
            // A borrower who holds nothing without a bid has a known gap, whatever that asset is worth.
            if !a.held.iter().any(without_bid) {
                certain = certain + &short;
            }
            gap = gap + short;
        }
        let may_sell = |a: &Borrower| {
            let past = || a.sum(|h| &h.quantity * &assets[h.asset].market * &h.threshold) < a.debt;
            let stranded = || a.sum(|h| proceeds(&assets[h.asset].bids, &h.quantity)) < a.debt;
            a.eligible(assets) || past() || stranded()
        };
        let (sellers, out): (Vec<&Borrower>, Vec<&Borrower>) = owing.into_iter().partition(|a| may_sell(a));
        let left_out = LeftOut { accounts: out.len(), debt: out.iter().map(|a| &a.debt).sum() };
        let upper = forced_sale(&sellers, assets);
        if unmarked.is_empty() && gap == upper {
            return Shortfall::Exact { value: gap, basis: "the best remaining bid, which is deep enough for everybody who may have to sell", left_out };
        }
        let mut names: Vec<&str> = self.assets.keys().enumerate().filter(|(i, _)| unmarked.contains(i)).map(|(_, k)| k.as_str()).collect();
        names.sort_by(|a, b| compare(a, b));
        let reason = if names.is_empty() { "bids_too_thin".into() } else { format!("no_bid:{}", names.join(",")) };
        Shortfall::Range { value: None, reason, bounds: Range { lower: certain, upper }, left_out }
    }
}
fn totals(sellers: &[&Borrower], assets: &[Market]) -> Vec<Rat> {
    let mut total = vec![Rat::zero(); assets.len()];
    for h in sellers.iter().flat_map(|a| &a.held) {
        total[h.asset] = &total[h.asset] + &h.quantity;
    }
    total
}
fn joint_sale(stuck: &[&Borrower], assets: &[Market], debt: &Rat) -> Stuck {
    let sale: Rat = assets.iter().zip(totals(stuck, assets)).map(|(m, q)| proceeds(&m.bids, &q)).sum();
    let mut accounts: Vec<String> = stuck.iter().map(|a| a.id.into()).collect();
    accounts.sort_by(|a, b| compare(a, b));
    Stuck { accounts, joint_sale_shortfall: above(debt, &sale), joint_sale_proceeds: sale }
}
/// The most debt that can stay unpaid when these borrowers sell everything into
/// the remaining bids, in any order. Two limits hold for every order, and the
/// smaller one is given: every borrower gets only what the last seller gets, or
/// all debt less all proceeds, plus what each borrower could at most receive
/// beyond the own debt.
fn forced_sale(sellers: &[&Borrower], assets: &[Market]) -> Rat {
    let total = totals(sellers, assets);
    let sold: Vec<Rat> = assets.iter().zip(&total).map(|(m, q)| proceeds(&m.bids, q)).collect();
    let (mut last, mut wasted, mut debt) = (Rat::zero(), Rat::zero(), Rat::zero());
    for a in sellers {
        let as_last = a.sum(|h| &sold[h.asset] - proceeds(&assets[h.asset].bids, &(&total[h.asset] - &h.quantity)));
        let as_first = a.sum(|h| proceeds(&assets[h.asset].bids, &h.quantity));
        last = last + above(&a.debt, &as_last);
        wasted = wasted + above(&as_first, &a.debt);
        debt = debt + &a.debt;
    }
    last.min(debt - sold.iter().sum::<Rat>() + wasted)
}

/// Reads a scenario, runs it and gives its record, with the digest of the input.
///
/// # Errors
/// When the input is malformed or contradicts itself.
pub fn cascade(input: &Value) -> Result<Value> {
    let mut out = write(&read::<Scenario>(input)?.run()?)?;
    let head = json!({ "schema": "dsi-cascade/1", "evidence_class": "deterministic_calculation", "input_digest": digest(input)?, "assumptions": ASSUMPTIONS });
    if let (Value::Object(out), Value::Object(head)) = (&mut out, head) {
        out.extend(head);
    }
    Ok(out)
}
