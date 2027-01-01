//! Several networks side by side. Each has its own replay, so a halt, a gap or
//! a bad message on one cannot change another. The only link is the parent
//! chain: a layer-2 block is worth no more than the parent block it came from.
use crate::finality::Reference;
use crate::profiles::network;
use crate::replay::{Checkpoint, Finality, Limits, Replay, Start, Support};
use crate::{Error, Result, whole, word};
use dsi_replay::canonical::digest;
use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, HashMap};

/// Layer-2 blocks and the parent blocks that they came from, in the order in which they were learned.
#[derive(Clone, Debug, Default)]
struct Origins {
    order: Vec<String>,
    by_block: HashMap<String, Reference>,
}

/// The networks.
#[derive(Clone, Debug)]
pub struct Fleet {
    nets: BTreeMap<String, (Replay, Origins)>,
}

/// A saved fleet.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Saved {
    /// One checkpoint for each network.
    pub networks: Vec<(String, Checkpoint)>,
    /// The parent blocks, as canonical JSON.
    pub origins: String,
}
/// The digests of a saved fleet. They have to be recorded apart from it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Expected {
    /// Digest of each network's checkpoint.
    pub networks: BTreeMap<String, String>,
    /// Digest of the parent blocks.
    pub origins: String,
}

/// Why an event does not support a claim. The first part is set when the reason lies in the parent chain.
pub type Reason = String;

impl Fleet {
    /// One replay for each network.
    ///
    /// # Errors
    /// When a network is not supported or listed twice.
    pub fn new(configs: impl IntoIterator<Item = (String, Start, Limits)>) -> Result<Self> {
        let mut nets = BTreeMap::new();
        for (id, start, limits) in configs {
            let replay = Replay::new(&id, start, limits)?;
            if nets.insert(id.clone(), (replay, Origins::default())).is_some() {
                return Err(Error::refused("network_listed_twice").with(id));
            }
        }
        Ok(Self { nets })
    }

    /// The replay of a network.
    ///
    /// # Errors
    /// When the fleet does not have it.
    pub fn get(&self, id: &str) -> Result<&Replay> {
        self.nets.get(id).map(|n| &n.0).ok_or_else(|| Error::refused("network_not_configured").with(id))
    }
    /// The networks, sorted.
    pub fn networks(&self) -> impl Iterator<Item = (&str, &Replay)> {
        self.nets.iter().map(|(id, n)| (id.as_str(), &n.0))
    }

    /// Applies a message to the network that it names. A fault stays with that
    /// network. The operation `origin` states the parent block of a layer-2
    /// block: `{ network, op, block_hash, origin: { position, hash } }`.
    ///
    /// # Errors
    /// The reason, when the message is refused. Nothing of it is kept then.
    pub fn apply(&mut self, m: &Value) -> Result<()> {
        let id = m.get("network").and_then(Value::as_str).unwrap_or_default();
        let Some((replay, origins)) = self.nets.get_mut(id) else { return Err(Error::refused("network_not_configured").with(id)) };
        if m.get("op").and_then(Value::as_str) != Some("origin") {
            return replay.apply_with_reserved(m, origins.order.len());
        }
        if replay.profile().anchor.is_none() {
            return Err(Error::refused("network_has_no_parent_chain").with(id));
        }
        if let Some(k) = m.as_object().into_iter().flatten().map(|(k, _)| k).find(|k| !matches!(k.as_str(), "network" | "op" | "block_hash" | "origin")) {
            return Err(Error::refused("unknown_field").with(k.clone()));
        }
        let bad = || Error::refused("bad_origin");
        let block = word(m.get("block_hash")).ok_or_else(bad)?;
        let o = m.get("origin").ok_or_else(bad)?;
        let origin = Reference { position: o.get("position").and_then(whole).ok_or_else(bad)?, hash: word(o.get("hash")).ok_or_else(bad)?.into() };
        match origins.by_block.get(block) {
            Some(known) if *known != origin => Err(Error::refused("origin_contradiction").with(block)),
            Some(_) => Ok(()),
            None if origins.order.len() + replay.records() >= replay.max_records() => Err(Error::refused("capacity_reached")),
            None => {
                origins.order.push(block.into());
                origins.by_block.insert(block.into(), origin);
                Ok(())
            }
        }
    }

