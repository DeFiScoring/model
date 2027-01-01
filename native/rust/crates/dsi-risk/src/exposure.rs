//! Shared exposure. Wrapped assets are looked through to what finally backs
//! them, and one unit of backing counts once however many claims rest on it.
use crate::{Error, Result, need, one_or_less};
use dsi_replay::canonical::compare;
use dsi_replay::rational::Rat;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, HashMap};

/// Something that somebody holds.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Holding {
    /// Who holds it.
    pub holder: String,
    /// What it is.
    pub asset: String,
    /// Its value.
    pub value: Rat,
    /// The wrapped asset that this holding is the reserve of. Claims on that
    /// wrapper already count this reserve, so only the part above the recorded
    /// claims is added. A reserve that is not marked cannot be recognised.
    #[serde(default)]
    pub backs: Option<String>,
}
/// One asset behind a wrapped one.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Backing {
    /// What it is.
    pub underlying: String,
    /// The part of the wrapped value. All parts can be less than one: the rest is unresolved.
    pub share: Rat,
}
/// An asset that several holders finally rest on.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Shared {
    /// What it is.
    pub underlying: String,
    /// Who, sorted.
    pub holders: Vec<String>,
}
/// What everything finally rests on.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Look {
    /// Value by final asset. `unresolved:x` is the part of `x` that nothing explains.
    pub by_underlying: BTreeMap<String, Rat>,
    /// All of it.
    pub total: Rat,
    /// The claims without looking through.
    pub sum_of_claims: Rat,
    /// The difference.
    pub counted_twice: Rat,
    /// Sorted by asset.
    pub shared: Vec<Shared>,
}
/// What is behind each wrapped asset.
pub type Wraps = BTreeMap<String, Vec<Backing>>;

fn sorted(xs: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut v: Vec<String> = xs.into_iter().collect();
    v.sort_by(|a, b| compare(a, b));
    v
}
fn bump<'a>(m: &mut BTreeMap<&'a str, Rat>, k: &'a str, v: &Rat) {
    let old = m.entry(k).or_insert_with(Rat::zero);
    *old = &*old + v;
}
/// Checks the wrapping graph below `asset`, and gives the wrappers with the inner ones first.
fn visit<'a>(wraps: &'a Wraps, asset: &str, done: &mut HashMap<&'a str, bool>, order: &mut Vec<&'a str>) -> Result<()> {
    let Some((name, backing)) = wraps.get_key_value(asset) else { return Ok(()) };
    if done.contains_key(name.as_str()) {
        return Ok(());
    }
    let mut path = vec![(name.as_str(), backing.iter())];
    done.insert(name, false);
    while let Some((name, rest)) = path.last_mut() {
        let Some(b) = rest.next() else {
            let backing = &wraps[*name];
            need(backing.iter().all(|b| !b.share.is_negative()), "negative_share")?;
            let all: Rat = backing.iter().map(|b| &b.share).sum();
            if !one_or_less(&all) {
                return Err(Error::usage("shares_above_one").with(*name));
            }
            done.insert(name, true);
            order.push(name);
            path.pop();
            continue;
        };
        let Some((next, backing)) = wraps.get_key_value(&b.underlying) else { continue };
        match done.get(next.as_str()) {
            Some(true) => {}
            Some(false) => return Err(Error::usage("backing_cycle").with(next.clone())),
            None => {
                done.insert(next, false);
                path.push((next, backing.iter()));
            }
        }
    }
    Ok(())
}

