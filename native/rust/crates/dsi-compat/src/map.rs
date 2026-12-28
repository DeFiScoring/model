//! The reviewed map from capabilities to files of the website.
use std::collections::BTreeSet;
use std::hash::Hash;

use dsi_contracts::error::fail;
use dsi_contracts::{DsiError, Kind, Result, Value};

/// One capability and the files that belong to it.
#[derive(Clone, Debug)]
pub struct Capability {
    /// `INT-001` and so on.
    pub id: String,
    /// The issue in the website repository.
    pub website_issue: u64,
    /// The title.
    pub title: String,
    /// Where the title comes from.
    pub title_source: String,
    /// The paths of its files.
    pub artifacts: Vec<String>,
    /// Issues here that use it.
    pub consumers: Vec<u64>,
    /// Gaps that a person recorded.
    pub known_gaps: Vec<String>,
}

/// An open pull request of the website.
#[derive(Clone, Debug)]
pub struct PullRequest {
    /// Its number.
    pub number: u64,
    /// Its reviewed head.
    pub head: String,
}

/// A file that issues here cite and no capability owns.
#[derive(Clone, Debug)]
pub struct Related {
    /// The path.
    pub path: String,
    /// Issues here that use it.
    pub consumers: Vec<u64>,
}

/// A checked map.
#[derive(Clone, Debug)]
pub struct Map {
    /// `OWNER/NAME` of the website.
    pub repo: String,
    /// The pinned commit.
    pub baseline: String,
    /// The capabilities, in the order of the file.
    pub capabilities: Vec<Capability>,
    /// The open pull requests.
    pub pull_requests: Vec<PullRequest>,
    /// Other cited files.
    pub related: Vec<Related>,
    /// The licence record, as it is.
    pub licence: Value,
    /// Other interfaces, as they are.
    pub extra_interfaces: Vec<Value>,
}

fn malformed() -> DsiError {
    DsiError::new(Kind::Usage, "bad_map")
}
fn text(v: &Value, key: &str) -> Result<String> {
    v[key].as_str().map(str::to_owned).ok_or_else(malformed)
}
fn rows<'a>(v: &'a Value, key: &str) -> Result<&'a Vec<Value>> {
    v[key].as_array().ok_or_else(malformed)
}
fn numbers(v: &Value, key: &str) -> Result<Vec<u64>> {
    rows(v, key)?.iter().map(|n| n.as_u64().ok_or_else(malformed)).collect()
}
fn texts(v: &Value, key: &str) -> Result<Vec<String>> {
    rows(v, key)?.iter().map(|s| s.as_str().map(str::to_owned).ok_or_else(malformed)).collect()
}
fn repeats<T: Eq + Hash + Ord>(items: impl Iterator<Item = T>) -> bool {
    let mut seen = BTreeSet::new();
    !items.into_iter().all(|i| seen.insert(i))
}
fn is_id(s: &str) -> bool {
    s.len() == 7 && s.strip_prefix("INT-").is_some_and(|n| n.bytes().all(|b| b.is_ascii_digit()))
}

impl Map {
    /// Reads a map and refuses one that could hide a gap: a missing, repeated or surplus ID, or a repeated path.
    ///
    /// # Errors
    /// `usage` with the reason.
    pub fn new(v: &Value, count: usize) -> Result<Self> {
        let no = |code: &str, detail: &str| Err(DsiError::with(Kind::Usage, code, detail));
        if v["schema"] != "dsi.compat-map.v1" {
            return no("bad_map_schema", "");
        }
        let baseline = v["product"]["baseline"].as_str().unwrap_or_default().to_owned();
        if baseline.len() != 40 || !baseline.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return no("bad_baseline", "");
        }
        let (mut ids, mut issues, mut capabilities) = (BTreeSet::new(), BTreeSet::new(), Vec::new());
        for c in rows(v, "capabilities")? {
            let id = c["id"].as_str().unwrap_or_default().to_owned();
            if !is_id(&id) {
                return no("bad_capability_id", "");
            }
            if !ids.insert(id.clone()) {
                return no("duplicate_identifier", &id);
            }
            let Some(website_issue) = c["website_issue"].as_u64().filter(|n| *n > 0) else { return no("bad_website_issue", &id) };
            if !issues.insert(website_issue) {
                return no("duplicate_issue", &website_issue.to_string());
            }
            let artifacts = texts(c, "artifacts")?;
            if artifacts.is_empty() || repeats(artifacts.iter()) {
                return no("bad_artifacts", &id);
            }
            let known_gaps = if c["known_gaps"].is_null() { Vec::new() } else { texts(c, "known_gaps")? };
            let (title, title_source, consumers) = (text(c, "title")?, text(c, "title_source")?, numbers(c, "consumers")?);
            capabilities.push(Capability { id, website_issue, title, title_source, artifacts, consumers, known_gaps });
        }
        if let Some(id) = (1..=count).map(|i| format!("INT-{i:03}")).find(|id| !ids.contains(id)) {
            return no("missing_identifier", &id);
        }
        if ids.len() != count {
            return no("unexpected_identifier", "");
        }
        let mut pull_requests = Vec::new();
        for p in rows(v, "pull_requests")? {
            pull_requests.push(PullRequest { number: p["number"].as_u64().ok_or_else(malformed)?, head: text(p, "head")? });
        }
        if repeats(pull_requests.iter().map(|p| p.number)) {
            return no("duplicate_pull_request", "");
        }
        if !["unreviewed", "cleared", "refused"].contains(&v["licence"]["disposition"].as_str().unwrap_or_default()) {
            return no("bad_licence", "");
        }
        let mut related = Vec::new();
        for r in rows(v, "related")? {
            related.push(Related { path: text(r, "path")?, consumers: numbers(r, "consumers")? });
        }
        if repeats(related.iter().map(|r| &r.path)) {
            return no("duplicate_related_path", "");
        }
        let extra_interfaces = if v["extra_interfaces"].is_null() { Vec::new() } else { rows(v, "extra_interfaces")?.clone() };
        for x in &extra_interfaces {
            if x["implemented_by"].as_array().into_iter().flatten().any(|id| !id.as_str().is_some_and(|id| ids.contains(id))) {
                return fail(Kind::Usage, "unknown_identifier");
            }
        }
        let repo = text(&v["product"], "repo")?;
        Ok(Self { repo, baseline, capabilities, pull_requests, related, licence: v["licence"].clone(), extra_interfaces })
    }
}
