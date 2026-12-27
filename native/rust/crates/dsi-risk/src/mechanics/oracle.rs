//! Prices as a protocol sees them: with an age, a source and sometimes a chain
//! of feeds. See the method `oracle-reading`.
use super::need;
use crate::{Result, text};
use dsi_replay::canonical::compare;
use dsi_replay::rational::Rat;
use num_bigint::BigInt;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

/// One published round. Times are in seconds.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Round {
    /// Its number.
    pub round: u64,
    /// The raw answer. A feed can publish a negative one.
    pub answer: BigInt,
    /// When it was published.
    pub updated_at: i64,
}
/// What a contract gets when it reads a feed.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum Reading {
    /// No round was published yet.
    None,
    /// The last round cannot be used.
    Invalid {
        /// `not_positive` or `time_went_back`.
        reason: &'static str,
        /// The round.
        round: u64,
    },
    /// Too old.
    Stale(Price),
    /// Good.
    Fresh(Price),
}
/// A price that was read.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Price {
    /// The round, when it was read from one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub round: Option<u64>,
    /// The raw answer.
    #[serde(serialize_with = "text", deserialize_with = "crate::big")]
    pub answer: BigInt,
    /// Its age in seconds.
    pub age: u64,
}
impl Reading {
    /// Its name.
    #[must_use]
    pub const fn state(&self) -> &'static str {
        match self {
            Self::None => "none",
            Self::Invalid { .. } => "invalid",
            Self::Stale(_) => "stale",
            Self::Fresh(_) => "fresh",
        }
    }
    const fn price(&self) -> Option<&Price> {
        match self {
            Self::Stale(p) | Self::Fresh(p) => Some(p),
            _ => None,
        }
    }
}

/// The reading that a contract gets at `at`. A round is known from its own time on.
///
/// # Errors
/// When a round is listed twice.
pub fn reading(rounds: &[Round], at: i64, max_age: u64) -> Result<Reading> {
    need(rounds.iter().map(|r| r.round).collect::<HashSet<_>>().len() == rounds.len(), "round_listed_twice")?;
    let seen = || rounds.iter().filter(|r| r.updated_at <= at);
    let Some(last) = seen().max_by_key(|r| r.round) else { return Ok(Reading::None) };
    let bad = |reason| Ok(Reading::Invalid { reason, round: last.round });
    if last.answer <= BigInt::from(0) {
        return bad("not_positive");
    }
    if seen().any(|r| r.updated_at > last.updated_at) {
        return bad("time_went_back");
    }
    let age = at.abs_diff(last.updated_at);
    let price = Price { round: Some(last.round), answer: last.answer.clone(), age };
    Ok(if age > max_age { Reading::Stale(price) } else { Reading::Fresh(price) })
}

/// One feed of a composed price.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Leg {
    /// Its name.
    pub id: String,
    /// Where its numbers come from, when that is known.
    pub upstream: Option<String>,
    /// Decimals of its answer.
    pub decimals: u32,
    /// What was read.
    pub reading: Reading,
    /// Whether the price is divided by it.
    pub inverse: bool,
}
/// A leg that is not fresh.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Failed {
    /// The leg.
    pub id: String,
    /// Its state.
    pub state: &'static str,
}
/// A price made of several.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Composed {
    /// `fresh`, `stale` or `unusable`.
    pub state: &'static str,
    /// The raw answer, unless a leg has none.
    #[serde(skip_serializing_if = "Option::is_none", serialize_with = "crate::text_or_null")]
    pub answer: Option<BigInt>,
    /// Age of the oldest leg.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub age: Option<u64>,
    /// The legs that are not fresh.
    pub failed: Vec<Failed>,
    /// The sources behind all legs. Legs with one upstream are one dependency.
    pub upstreams: Vec<String>,
}
/// Multiplies and divides legs. The result is as old as its oldest leg, fails with any of them, and is rounded down.
///
/// # Errors
/// Without a leg, or with more decimals than a price can have.
pub fn composed(legs: &[Leg], decimals: u32) -> Result<Composed> {
    need(!legs.is_empty() && decimals <= 36 && legs.iter().all(|l| l.decimals <= 77), "bad_legs")?;
    let failed = legs.iter().filter(|l| !matches!(l.reading, Reading::Fresh(_))).map(|l| Failed { id: l.id.clone(), state: l.reading.state() }).collect();
    let mut upstreams: Vec<String> = legs.iter().map(|l| l.upstream.clone().unwrap_or_else(|| format!("unknown:{}", l.id))).collect();
    upstreams.sort_by(|a, b| compare(a, b));
    upstreams.dedup();
    let Some(prices) = legs.iter().map(|l| Some((l, l.reading.price().filter(|p| p.answer > BigInt::from(0))?))).collect::<Option<Vec<_>>>() else {
        return Ok(Composed { state: "unusable", answer: None, age: None, failed, upstreams });
    };
    let ten = |n: u32| BigInt::from(10).pow(n);
    let (mut n, mut d) = (ten(decimals), BigInt::from(1));
    for (l, p) in &prices {
        let (up, down) = if l.inverse { (&ten(l.decimals), &p.answer) } else { (&p.answer, &ten(l.decimals)) };
        n *= up;
        d *= down;
    }
    let answer = n / d;
    let state = if answer <= BigInt::from(0) {
        "unusable"
    } else if failed.is_empty() {
        "fresh"
    } else {
        "stale"
    };
    Ok(Composed { state, answer: Some(answer), age: prices.iter().map(|p| p.1.age).max(), failed, upstreams })
}