/// Looks through wrapped assets. A cycle, or shares above one, are errors in the evidence and are refused.
///
/// # Errors
/// On such evidence, on a negative value, and when `backs` names something that the holding is not a reserve of.
pub fn look_through(holdings: &[Holding], wraps: &Wraps) -> Result<Look> {
    let (mut done, mut inner_first) = (HashMap::new(), vec![]);
    for h in holdings {
        need(!h.value.is_negative(), "negative_value")?;
        visit(wraps, &h.asset, &mut done, &mut inner_first)?;
        if let Some(w) = &h.backs {
            let known = wraps.get(w).is_some_and(|b| b.iter().any(|b| b.underlying == h.asset));
            if !known {
                return Err(Error::usage("not_a_reserve_of").with(w.clone()));
            }
            visit(wraps, w, &mut done, &mut inner_first)?;
        }
    }
    // Each wrapper is opened once, after everything that can put value into it.
    let mut flow: BTreeMap<&str, Rat> = BTreeMap::new();
    let mut reserves: BTreeMap<(&str, &str), Rat> = BTreeMap::new(); // several holdings can back the same leg of a wrapper
    let mut holders: BTreeMap<&str, (BTreeSet<&str>, BTreeSet<&str>)> = BTreeMap::new(); // who reaches it, and who with a value
    for h in holdings {
        match &h.backs {
            None => bump(&mut flow, &h.asset, &h.value),
            Some(w) => {
                let old = reserves.entry((w, &h.asset)).or_insert_with(Rat::zero);
                *old = &*old + &h.value;
            }
        }
        let e = holders.entry(&h.asset).or_default();
        e.0.insert(&h.holder);
        if h.value.is_positive() {
            e.1.insert(&h.holder);
        }
    }
    let mut unresolved: BTreeMap<String, (Rat, BTreeSet<&str>)> = BTreeMap::new();
    for name in inner_first.into_iter().rev() {
        let backing = &wraps[name];
        let through = flow.remove(name);
        for ((_, asset), value) in reserves.range((name, "")..).take_while(|((w, _), _)| *w == name) {
            let share: Rat = backing.iter().filter(|b| b.underlying == *asset).map(|b| &b.share).sum();
            let extra = value - share * through.as_ref().unwrap_or(&Rat::zero());
            if extra.is_positive() {
                bump(&mut flow, asset, &extra);
            }
        }
        let (all, with_value) = holders.remove(name).unwrap_or_default();
        let mut open = Rat::one();
        for b in backing {
            open = open - &b.share;
            if let Some(v) = &through {
                bump(&mut flow, &b.underlying, &(v * &b.share));
            }
            let e = holders.entry(&b.underlying).or_default();
            e.0.extend(&all);
            if b.share.is_positive() {
                e.1.extend(&with_value);
            }
        }
        if open.is_positive() {
            let value = through.map_or(Rat::zero(), |v| v * open);
            unresolved.insert(format!("unresolved:{name}"), (value, with_value));
        }
    }
    let mut by_underlying: BTreeMap<String, Rat> = flow.into_iter().map(|(k, v)| (k.into(), v)).collect();
    let mut by_holder: BTreeMap<String, BTreeSet<&str>> = holders.into_iter().map(|(k, v)| (k.into(), v.0)).collect();
    for (k, (value, who)) in unresolved {
        if value.is_positive() {
            let old = by_underlying.remove(&k).unwrap_or(Rat::zero());
            by_underlying.insert(k.clone(), old + value);
        }
        by_holder.entry(k).or_default().extend(who);
    }
    let total: Rat = by_underlying.values().sum();
    let claims: Rat = holdings.iter().map(|h| &h.value).sum();
    let mut shared: Vec<Shared> = by_holder
        .into_iter()
        .filter(|(_, s)| s.len() > 1)
        .map(|(underlying, s)| Shared { underlying, holders: sorted(s.into_iter().map(Into::into)) })
        .collect();
    shared.sort_by(|a, b| compare(&a.underlying, &b.underlying));
    Ok(Look { counted_twice: &claims - &total, sum_of_claims: claims, total, by_underlying, shared })
}

/// A claim on a pool.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Claim {
    /// Who claims.
    pub claimant: String,
    /// The pool.
    pub pool: String,
    /// How much.
    pub value: Rat,
}
/// Claims on one pool.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Reuse {
    /// The pool.
    pub pool: String,
    /// All claims.
    pub claimed: Rat,
    /// What is there.
    pub backing: Option<Rat>,
    /// The part of the claims that it covers.
    pub counted: Option<Rat>,
    /// How often one unit is claimed.
    pub claims_per_unit: Option<Rat>,
    /// `backing_unknown`, `over_claimed` or `covered`.
    pub state: &'static str,
}
/// Reused backing is reported and not added.
#[must_use]
pub fn reuse(claims: &[Claim], backing: &BTreeMap<String, Rat>) -> Vec<Reuse> {
    let mut by = BTreeMap::new();
    for c in claims {
        bump(&mut by, &c.pool, &c.value);
    }
    let mut out: Vec<Reuse> = by
        .into_iter()
        .map(|(pool, claimed)| {
            let b = backing.get(pool);
            Reuse {
                pool: pool.into(),
                backing: b.cloned(),
                counted: b.map(|b| claimed.clone().min(b.clone())),
                claims_per_unit: b.filter(|b| b.is_positive()).and_then(|b| claimed.div(b).ok()),
                state: b.map_or("backing_unknown", |b| if *b < claimed { "over_claimed" } else { "covered" }),
                claimed,
            }
        })
        .collect();
    out.sort_by(|a, b| compare(&a.pool, &b.pool));
    out
}

