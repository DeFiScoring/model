//! Prices as a contract reads them: `dsi-risk`. The moment of the reading is the one of the question.
use super::{Context, Outcome, input, json, whole};
use dsi_replay::rational::Rat;
use dsi_replay::{Error, Result};
use dsi_risk::mechanics::oracle::{self, Leg, Reading};
use num_bigint::BigInt;
use serde::Deserialize;
use serde_json::{Value, json as object};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Round {
    round: u64,
    answer: String,
    updated_at: i64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Feed {
    rounds: Vec<Round>,
    max_age_seconds: u64,
}
fn answer(s: &str) -> Result<BigInt> {
    let digits = s.strip_prefix('-').unwrap_or(s);
    let plain =
        !digits.is_empty() && digits.len() <= 78 && digits.bytes().all(|b| b.is_ascii_digit()) && (digits == "0" && s == "0" || !digits.starts_with('0'));
    if plain { s.parse().map_err(|_| Error::usage("input_malformed")) } else { Err(Error::usage("input_malformed")) }
}
fn read(c: &Context, f: &Feed) -> Result<Reading> {
    let rounds =
        f.rounds.iter().map(|r| Ok(oracle::Round { round: r.round, answer: answer(&r.answer)?, updated_at: r.updated_at })).collect::<Result<Vec<_>>>()?;
    oracle::reading(&rounds, c.seconds(), f.max_age_seconds)
}
pub(crate) fn reading(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Feed = input(v)?;
    let out = read(c, &q)?;
    Ok(match &out {
        Reading::Fresh(_) => return whole(&out),
        Reading::Stale(_) => Outcome::Partial(json(&out)?, "price_stale"),
        Reading::Invalid { .. } => Outcome::Partial(json(&out)?, "price_invalid"),
        Reading::None => Outcome::Abstained("no_round_yet"),
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Part {
    id: String,
    /// `null` when nobody knows where the feed gets its numbers.
    #[serde(deserialize_with = "Option::deserialize")]
    upstream: Option<String>,
    decimals: u32,
    inverse: bool,
    feed: Feed,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chain {
    legs: Vec<Part>,
    decimals: u32,
}
pub(crate) fn composed(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Chain = input(v)?;
    let legs =
        q.legs.iter().map(|p| Ok(Leg { id: p.id.clone(), upstream: p.upstream.clone(), decimals: p.decimals, reading: read(c, &p.feed)?, inverse: p.inverse }));
    let legs = legs.collect::<Result<Vec<_>>>()?;
    let price = oracle::composed(&legs, q.decimals)?;
    let out = object!({ "composed": json(&price)?, "legs": legs.iter().map(|l| Ok(object!({ "id": l.id, "reading": json(&l.reading)? }))).collect::<Result<Vec<_>>>()? });
    Ok(match price.state {
        "fresh" => Outcome::Calculated(out),
        "stale" => Outcome::Partial(out, "price_stale"),
        _ => Outcome::Abstained("price_unusable"),
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Compared {
    id: String,
    /// `null` when nobody knows where the feed gets its numbers.
    #[serde(deserialize_with = "Option::deserialize")]
    upstream: Option<String>,
    decimals: u32,
    feed: Feed,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Feeds {
    feeds: Vec<Compared>,
    limit: Rat,
}
pub(crate) fn deviation(c: &Context, v: &Value) -> Result<Outcome> {
    let q: Feeds = input(v)?;
    let one = |f: &Compared| Ok(oracle::Quote { id: f.id.clone(), upstream: f.upstream.clone(), decimals: f.decimals, reading: read(c, &f.feed)? });
    let out = oracle::deviation(&q.feeds.iter().map(one).collect::<Result<Vec<_>>>()?, &q.limit)?;
    // Two feeds with one upstream settle `independent`, but the list of upstreams still lacks the unknown one.
    let unknown = q.feeds.iter().any(|f| f.upstream.is_none());
    Ok(match (&out.spread, out.left_out.is_empty(), unknown) {
        (None, ..) => Outcome::Abstained("fewer_than_two_prices"),
        (_, false, _) => Outcome::Partial(json(&out)?, "price_not_usable"),
        (_, _, true) => Outcome::Partial(json(&out)?, "upstream_unknown"),
        _ => return whole(&out),
    })
}
