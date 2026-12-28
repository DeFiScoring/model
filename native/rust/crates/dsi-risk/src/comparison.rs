//! Six stresses on the same invented system with one measure, alone and in
//! every combination. It answers one question: may the losses of separate
//! stresses be added up? There is no probability here. How often two of them
//! come together is not known, and nothing is said about it.
use crate::cascade::{Account, Oracle, Scenario, Shock};
use crate::laboratory::{even_system, system};
use crate::{Error, Result, read};
use dsi_replay::canonical::digest;
use dsi_replay::rational::Rat;
use serde_json::{Value, json};
use std::collections::BTreeMap;

/// How large every stress is. Chosen, not measured.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Level {
    /// Its name.
    pub id: &'static str,
    /// Part of the collateral of the largest borrower.
    pub largest: &'static str,
    /// Fall of ether and the receipt.
    pub fall: &'static str,
    /// Part of the bids that is gone.
    pub depth_lost: &'static str,
    /// Fall of the stablecoin.
    pub stable_fall: &'static str,
}
/// All levels.
pub const LEVELS: [Level; 3] = [
    Level { id: "mild", largest: "0.1", fall: "0.12", depth_lost: "0.3", stable_fall: "0.05" },
    Level { id: "middle", largest: "0.25", fall: "0.25", depth_lost: "0.6", stable_fall: "0.12" },
    Level { id: "severe", largest: "0.5", fall: "0.4", depth_lost: "0.9", stable_fall: "0.3" },
];
/// The stresses, sorted by name, with what happens.
pub const FACTORS: [(&str, &str); 6] = [
    ("collateral_fall", "ether and the receipt fall together"),
    ("concentration", "one borrower holds a larger part of the collateral"),
    ("late_ether_feed", "the ether feed keeps its last price"),
    ("shared_feed", "the upstream of the ether feed and the receipt feed stops, so both keep their last price"),
    ("stable_fall", "the stablecoin falls, and its own feed goes on showing one"),
    ("thin_market", "part of all bids is gone"),
];
const COLLATERAL_FALL: usize = 1;
const CONCENTRATION: usize = 1 << 1;
const LATE_ETHER_FEED: usize = 1 << 2;
const SHARED_FEED: usize = 1 << 3;
const STABLE_FALL: usize = 1 << 4;
const THIN_MARKET: usize = 1 << 5;
const ALL: usize = (1 << FACTORS.len()) - 1;

/// Debt left without backing, from the lowest to the highest. Both are equal when it is one number.
type Loss = (Rat, Rat);
fn minus(x: &Loss, y: &Loss) -> Loss {
    (&x.0 - &y.1, &x.1 - &y.0)
}
fn plus<'a>(xs: impl Iterator<Item = &'a Loss>) -> Loss {
    xs.fold((Rat::zero(), Rat::zero()), |a, x| (a.0 + &x.0, a.1 + &x.1))
}
fn show(x: &Loss) -> Value {
    json!({ "lower": x.0, "upper": x.1, "exact": x.0 == x.1 })
}
/// What the range of a difference allows to say.
#[must_use]
pub fn sign(lower: &Rat, upper: &Rat) -> &'static str {
    match () {
        () if lower.is_positive() => "more_together",
        () if upper.is_negative() => "less_together",
        () if lower.is_zero() && upper.is_zero() => "adds_up",
        () => "unknown",
    }
}

