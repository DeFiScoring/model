//! Scaled balances rebuilt from an event tape. The order comes from block,
//! transaction and log position, and never from arrival. A repeated event
//! counts once. The same identity with different content is refused.
use crate::release::aave;
use crate::u256::{Direction, RAY, U256, mul_div};
use dsi_replay::canonical::{canonical, compare, whole};
use dsi_replay::{Error, Result};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap};

/// What an event does to a scaled balance.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// More collateral.
    Supply,
    /// Less collateral.
    Withdraw,
    /// More debt.
    Borrow,
    /// Less debt.
    Repay,
}
impl Kind {
    fn side(self) -> &'static str {
        if matches!(self, Self::Supply | Self::Withdraw) { "collateral" } else { "debt" }
    }
    /// The direction that favours the protocol.
    fn directed(self) -> Direction {
        if matches!(self, Self::Supply | Self::Repay) { Direction::Floor } else { Direction::Ceil }
    }
}

/// One lending event.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Event {
    /// Network.
    pub chain: String,
    /// Block, transaction and log position.
    pub at: [i64; 3],
    /// Block hash.
    pub block_hash: String,
    /// What happened.
    pub kind: Kind,
    /// Account.
    pub account: String,
    /// Asset.
    pub asset: String,
    /// Token units.
    pub amount: U256,
    /// Index with 27 decimals at that moment.
    pub index: U256,
}
impl Event {
    /// Reads one event. An unknown field is refused, because it could change the meaning.
    ///
    /// # Errors
    /// On a kind, position, amount, index, name or field that is not allowed.
    pub fn from_json(e: &Value) -> Result<Self> {
        let place = format!("{}|{}|{}|{}", e["chain"], e["block_hash"], e["tx_index"], e["log_index"]);
        let bad = |code| Error::usage(code).with(&*place);
        let kind = match e["kind"].as_str() {
            Some("supply") => Kind::Supply,
            Some("withdraw") => Kind::Withdraw,
            Some("borrow") => Kind::Borrow,
            Some("repay") => Kind::Repay,
            _ => return Err(bad("unknown_event_kind")),
        };
        let ordinal = |k: &str| whole(&e[k]).filter(|n| *n >= 0).ok_or_else(|| bad("bad_ordinal"));
        let at = [ordinal("block")?, ordinal("tx_index")?, ordinal("log_index")?];
        let uint = |k: &str| U256::parse(e[k].as_str().unwrap_or_default()).map_err(|x| Error { detail: Some(place.clone()), ..x });
        let (amount, index) = (uint("amount")?, uint("index_ray")?);
        if index < RAY {
            return Err(bad("index_below_one"));
        }
        let word = |k: &str| e[k].as_str().filter(|s| !s.is_empty()).map(String::from).ok_or_else(|| bad("bad_name"));
        let (chain, block_hash, account, asset) = (word("chain")?, word("block_hash")?, word("account_id")?, word("asset")?);
        if e.as_object().is_none_or(|o| o.len() != 10) {
            return Err(bad("unknown_field"));
        }
        Ok(Self { chain, at, block_hash, kind, account, asset, amount, index })
    }
}

/// The balances after a tape.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Balances {
    /// Events that counted.
    pub applied: usize,
    /// Events that were there already.
    pub duplicates: usize,
    /// Account, side, asset and scaled balance, in the order of the first three.
    pub balances: Vec<(String, &'static str, String, U256)>,
}
impl Balances {
    /// The record of the legacy interface.
    #[must_use]
    pub fn to_value(&self) -> Value {
        let one = |(account, side, asset, scaled): &(String, &str, String, U256)| json!({"account_id": account, "side": side, "asset": asset, "scaled_balance": scaled.to_string()});
        json!({"applied": self.applied, "duplicates": self.duplicates, "balances": self.balances.iter().map(one).collect::<Vec<_>>()})
    }
}

/// Applies a tape under one release.
///
/// # Errors
/// On events that contradict each other, on two networks, and on a balance below zero.
pub fn scaled_balances(events: &[Event], release: &str) -> Result<Balances> {
    let p = aave(release)?;
    let bad = |code, e: &Event| Error::usage(code).with(format!("{}|{}|{}|{}", e.chain, e.block_hash, e.at[1], e.at[2]));
    let (mut unique, mut hashes): (BTreeMap<[i64; 3], &Event>, HashMap<i64, &str>) = Default::default();
    for e in events {
        if e.chain != events[0].chain {
            return Err(bad("mixed_chains", e));
        }
        if *hashes.entry(e.at[0]).or_insert(&e.block_hash) != e.block_hash {
            return Err(bad("two_hashes_at_height", e));
        }
        if *unique.entry(e.at).or_insert(e) != e {
            return Err(bad("conflicting_duplicate", e));
        }
    }
    let mut out: HashMap<(&str, &'static str, &str), U256> = HashMap::new();
    for e in unique.values() {
        let direction = if p.directed_changes { e.kind.directed() } else { Direction::HalfUp };
        let change = mul_div(e.amount, RAY, e.index, direction)?;
        let balance = out.entry((&e.account, e.kind.side(), &e.asset)).or_default();
        let more = matches!(e.kind, Kind::Supply | Kind::Borrow);
        *balance = if more { balance.plus(change)? } else { balance.minus(change).map_err(|_| bad("negative_scaled_balance", e))? };
    }
    let mut keyed = vec![];
    for ((account, side, asset), scaled) in out {
        keyed.push((canonical(&json!([account, side, asset]))?, (account.to_string(), side, asset.to_string(), scaled)));
    }
    keyed.sort_by(|a, b| compare(&a.0, &b.0));
    Ok(Balances { applied: unique.len(), duplicates: events.len() - unique.len(), balances: keyed.into_iter().map(|k| k.1).collect() })
}
