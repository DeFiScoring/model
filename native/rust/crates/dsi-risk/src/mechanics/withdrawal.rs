//! Leaving a pool of assets: fees of a vault, cash that is not there, and a
//! queue whose payment can be lower than what was asked.
use super::shares::Vault;
use super::{need, whole};
use crate::{Result, U256, text};
use dsi_finance::u256::{BPS, RAY, down, up};
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

/// A vault with fees on entry and exit, paid to somebody else. See the method `vault-fees`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FeeVault {
    vault: Vault,
    entry: U256,
    exit: U256,
    cash: U256,
}
/// One step with a fee.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct FeeStep {
    /// Assets that the caller pays or receives, with the fee taken into account.
    pub assets: U256,
    /// The fee.
    pub fee: U256,
    /// Shares that moved.
    pub shares: U256,
    /// The vault after it.
    pub next: Vault,
}
impl FeeVault {
    /// Fees are in basis points. `cash` is what the vault can pay today. The rest is lent out or locked.
    ///
    /// # Errors
    /// When a fee is above 100%, or there is more cash than assets.
    pub fn new(vault: Vault, entry_bps: U256, exit_bps: U256, cash: U256) -> Result<Self> {
        need(entry_bps <= BPS && exit_bps <= BPS, "bad_fee")?;
        need(cash <= vault.state().0, "cash_above_assets")?;
        Ok(Self { vault, entry: entry_bps, exit: exit_bps, cash })
    }
    /// Assets in. The fee is inside the amount.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn deposit(&self, assets: U256) -> Result<FeeStep> {
        let fee = on_total(assets, self.entry)?;
        let s = self.vault.deposit(assets.minus(fee)?)?;
        Ok(FeeStep { assets, fee, shares: s.shares, next: s.next })
    }
    /// Shares out. The fee comes on top.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn mint(&self, shares: U256) -> Result<FeeStep> {
        let s = self.vault.mint(shares)?;
        let fee = on_raw(s.assets, self.entry)?;
        Ok(FeeStep { assets: s.assets.plus(fee)?, fee, shares, next: s.next })
    }
    /// Assets out. The fee comes on top.
    ///
    /// # Errors
    /// When the vault does not hold as much, or cannot pay it today.
    pub fn withdraw(&self, assets: U256) -> Result<FeeStep> {
        let fee = on_raw(assets, self.exit)?;
        let all = assets.plus(fee)?;
        self.pays(all)?;
        let s = self.vault.withdraw(all)?;
        Ok(FeeStep { assets, fee, shares: s.shares, next: s.next })
    }
    /// Shares in. The fee is inside what they are worth.
    ///
    /// # Errors
    /// When there are not as many shares, or the vault cannot pay today.
    pub fn redeem(&self, shares: U256) -> Result<FeeStep> {
        let s = self.vault.redeem(shares)?;
        let fee = on_total(s.assets, self.exit)?;
        self.pays(s.assets)?;
        Ok(FeeStep { assets: s.assets.minus(fee)?, fee, shares, next: s.next })
    }
    fn pays(&self, all: U256) -> Result<()> {
        need(all <= self.cash, "not_enough_cash")
    }
}
fn on_raw(x: U256, bps: U256) -> Result<U256> {
    up(x, bps, BPS)
}
fn on_total(x: U256, bps: U256) -> Result<U256> {
    up(x, bps, bps.plus(BPS)?)
}