fn scenario(on: usize, x: &Level) -> Result<Scenario> {
    let has = |f: usize| on & f != 0;
    let mut s: Scenario = read(&if has(CONCENTRATION) { system(&Rat::parse(x.largest)?)? } else { even_system()? })?;
    let feed = |stopped| if stopped { Oracle::Frozen } else { Oracle::Live };
    s.oracles.insert("ether-feed".into(), feed(has(LATE_ETHER_FEED) || has(SHARED_FEED)));
    s.oracles.insert("receipt-feed".into(), feed(has(SHARED_FEED)));
    let mut prices = BTreeMap::new();
    if has(COLLATERAL_FALL) {
        prices.extend(["ether", "receipt"].map(|k| (k.to_string(), x.fall)));
    }
    if has(STABLE_FALL) {
        prices.insert("stable".into(), x.stable_fall);
    }
    let prices = prices.into_iter().map(|(k, v)| Ok((k, Rat::parse(v)?))).collect::<Result<_>>()?;
    s.shock = Shock { prices, depth_lost: Rat::parse(if has(THIN_MARKET) { x.depth_lost } else { "0" })? };
    Ok(s)
}
/// Debt that should be liquidated at market prices when the shock arrives, and
/// that a stopped feed does not show. A stopped feed sells nothing, so it can
/// lower the loss while this rises.
fn hidden_debt(s: &Scenario) -> Rat {
    let breached = |a: &&Account, market: bool| {
        let counted = a.collateral.iter().map(|(k, c)| {
            let asset = &s.assets[k];
            let shown = !market && s.oracles[&asset.oracle] == Oracle::Frozen;
            let left = if shown { Rat::one() } else { Rat::one() - s.shock.prices.get(k).unwrap_or(&Rat::zero()) };
            &c.quantity * &asset.price * left * &c.threshold
        });
        counted.sum::<Rat>() < a.debt
    };
    s.accounts.iter().filter(|a| breached(a, true) && !breached(a, false)).map(|a| &a.debt).sum()
}

/// All 64 combinations at one level.
///
/// # Errors
/// For an unknown level.
pub fn compare_stresses(level: &str) -> Result<Value> {
    let x = LEVELS.iter().find(|l| l.id == level).ok_or_else(|| Error::usage("unknown_level").with(level))?;
    let (mut loss, mut hidden, mut rounds, mut system_debt) = (vec![], vec![], 0, Rat::zero());
    for on in 0..=ALL {
        let s = scenario(on, x)?;
        let r = s.run()?;
        if r.state != "settled" {
            return Err(Error::refused("not_converged"));
        }
        let (low, high) = r.shortfall.ends();
        loss.push((low.clone(), high.clone()));
        rounds = rounds.max(r.rounds.len());
        hidden.push(hidden_debt(&s));
        if on == 0 {
            system_debt = r.debt.at_start;
        }
    }
    let alone = |i: usize| &loss[1 << i];
    let mut pairs = vec![];
    for (a, (first, _)) in FACTORS.iter().enumerate() {
        for (b, (second, _)) in FACTORS.iter().enumerate().skip(a + 1) {
            let both = 1 << a | 1 << b;
            let d = minus(&loss[both], &plus([alone(a), alone(b)].into_iter()));
            pairs.push(json!({ "pair": [first, second], "together": show(&loss[both]), "hidden_debt": hidden[both], "beyond_the_sum": show(&d), "verdict": sign(&d.0, &d.1) }));
        }
    }
    // Two ways to rank the same factor. They disagree when factors depend on each other.
    let factors = FACTORS.iter().enumerate().map(
        |(i, (name, what))| json!({ "factor": name, "what": what, "alone": show(alone(i)), "last_of_all": show(&minus(&loss[ALL], &loss[ALL & !(1 << i)])) }),
    );
    let added = plus((0..FACTORS.len()).map(alone));
    let d = minus(&loss[ALL], &added);
    let parameters = json!({ "largest": x.largest, "fall": x.fall, "depth_lost": x.depth_lost, "stable_fall": x.stable_fall });
    Ok(json!({
        "schema": "dsi-stress-comparison/1", "evidence_class": "hypothesis", "level": level, "measure": "debt left without backing, in the quote currency",
        "input_digest": digest(&json!({ "level": level, "x": parameters, "system": even_system()? }))?,
        "parameters": parameters, "system_debt": system_debt, "without_stress": show(&loss[0]), "probability": null,
        "factors": factors.collect::<Vec<_>>(), "pairs": pairs, "together": show(&loss[ALL]), "hidden_debt": hidden[ALL], "added_up": show(&added), "verdict": sign(&d.0, &d.1),
        "evaluated": loss.len(), "only_a_range": loss.iter().filter(|x| x.0 != x.1).count(), "longest_cascade": rounds,
        "assumptions": ["the system and all sizes were chosen", "stresses begin at the same moment", "the stablecoin feed always shows one", "nobody adds collateral or repays"],
    }))
}