/// A position that relies on a price source.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reliance {
    /// The position. It can be listed once for each source.
    pub position_id: String,
    /// Who holds it.
    pub holder: String,
    /// Its value.
    pub value: Rat,
    /// The source.
    pub source_id: String,
}
/// Everything that fails together when one source fails.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct OracleGroup {
    /// The upstream, or `unknown:` and the name of the source.
    pub group: String,
    /// Whether an upstream was stated.
    pub independence_known: bool,
    /// Value of the positions.
    pub value: Rat,
    /// The same as a part of all positions.
    pub share: Option<Rat>,
    /// Who, sorted.
    pub holders: Vec<String>,
    /// Which sources, sorted.
    pub sources: Vec<String>,
}
/// Sources with one upstream form one group, and a position counts once per
/// group. A position that relies on two groups is in both, so shares can sum to
/// more than one. `upstreams` names the upstream of each source where it is known.
///
/// # Errors
/// When a position has no name, a negative value, or conflicting holders or values.
pub fn common_oracle(exposures: &[Reliance], upstreams: &BTreeMap<String, String>) -> Result<Vec<OracleGroup>> {
    let mut positions: BTreeMap<&str, (&str, &Rat)> = BTreeMap::new();
    let mut groups: BTreeMap<String, Vec<&Reliance>> = BTreeMap::new();
    for e in exposures {
        need(!e.position_id.is_empty(), "position_id_required")?;
        need(!e.value.is_negative(), "negative_exposure")?;
        let (holder, value) = *positions.entry(&e.position_id).or_insert((&e.holder, &e.value));
        need(value == &e.value, "position_value_conflict")?;
        need(holder == e.holder, "position_holder_conflict")?;
        let group = upstreams.get(&e.source_id).cloned().unwrap_or_else(|| format!("unknown:{}", e.source_id));
        groups.entry(group).or_default().push(e);
    }
    let all: Rat = positions.values().map(|(_, value)| *value).sum();
    let names = |xs: BTreeSet<&str>| sorted(xs.into_iter().map(Into::into));
    let mut out: Vec<OracleGroup> = groups
        .into_iter()
        .map(|(group, es)| {
            let value: Rat = es.iter().map(|e| (&e.position_id, &e.value)).collect::<BTreeMap<_, _>>().into_values().sum();
            OracleGroup {
                independence_known: !group.starts_with("unknown:"),
                share: if all.is_positive() { value.div(&all).ok() } else { None },
                holders: names(es.iter().map(|e| e.holder.as_str()).collect()),
                sources: names(es.iter().map(|e| e.source_id.as_str()).collect()),
                value,
                group,
            }
        })
        .collect();
    out.sort_by(|a, b| compare(&a.group, &b.group));
    Ok(out)
}

/// How concentrated values are.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(tag = "state", rename_all = "lowercase")]
pub enum Concentration {
    /// The sum of squared shares lies between these.
    Estimated {
        /// What the numbers are.
        unit: &'static str,
        /// With the unattributed part spread infinitely thin.
        lower: Rat,
        /// With all of it at the largest holder.
        upper: Rat,
        /// Whether nothing is unattributed.
        exact: bool,
    },
    /// No answer.
    Abstained {
        /// Why.
        reason: &'static str,
    },
}
/// Herfindahl index. A part that belongs to nobody known gives bounds.
///
/// # Errors
/// When a value is negative.
pub fn concentration(values: &[Rat], unattributed: &Rat) -> Result<Concentration> {
    need(values.iter().chain([unattributed]).all(|x| !x.is_negative()), "negative_value")?;
    let all = values.iter().sum::<Rat>() + unattributed;
    let square = |x: &Rat| x * x;
    let whole = square(&all);
    let base: Rat = values.iter().map(square).sum();
    let top = values.iter().cloned().fold(Rat::zero(), Rat::max);
    let upper = &base - square(&top) + square(&(&top + unattributed));
    let (Ok(lower), Ok(upper)) = (base.div(&whole), upper.div(&whole)) else { return Ok(Concentration::Abstained { reason: "nothing_held" }) };
    Ok(Concentration::Estimated { unit: "sum of squared shares", lower, upper, exact: unattributed.is_zero() })
}