/// What one holder gets.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Paid {
    /// The holder.
    pub id: String,
    /// The amount.
    pub paid: U256,
}
/// Several holders ask at once.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct ShortCash {
    /// `covered` or `short`. The order matters only when it is short.
    pub state: &'static str,
    /// Everything that was asked for.
    #[serde(serialize_with = "text")]
    pub asked: BigInt,
    /// What stays unpaid.
    #[serde(serialize_with = "text")]
    pub unpaid: BigInt,
    /// First come, first served.
    pub by_order: Vec<Paid>,
    /// By share, rounded down.
    pub by_share: Vec<Paid>,
}
/// What each holder gets by order of asking, and what each would get by share.
///
/// # Errors
/// When a holder is listed twice.
pub fn short_cash(requests: &[(&str, U256)], cash: U256) -> Result<ShortCash> {
    need(requests.iter().map(|r| r.0).collect::<HashSet<_>>().len() == requests.len(), "request_listed_twice")?;
    let asked: BigInt = requests.iter().map(|r| r.1.big()).sum();
    let covered = asked <= cash.big();
    let mut left = cash;
    let by_order = requests.iter().map(|(id, amount)| {
        let paid = left.min(*amount);
        left = left.minus(paid)?;
        Ok(Paid { id: (*id).into(), paid })
    });
    let by_order = by_order.collect::<Result<_>>()?;
    let by_share = requests.iter().map(|(id, amount)| {
        let paid = if covered { *amount } else { whole(&(cash.big() * amount.big() / &asked))? };
        Ok(Paid { id: (*id).into(), paid })
    });
    let unpaid = if covered { BigInt::from(0) } else { &asked - cash.big() };
    Ok(ShortCash { state: if covered { "covered" } else { "short" }, unpaid, by_order, by_share: by_share.collect::<Result<_>>()?, asked })
}

/// One request in the queue of a staking receipt.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    /// Its place.
    pub id: u64,
    /// The amount that was asked for.
    pub amount: U256,
    /// The shares that were given.
    pub shares: U256,
    /// When it was made.
    pub at: i64,
}
/// A request that was paid.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Finalized {
    /// Its place.
    pub id: u64,
    /// The payment.
    pub paid: U256,
    /// What a loss took from it.
    pub lost: U256,
}
/// The queue after one round.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Queue {
    /// Requests that were paid.
    pub finalized: Vec<Finalized>,
    /// Requests that wait.
    pub waiting: Vec<u64>,
    /// `too_recent` or `budget`: why the next one waits.
    pub stopped: Option<&'static str>,
    /// Everything that was paid.
    pub locked: U256,
    /// Shares that are gone.
    pub shares_burned: U256,
    /// What is left of the budget.
    pub budget_left: U256,
}
/// Pays requests in the order of the queue. See the method `withdrawal-queue`.
/// The payment is the lower of the amount that was asked and the shares at
/// `max_rate` (1e27), so a loss that is reported while waiting is carried and a
/// gain is not received. The queue stops at the first request that the budget
/// or the time limit does not allow. Nobody is passed over.
///
/// # Errors
/// When the rate is zero, a request is empty, or the queue is not in order.
pub fn finalize(requests: &[Request], max_rate: U256, budget: U256, not_after: i64) -> Result<Queue> {
    need(!max_rate.is_zero(), "rate_required")?;
    need(requests.iter().all(|r| !r.amount.is_zero() && !r.shares.is_zero()), "bad_request")?;
    need(requests.windows(2).all(|w| w[0].id < w[1].id && w[0].at <= w[1].at), "queue_not_in_order")?;
    let mut out = Queue { finalized: vec![], waiting: vec![], stopped: None, locked: U256::ZERO, shares_burned: U256::ZERO, budget_left: budget };
    for r in requests {
        if r.at > not_after {
            out.stopped = Some("too_recent");
            break;
        }
        let paid = if down(r.amount, RAY, r.shares)? > max_rate { down(r.shares, max_rate, RAY)? } else { r.amount };
        if paid > out.budget_left {
            out.stopped = Some("budget");
            break;
        }
        out.budget_left = out.budget_left.minus(paid)?;
        out.locked = out.locked.plus(paid)?;
        out.shares_burned = out.shares_burned.plus(r.shares)?;
        out.finalized.push(Finalized { id: r.id, paid, lost: r.amount.minus(paid)? });
    }
    out.waiting = requests[out.finalized.len()..].iter().map(|r| r.id).collect();
    Ok(out)
}
