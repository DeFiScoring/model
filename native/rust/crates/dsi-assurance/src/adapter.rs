//! Turns a dossier view (`dsi.dossier-view.v1`, #19 and #117) into deployment
//! records.
//!
//! A dossier says what a contract relies on. It has no field for the hash of the
//! code, for the kind of proxy or for the name in the source. Those stay unknown
//! here, so a claim about such a contract is `unverified` until a person adds a
//! reviewed record. Nothing is guessed from a label or an address.
use crate::records::Record;
use crate::{Error, Result};
use dsi_replay::canonical::compare;
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

/// Links along which a failure of the object can reach the subject.
const RELIES_ON: [&str; 12] = [
    "implemented_by",
    "governed_by",
    "administered_by",
    "priced_by",
    "reads_from",
    "bridged_through",
    "wraps",
    "links_library",
    "accepts_collateral",
    "lends",
    "traded_on",
    "relies_on_service",
];

/// The part of the view that is read here. The view belongs to #19, so other fields pass.
#[derive(Deserialize)]
struct View {
    schema: String,
    entities: Vec<Entity>,
    claims: Vec<Claim>,
}
#[derive(Deserialize)]
struct Entity {
    id: String,
}
#[derive(Deserialize)]
struct Claim {
    subject: String,
    predicate: String,
    object: Object,
    known_at: String,
    root_source_ids: Vec<String>,
}
#[derive(Deserialize)]
struct Object {
    entity: Option<String>,
}

/// One deployment record for each entity that relies on something or that something relies on, sorted by id.
///
/// `deployed_at` gives the time of each entity. A dossier counts in blocks, and only its caller can turn a block into a time.
///
/// # Errors
/// When this is not a dossier view, or an entity has no time or no source.
pub fn deployments(view: &Value, deployed_at: &BTreeMap<String, String>) -> Result<Vec<Value>> {
    let v = View::deserialize(view).ok().filter(|v| v.schema == "dsi.dossier-view.v1").ok_or(Error::usage("dossier_view_required"))?;
    let known: BTreeSet<&str> = v.entities.iter().map(|e| e.id.as_str()).collect();
    #[derive(Default)]
    struct Found<'a> {
        depends_on: BTreeSet<&'a str>,
        evidence: BTreeSet<&'a str>,
        known_at: Option<(i64, &'a str)>,
    }
    let mut found: BTreeMap<&str, Found<'_>> = BTreeMap::new();
    for c in v.claims.iter().filter(|c| RELIES_ON.contains(&c.predicate.as_str())) {
        let to = c
            .object
            .entity
            .as_deref()
            .filter(|e| known.contains(e) && known.contains(c.subject.as_str()))
            .ok_or_else(|| Error::usage("entity_unknown").with(c.subject.clone()))?;
        let at = (dsi_replay::evidence::instant(&c.known_at).map_err(|_| Error::usage("bad_time"))?, c.known_at.as_str());
        found.entry(&c.subject).or_default().depends_on.insert(to);
        for id in [c.subject.as_str(), to] {
            let f = found.entry(id).or_default();
            f.evidence.extend(c.root_source_ids.iter().map(String::as_str));
            // The record holds everything that this view links to it, so it was known when the last link was.
            f.known_at = f.known_at.max(Some(at));
        }
    }
    let mut out = vec![];
    for (id, f) in &found {
        let effective_at = deployed_at.get(*id).ok_or_else(|| Error::refused("deployment_time_required").with(*id))?;
        let known_at = f.known_at.map(|t| t.1);
        let record = json!({"kind": "deployment", "id": id, "revision": 1, "effective_at": effective_at, "known_at": known_at, "evidence": f.evidence,
            "proxy": "unknown", "component": null, "code_hash": null, "depends_on": f.depends_on});
        Record::read(&record)?;
        out.push(((*id).to_owned(), record));
    }
    out.sort_by(|a, b| compare(&a.0, &b.0));
    Ok(out.into_iter().map(|x| x.1).collect())
}