    /// Whether an event may support a claim. For a layer 2 this is limited by the parent chain.
    ///
    /// # Errors
    /// When the network is not in the fleet.
    pub fn supports(&self, id: &str, block_hash: &str) -> Result<std::result::Result<Finality, Reason>> {
        let own: Support = self.get(id)?.supports(block_hash);
        let anchor = network(id)?.anchor;
        let (own, anchor) = match (own, anchor) {
            (Err(why), _) => return Ok(Err(why.into())),
            (Ok(f), None) => return Ok(Ok(f)),
            (Ok(f), Some(a)) => (f, a),
        };
        let Some(origin) = self.nets[id].1.by_block.get(block_hash) else { return Ok(Err("parent_block_unknown".into())) };
        let Some((parent, _)) = self.nets.get(anchor) else { return Ok(Err("parent_chain_not_configured".into())) };
        Ok(match parent.supports(&origin.hash) {
            Err(why) => Err(format!("parent_{why}")),
            Ok(_) if parent.canonical_at(origin.position) != Some(&origin.hash) => Err("parent_position_contradiction".into()),
            // Data on the parent is final only once the parent block is.
            Ok(Finality::Finalized) => Ok(own),
            Ok(Finality::Observed) => Ok(Finality::Observed),
        })
    }

    fn origins(&self) -> Value {
        let one = |o: &Origins| o.order.iter().map(|b| json!([b, {"position": o.by_block[b].position, "hash": o.by_block[b].hash}])).collect::<Vec<_>>();
        self.nets.iter().map(|(id, n)| json!([id, one(&n.1)])).collect::<Vec<_>>().into()
    }
    /// The state of every network, with the digests to record apart from it.
    ///
    /// # Errors
    /// Never for positions that this fleet accepted.
    pub fn checkpoint(&self) -> Result<(Saved, Expected)> {
        let networks: Vec<_> = self.nets.iter().map(|(id, n)| (id.clone(), n.0.checkpoint())).collect();
        let origins = self.origins();
        let expected = Expected { networks: networks.iter().map(|(id, c)| (id.clone(), c.digest.clone())).collect(), origins: digest(&origins)? };
        Ok((Saved { networks, origins: dsi_replay::canonical::canonical(&origins)? }, expected))
    }
    /// Continues from a saved fleet.
    ///
    /// # Errors
    /// When any part is not the one that was recorded.
    pub fn restore(saved: &Saved, expected: &Expected, max_records: usize) -> Result<Self> {
        let mismatch = |what: &str| Error::drift("checkpoint_digest_mismatch").with(what);
        let origins: Value = serde_json::from_str(&saved.origins).map_err(|_| mismatch("origins"))?;
        if digest(&origins)? != expected.origins {
            return Err(mismatch("origins"));
        }
        let mut nets = BTreeMap::new();
        for (id, c) in &saved.networks {
            let digest = expected.networks.get(id).ok_or_else(|| mismatch(id))?;
            nets.insert(id.clone(), (Replay::restore(&c.text, digest, id, max_records)?, Origins::default()));
        }
        if nets.len() != expected.networks.len() || nets.len() != saved.networks.len() {
            return Err(mismatch("networks"));
        }
        let mut fleet = Self { nets };
        let bad = || Error::refused("bad_checkpoint");
        for entry in origins.as_array().ok_or_else(bad)? {
            for pair in entry[1].as_array().ok_or_else(bad)? {
                let message = [("network", &entry[0]), ("op", &"origin".into()), ("block_hash", &pair[0]), ("origin", &pair[1])];
                fleet.apply(&Value::Object(message.map(|(k, v)| (k.to_string(), v.clone())).into_iter().collect::<Map<_, _>>()))?;
            }
        }
        Ok(fleet)
    }
}
