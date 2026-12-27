//! A lock-and-mint bridge as a ledger of messages. See the method `bridge-ledger`.
//!
//! - lock on the source, mint on the destination: one message
//! - burn on the destination, release on the source: one message
//!
//! Tokens on the destination are worth what is locked behind them, and a lock
//! that is not final yet can still disappear.
use super::need;
use crate::{Result, U256, text};
use dsi_replay::canonical::compare;
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// One side of a message.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    /// Tokens stop on the source.
    Lock,
    /// Claims appear on the destination.
    Mint,
    /// Claims disappear on the destination.
    Burn,
    /// Tokens leave on the source.
    Release,
}
impl Kind {
    const fn opens(self) -> bool {
        matches!(self, Self::Lock | Self::Burn)
    }
    const fn other_side(self) -> Self {
        match self {
            Self::Lock => Self::Mint,
            Self::Mint => Self::Lock,
            Self::Burn => Self::Release,
            Self::Release => Self::Burn,
        }
    }
}
/// One observed event.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Event {
    /// Which side of the message.
    pub kind: Kind,
    /// The message that ties two events together.
    pub message_id: String,
    /// Raw token units.
    pub amount: U256,
    /// Whether its block is final.
    #[serde(rename = "final")]
    pub is_final: bool,
}
/// Something that a sound bridge does not show.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Fault {
    /// `message_with_two_amounts`, `mint_without_lock`, `release_without_burn` or `amounts_differ`.
    pub fault: &'static str,
    /// The side with two amounts.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub kind: Option<Kind>,
    /// The message.
    pub message_id: String,
}
/// What a tape of messages adds up to. Without faults, `locked = claims + in_flight + owed`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Ledger {
    /// `consistent` or `faulty`.
    pub state: &'static str,
    /// Locked and not released.
    #[serde(serialize_with = "text")]
    pub locked: BigInt,
    /// Minted and not burned.
    #[serde(serialize_with = "text")]
    pub claims: BigInt,
    /// Locked, and not minted yet.
    #[serde(serialize_with = "text")]
    pub in_flight: BigInt,
    /// Burned, and not released yet.
    #[serde(serialize_with = "text")]
    pub owed: BigInt,
    /// Paid out on the second side without cover on the first.
    #[serde(serialize_with = "text")]
    pub unbacked: BigInt,
    /// Paid out while the first side was not final.
    #[serde(serialize_with = "text")]
    pub paid_out_before_final: BigInt,
    /// Whether what is locked covers claims, messages on their way and debts.
    pub covered: bool,
    /// The faults, sorted.
    pub faults: Vec<Fault>,
}

/// Adds up events in any order. The same event twice counts once. Two amounts
/// for one message are a fault: what is locked or burned then counts with the
/// smallest, and what is minted or released with the largest, so the order of
/// arrival cannot matter.
///
/// # Errors
/// When an event has no message or no amount.
pub fn reconcile(events: &[Event]) -> Result<Ledger> {
    struct Side {
        amount: U256,
        is_final: bool,
        disputed: bool,
    }
    let mut by: BTreeMap<(Kind, &str), Side> = BTreeMap::new();
    for e in events {
        need(!e.message_id.is_empty() && !e.amount.is_zero(), "bad_bridge_event")?;
        let side = by.entry((e.kind, &e.message_id)).or_insert(Side { amount: e.amount, is_final: false, disputed: false });
        if side.amount != e.amount {
            side.disputed = true;
            side.amount = if e.kind.opens() { side.amount.min(e.amount) } else { side.amount.max(e.amount) };
        }
        side.is_final |= e.is_final;
    }
    let zero = || BigInt::from(0);
    let (mut faults, mut sum) = (vec![], [zero(), zero(), zero(), zero()]);
    let (mut in_flight, mut owed, mut early, mut unbacked) = (zero(), zero(), zero(), zero());
    for ((kind, id), x) in &by {
        sum[*kind as usize] += x.amount.big();
        let mut fault = |fault, kind| faults.push(Fault { fault, kind, message_id: (*id).into() });
        if x.disputed {
            fault("message_with_two_amounts", Some(*kind));
        }
        let other = by.get(&(kind.other_side(), *id));
        match (kind.opens(), other) {
            (true, None) => *(if *kind == Kind::Lock { &mut in_flight } else { &mut owed }) += x.amount.big(),
            // An amount in doubt is not final.
            (true, Some(second)) if !x.is_final || x.disputed => early += second.amount.big(),
            (false, None) => {
                fault(if *kind == Kind::Mint { "mint_without_lock" } else { "release_without_burn" }, None);
                unbacked += x.amount.big();
            }
            (false, Some(first)) if first.amount != x.amount => {
                fault("amounts_differ", None);
                unbacked += x.amount.minus_or_zero(first.amount).big();
            }
            _ => {}
        }
    }
    let [lock, mint, burn, release] = sum;
    let (locked, claims) = (lock - release, mint - burn);
    faults.sort_by(|a, b| compare(a.fault, b.fault).then_with(|| compare(&a.message_id, &b.message_id)).then_with(|| name(a.kind).cmp(name(b.kind))));
    Ok(Ledger {
        state: if faults.is_empty() { "consistent" } else { "faulty" },
        covered: locked >= &claims + &in_flight + &owed,
        locked,
        claims,
        in_flight,
        owed,
        unbacked,
        paid_out_before_final: early,
        faults,
    })
}
const fn name(k: Option<Kind>) -> &'static str {
    match k {
        None => "",
        Some(Kind::Lock) => "lock",
        Some(Kind::Mint) => "mint",
        Some(Kind::Burn) => "burn",
        Some(Kind::Release) => "release",
    }
}
