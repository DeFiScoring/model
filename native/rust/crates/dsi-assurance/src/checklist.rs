//! Defensive review questions with pinned citations, and what evidence is
//! missing. No item asks for a call to a live contract.
use crate::{Error, Result};
use dsi_replay::evidence::instant;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// A file of a public standard or library at one commit.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    /// Its address.
    pub repository: String,
    /// The commit.
    pub commit: String,
    /// The file.
    pub path: String,
    /// When a person or an agent last read it.
    pub last_verified: String,
}
/// One question.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Item {
    /// Its name.
    pub id: String,
    /// The part of the review.
    pub area: String,
    /// What to ask.
    pub question: String,
    /// The kinds of evidence that answer it.
    pub evidence: Vec<String>,
    /// Why it matters.
    pub why: String,
    /// Keys of [`Checklist::sources`]. Empty when the question is a judgment.
    pub sources: Vec<String>,
}
/// All questions.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Checklist {
    /// `dsi-assurance-checklist/1`.
    pub schema: String,
    /// Citations by key.
    pub sources: BTreeMap<String, Source>,
    /// The questions.
    pub items: Vec<Item>,
}
/// Reads the list that is part of this crate.
///
/// # Errors
/// When the data file is damaged.
pub fn checklist() -> Result<Checklist> {
    serde_json::from_str(include_str!("../data/checklist.v1.json")).map_err(|_| Error::drift("checklist_damaged"))
}

/// Evidence that is missing or cannot be used.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Gap {
    /// The question.
    pub item: String,
    /// The part of the review.
    pub area: String,
    /// The kind of evidence.
    pub evidence: String,
    /// `missing`, `never_verified`, `verified_after_as_of` or `stale`.
    pub state: &'static str,
    /// The time that was given.
    pub last_verified: Option<String>,
    /// What to ask.
    pub question: String,
    /// Citations of the question.
    pub citations: Vec<Source>,
}
/// All gaps of one contract.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Report {
    /// `dsi-assurance-gaps/1`.
    pub schema: &'static str,
    /// The contract.
    pub deployment_id: String,
    /// The moment of the report.
    pub as_of: String,
    /// How many pieces of evidence were looked for.
    pub checked: usize,
    /// What is missing.
    pub gaps: Vec<Gap>,
    /// What an empty list means.
    pub note: &'static str,
}
/// Lists evidence that is missing, old, or was never verified. `held` maps a kind of evidence to the time of its last check.
///
/// # Errors
/// When the age is zero, a time is malformed, or no question asks for a kind of evidence that is held.
pub fn gap_report(deployment_id: &str, held: &BTreeMap<String, Option<String>>, as_of: &str, max_age_days: u32) -> Result<Report> {
    let time = |t: &str| instant(t).map_err(|_| Error::usage("bad_time"));
    if max_age_days == 0 {
        return Err(Error::usage("max_age_required"));
    }
    let (list, now) = (checklist()?, time(as_of)?);
    if let Some(k) = held.keys().find(|k| !list.items.iter().any(|i| i.evidence.contains(k))) {
        return Err(Error::usage("unknown_evidence").with(k.clone()));
    }
    let mut gaps = vec![];
    for (item, evidence) in list.items.iter().flat_map(|i| i.evidence.iter().map(move |e| (i, e))) {
        let at = held.get(evidence);
        let state = match at {
            None => "missing",
            Some(None) => "never_verified",
            Some(Some(t)) => match now - time(t)? {
                age if age < 0 => "verified_after_as_of",
                age if age > i64::from(max_age_days) * 86_400_000 => "stale",
                _ => continue,
            },
        };
        let citations = item.sources.iter().map(|s| list.sources.get(s).cloned().ok_or(Error::drift("checklist_damaged"))).collect::<Result<_>>()?;
        gaps.push(Gap {
            item: item.id.clone(),
            area: item.area.clone(),
            evidence: evidence.clone(),
            state,
            last_verified: at.cloned().flatten(),
            question: item.question.clone(),
            citations,
        });
    }
    let note = "An empty list means that evidence is on file. It does not mean that the protocol is safe.";
    Ok(Report {
        schema: "dsi-assurance-gaps/1",
        deployment_id: deployment_id.into(),
        as_of: as_of.into(),
        checked: list.items.iter().map(|i| i.evidence.len()).sum(),
        gaps,
        note,
    })
}
