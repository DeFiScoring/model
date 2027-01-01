//! Positions of one owner in several markets, with what nobody could read: `dsi-finance`.
use super::{Context, Outcome, input};
use dsi_finance::observed::{self, CometAsset, CometReadings, MorphoReadings, Portfolio, Position, Reading, Verdict};
use dsi_finance::u256::U256;
use dsi_replay::{Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

/// Either a value with its block, or the reason why there is none.
#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "snake_case")]
enum Read {
    Value {
        value: U256,
        block: u64,
        /// Seconds. `null` for what is no price.
        #[serde(deserialize_with = "Option::deserialize")]
        updated_at: Option<u64>,
    },
    Failed(String),
}
impl From<Read> for Reading {
    fn from(r: Read) -> Self {
        match r {
            Read::Value { value, block, updated_at } => Self::Observed { value, block, updated_at },
            Read::Failed(why) => Self::Failed(why),
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asset {
    id: String,
    balance: Read,
    price: Read,
    scale: U256,
    liquidate_factor: U256,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Comet {
    id: String,
    principal: Read,
    borrow_index: Read,
    base_price: Read,
    base_scale: U256,
    assets: Vec<Asset>,
    assets_listed: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Morpho {
    id: String,
    shares: Read,
    collateral: Read,
    price: Read,
    lltv: U256,
    borrow_assets: Read,
    borrow_shares: Read,
    last_update: Read,
    rate: Read,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Searched {
    place: String,
    answered: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Owner {
    block: u64,
    max_price_age_seconds: u64,
    comet: Vec<Comet>,
    morpho: Vec<Morpho>,
    searched: Vec<Searched>,
}
fn comet(p: Comet) -> CometReadings {
    let asset = |a: Asset| CometAsset { id: a.id, balance: a.balance.into(), price: a.price.into(), scale: a.scale, liquidate_factor: a.liquidate_factor };
    CometReadings {
        id: p.id,
        principal: p.principal.into(),
        borrow_index: p.borrow_index.into(),
        base_price: p.base_price.into(),
        base_scale: p.base_scale,
        assets: p.assets.into_iter().map(asset).collect(),
        assets_listed: p.assets_listed,
    }
}
fn morpho(p: Morpho) -> MorphoReadings {
    MorphoReadings {
        id: p.id,
        shares: p.shares.into(),
        collateral: p.collateral.into(),
        price: p.price.into(),
        lltv: p.lltv,
        borrow_assets: p.borrow_assets.into(),
        borrow_shares: p.borrow_shares.into(),
        last_update: p.last_update.into(),
        rate: p.rate.into(),
    }
}
fn verdict(v: &Verdict) -> Value {
    json!({ "liquidatable": v.liquidatable, "health_at_least": v.lower, "health_at_most": v.upper })
}
fn sum(p: &Portfolio) -> Value {
    json!({
        "state": p.state, "breached": p.breached, "undetermined": p.undetermined, "unanswered": p.unanswered,
        "lowest_health": p.lowest_health.exact, "lowest_health_at_most": p.lowest_health.at_most,
    })
}
pub(crate) fn positions(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Owner = input(v)?;
    let mut blocks = c.evidence.iter().filter_map(|e| e.block.as_ref());
    let Some(first) = blocks.next() else { return Ok(Outcome::Abstained("evidence_block_required")) };
    if std::iter::once(first).chain(blocks).any(|b| u64::try_from(b.position).ok() != Some(q.block)) {
        return Ok(Outcome::Abstained("evidence_block_mismatch"));
    }
    let as_of = u64::try_from(c.seconds()).map_err(|_| Error::usage("bad_time"))?;
    let at = observed::Context { block: q.block, as_of, max_price_age: q.max_price_age_seconds.min(u64::from(c.max_age_seconds)) };
    let mut all: Vec<Position> = q.comet.into_iter().map(|p| observed::comet_position(&comet(p), &at)).collect::<Result<_>>()?;
    for p in q.morpho {
        all.push(observed::morpho_position(&morpho(p), &at)?);
    }
    let searched: Vec<(&str, bool)> = q.searched.iter().map(|s| (s.place.as_str(), s.answered)).collect();
    let of = |which: fn(&Position) -> &Verdict| observed::positions(&all.iter().map(|p| (p.id.as_str(), which(p))).collect::<Vec<_>>(), &searched);
    let (contract, current) = (of(|p| &p.contract)?, of(|p| &p.current)?);
    let one = |p: &Position| {
        let unread: Vec<Value> = p.unread.iter().map(|(field, reason)| json!({ "field": field, "reason": reason })).collect();
        json!({ "id": p.id, "unread": unread, "contract": verdict(&p.contract), "current": verdict(&p.current) })
    };
    let whole = all.iter().all(|p| p.unread.is_empty()) && current.unanswered.is_empty();
    let out = json!({ "positions": all.iter().map(one).collect::<Vec<_>>(), "contract": sum(&contract), "current": sum(&current) });
    Ok(if whole { Outcome::Calculated(out) } else { Outcome::Partial(out, "values_not_read") })
}
