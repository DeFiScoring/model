//! What a set of holdings depends on. A price feed, a bridge, an issuer or an
//! admin key can hurt a holding without backing it, so `exposure`, which
//! follows backing, does not see them. See the method `dependency-exposure`.
use crate::{Error, Result, need};
use dsi_replay::canonical::compare;
use dsi_replay::rational::Rat;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet, VecDeque};

/// How one thing depends on another. The order is that of the names.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    /// It is the reserve.
    Backing,
    /// It moves the tokens.
    Bridge,
    /// It holds the tokens.
    Custody,
    /// It runs the code.
    Execution,
    /// It can change the rules.
    Governance,
    /// It gives the price.
    Price,
}
/// One holding.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Holding {
    /// Its name.
    pub id: String,
    /// What is held.
    pub asset: String,
    /// Its value.
    pub value: Rat,
}
/// `from` stops working as expected when `to` fails.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Link {
    /// The one that depends.
    pub from: String,
    /// What it depends on.
    pub to: String,
    /// How.
    pub kind: Kind,
}
/// One thing that holdings depend on.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Thing {
    /// Its name.
    pub name: String,
    /// Value of the holdings that reach it.
    pub value: Rat,
    /// The same as a part of everything. `None` when nothing has a value.
    pub share: Option<Rat>,
    /// The value when every holding with unknown dependencies reaches it too.
    pub at_most: Rat,
    /// Whether `value` is the whole answer.
    pub exact: bool,
    /// The holdings, sorted.
    pub holdings: Vec<String>,
    /// How they depend on it, sorted.
    pub kinds: BTreeSet<Kind>,
}
/// Holdings whose dependencies are not fully known. A thing that nobody listed can stand behind all of them.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Unsure {
    /// Their names, sorted.
    pub holdings: Vec<String>,
    /// Their value.
    pub value: Rat,
}
/// The answer. Amounts of different things overlap, so they must not be added up.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Exposure {
    /// Value of all holdings.
    pub total: Rat,
    /// By value, the largest first.
    pub things: Vec<Thing>,
    /// Things that more than one holding reaches.
    pub shared: Vec<String>,
    /// What is not known.
    pub not_fully_known: Unsure,
}

fn sorted(mut v: Vec<String>) -> Vec<String> {
    v.sort_by(|a, b| compare(a, b));
    v
}

/// Follows the links from each holding. `incomplete` names the things whose own
/// dependencies are not fully known. Each holding counts once for each thing
/// that it reaches, however many paths lead there.
///
/// # Errors
/// When a holding is listed twice, a link leads to itself, or `incomplete` names something that is not in the graph.
pub fn dependency_exposure(holdings: &[Holding], links: &[Link], incomplete: &[String]) -> Result<Exposure> {
    let mut known: HashSet<&str> = holdings.iter().map(|h| h.asset.as_str()).collect();
    need(holdings.iter().map(|h| &h.id).collect::<HashSet<_>>().len() == holdings.len(), "holding_listed_twice")?;
    let mut next: HashMap<&str, Vec<&Link>> = HashMap::new();
    for l in links {
        need(!l.from.is_empty() && !l.to.is_empty() && l.from != l.to, "bad_link")?;
        known.extend([l.from.as_str(), &l.to]);
        next.entry(&l.from).or_default().push(l);
    }
    if let Some(x) = incomplete.iter().find(|x| !known.contains(x.as_str())) {
        return Err(Error::usage("not_in_the_graph").with(x.clone()));
    }
    let open: HashSet<&str> = incomplete.iter().map(String::as_str).collect();
    let mut by: BTreeMap<&str, (Vec<&Holding>, BTreeSet<Kind>)> = BTreeMap::new();
    let mut unsure: Vec<&Holding> = vec![];
    for h in holdings {
        need(!h.value.is_negative(), "negative_value")?;
        let (mut queue, mut seen) = (VecDeque::from([h.asset.as_str()]), HashSet::from([h.asset.as_str()]));
        let mut reached: BTreeMap<&str, BTreeSet<Kind>> = BTreeMap::new();
        while let Some(x) = queue.pop_front() {
            for l in next.get(x).into_iter().flatten() {
                reached.entry(&l.to).or_default().insert(l.kind);
                if seen.insert(&l.to) {
                    queue.push_back(&l.to);
                }
            }
        }
        if seen.iter().any(|x| open.contains(x)) {
            unsure.push(h);
        }
        for (name, kinds) in reached.into_iter().filter(|(name, _)| *name != h.asset) {
            let e = by.entry(name).or_default();
            e.0.push(h);
            e.1.extend(kinds);
        }
    }
    let total: Rat = holdings.iter().map(|h| &h.value).sum();
    let value = |hs: &[&Holding]| -> Rat { hs.iter().map(|h| &h.value).sum() };
    let names = |hs: &[&Holding]| sorted(hs.iter().map(|h| h.id.clone()).collect());
    let mut things: Vec<Thing> = by
        .into_iter()
        .map(|(name, (hs, kinds))| {
            let holdings: HashSet<&str> = hs.iter().map(|h| h.id.as_str()).collect();
            let more: Rat = unsure.iter().filter(|u| !holdings.contains(u.id.as_str())).map(|u| &u.value).sum();
            let v = value(&hs);
            Thing { name: name.into(), share: v.div(&total).ok(), at_most: &v + &more, exact: more.is_zero(), holdings: names(&hs), kinds, value: v }
        })
        .collect();
    things.sort_by(|x, y| y.value.cmp(&x.value).then_with(|| compare(&x.name, &y.name)));
    let shared = things.iter().filter(|t| t.holdings.len() > 1).map(|t| t.name.clone()).collect();
    Ok(Exposure { total, things, shared, not_fully_known: Unsure { holdings: names(&unsure), value: value(&unsure) } })
}
