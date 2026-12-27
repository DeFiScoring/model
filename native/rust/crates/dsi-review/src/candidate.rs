//! A candidate patch: complete new content for each file, on one pinned base. Its digest covers repository, base, paths,
//! modes and bytes, so any change to one of them is a different candidate.
use crate::no;
use dsi_contracts::error::Result;
use dsi_contracts::{compare, digest, sha256};
use dsi_isolation::tree::Change;
use dsi_policy::paths::check_relative_path;
use dsi_policy::shapes::{has_exact_keys, is_repo, is_revision};
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};

/// Files and bytes of the largest candidate.
pub const LIMITS: (usize, usize) = (50, 524_288);
/// The verifier's own files go here. A candidate may not touch it.
pub const VERIFIER_DIR: &str = ".dsi-verify/";

/// A checked candidate. Nothing can change it afterwards.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Candidate {
    repo: String,
    base_sha: String,
    files: Vec<Change>,
    digest: String,
}
impl Candidate {
    /// From the screened output of a job.
    pub fn new(repo: &str, base_sha: &str, mut files: Vec<Change>) -> Result<Self> {
        if !is_repo(repo) {
            return no("candidate_repo_invalid");
        }
        if !is_revision(base_sha) {
            return no("candidate_base_not_pinned");
        }
        if files.is_empty() {
            return no("candidate_empty");
        }
        let bytes: usize = files.iter().filter_map(|f| f.now.as_ref()).map(|(c, _)| c.len()).sum();
        if files.len() > LIMITS.0 || bytes > LIMITS.1 {
            return no("candidate_too_large");
        }
        let mut seen = HashSet::new();
        for f in &files {
            if check_relative_path(&f.path).is_some() {
                return no("candidate_path_refused");
            }
            // Two names that differ only in case are one file on some systems.
            if !seen.insert(f.path.to_lowercase()) {
                return no("candidate_path_duplicate");
            }
            if f.now.as_ref().is_some_and(|(c, _)| c.contains('\0')) {
                return no("candidate_not_text");
            }
        }
        files.sort_by(|a, b| compare(&a.path, &b.path));
        let list = files.iter().map(|f| {
            let mut v = f.to_value();
            v["digest"] = f.now.as_ref().map(|(c, _)| sha256(c.as_bytes())).into();
            if let Some(m) = v.as_object_mut() {
                m.remove("content");
            }
            v
        });
        let digest = digest(&json!({ "schema": "dsi.candidate.v1", "repo": repo, "base_sha": base_sha, "files": list.collect::<Vec<_>>() }))?;
        Ok(Self { repo: repo.to_owned(), base_sha: base_sha.to_owned(), files, digest })
    }
    /// Reads `{ schema, repo, base_sha, files: [{ path, mode, content }] }`.
    pub fn from_value(v: &Value) -> Result<Self> {
        let list = v["files"].as_array().filter(|_| has_exact_keys(v, &["schema", "repo", "base_sha", "files"]) && v["schema"] == "dsi.candidate.v1");
        let Some(list) = list else {
            return no("candidate_malformed");
        };
        let mut files = vec![];
        for f in list {
            let now = match (f["mode"].as_str(), f["content"].as_str()) {
                (None, None) if f["mode"].is_null() && f["content"].is_null() => None,
                (Some(m @ ("100644" | "100755")), Some(c)) => Some((c.to_owned(), m == "100755")),
                _ => return no("candidate_file_malformed"),
            };
            match f["path"].as_str().filter(|_| has_exact_keys(f, &["path", "mode", "content"])) {
                Some(p) => files.push(Change { path: p.to_owned(), now }),
                None => return no("candidate_file_malformed"),
            }
        }
        let text = |k: &str| v[k].as_str().unwrap_or_default();
        Self::new(text("repo"), text("base_sha"), files)
    }
    /// What [`Candidate::from_value`] reads.
    #[must_use]
    pub fn to_value(&self) -> Value {
        json!({ "schema": "dsi.candidate.v1", "repo": self.repo, "base_sha": self.base_sha, "files": self.files.iter().map(Change::to_value).collect::<Vec<_>>() })
    }
    /// `owner/name`.
    #[must_use]
    pub fn repo(&self) -> &str {
        &self.repo
    }
    /// The full commit ID.
    #[must_use]
    pub fn base_sha(&self) -> &str {
        &self.base_sha
    }
    /// The changes in the order of their paths.
    #[must_use]
    pub fn files(&self) -> &[Change] {
        &self.files
    }
    /// Names this candidate in reviews, receipts and approvals.
    #[must_use]
    pub fn digest(&self) -> &str {
        &self.digest
    }
}

/// Lines that are in `to` more often than in `from`. A moved line is not counted.
#[must_use]
pub fn added_lines<'a>(from: &str, to: &'a str) -> Vec<&'a str> {
    let mut have: HashMap<&str, usize> = HashMap::new();
    for l in from.split('\n') {
        *have.entry(l).or_default() += 1;
    }
    let mut out = vec![];
    for l in to.split('\n') {
        match have.get_mut(l) {
            Some(n) if *n > 0 => *n -= 1,
            _ => out.push(l),
        }
    }
    out
}