/// One feed of the same price.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Quote {
    /// Its name.
    pub id: String,
    /// Where its numbers come from, when that is known.
    pub upstream: Option<String>,
    /// Decimals of its answer.
    pub decimals: u32,
    /// What was read.
    pub reading: Reading,
}
/// The price of one feed, for the comparison.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Quoted {
    /// The feed.
    pub id: String,
    /// Its price without decimals.
    pub price: Rat,
    /// Its age in seconds.
    pub age: u64,
}
/// How far feeds of one price are apart.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Deviation {
    /// The feeds that were compared, in the order of their names. Only prices that are not too old.
    pub compared: Vec<Quoted>,
    /// The feeds that were left out.
    pub left_out: Vec<Failed>,
    /// The highest price minus the lowest one, over the lowest one. `None` with fewer than two prices.
    pub spread: Option<Rat>,
    /// Whether the spread is above the limit of the caller.
    pub exceeds: Option<bool>,
    /// Between the newest and the oldest price that was compared, in seconds. A market can move in that time.
    pub seconds_apart: Option<u64>,
    /// Different known upstreams of the compared feeds.
    pub upstreams: Vec<String>,
    /// Whether every compared feed has a known upstream and no two have the same one. Feeds with one upstream agree
    /// without confirming each other.
    pub independent: Option<bool>,
}
/// Compares feeds of one price at one moment. It does not say which one is right.
///
/// # Errors
/// With fewer than two feeds, a feed that is listed twice, too many decimals, and a negative limit.
pub fn deviation(feeds: &[Quote], limit: &Rat) -> Result<Deviation> {
    need(feeds.len() >= 2 && feeds.iter().all(|f| f.decimals <= 77) && !limit.is_negative(), "bad_feeds")?;
    need(feeds.iter().map(|f| &f.id).collect::<HashSet<_>>().len() == feeds.len(), "feed_listed_twice")?;
    let mut sorted: Vec<&Quote> = feeds.iter().collect();
    sorted.sort_by(|a, b| compare(&a.id, &b.id));
    let (mut compared, mut left_out, mut known, mut unknown) = (vec![], vec![], vec![], false);
    for f in sorted {
        match &f.reading {
            Reading::Fresh(p) if p.answer > BigInt::from(0) => {
                compared.push(Quoted { id: f.id.clone(), price: Rat::new(p.answer.clone(), BigInt::from(10).pow(f.decimals))?, age: p.age });
                match &f.upstream {
                    Some(u) => known.push(u.clone()),
                    None => unknown = true,
                }
            }
            // A price of zero or less that somebody built by hand is no price.
            Reading::Fresh(_) => left_out.push(Failed { id: f.id.clone(), state: "invalid" }),
            other => left_out.push(Failed { id: f.id.clone(), state: other.state() }),
        }
    }
    known.sort_by(|a, b| compare(a, b));
    let all = known.len();
    known.dedup();
    let shared = known.len() < all;
    let mut out = Deviation { compared, left_out, spread: None, exceeds: None, seconds_apart: None, upstreams: known, independent: None };
    let (low, high) = (out.compared.iter().map(|q| &q.price).min(), out.compared.iter().map(|q| &q.price).max());
    let (new, old) = (out.compared.iter().map(|q| q.age).min(), out.compared.iter().map(|q| q.age).max());
    if let (true, Some(low), Some(high), Some(new), Some(old)) = (out.compared.len() >= 2, low, high, new, old) {
        let spread = (high - low).div(low)?;
        out.exceeds = Some(&spread > limit);
        out.spread = Some(spread);
        out.seconds_apart = Some(old - new);
        out.independent = if shared { Some(false) } else { (!unknown).then_some(true) };
    }
    Ok(out)
}

/// Accounts that a late price hides or invents.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Delay {
    /// Eligible at the market price, and not at the price that is seen.
    pub hidden: Vec<String>,
    /// Eligible only at the price that is seen.
    pub premature: Vec<String>,
    /// Eligible at both.
    pub both: Vec<String>,
    /// The test could not tell.
    pub undetermined: Vec<String>,
}
/// `eligible(account, price)` is the protocol's own test. It gives `None` when it cannot tell.
pub fn delay_effect<A, P: ?Sized>(accounts: &[(&str, A)], eligible: impl Fn(&A, &P) -> Option<bool>, seen: &P, market: &P) -> Delay {
    let mut out = Delay::default();
    for (id, a) in accounts {
        let list = match (eligible(a, market), eligible(a, seen)) {
            (Some(true), Some(true)) => &mut out.both,
            (Some(true), Some(false)) => &mut out.hidden,
            (Some(false), Some(true)) => &mut out.premature,
            (Some(false), Some(false)) => continue,
            _ => &mut out.undetermined,
        };
        list.push((*id).into());
    }
    out
}
