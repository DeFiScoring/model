//! The handoff to a person: a deterministic draft pull request with its evidence. It is ready only when a registered
//! verifier signed a complete pass for exactly these bytes. Building one makes no network call.
use crate::candidate::Candidate;
use crate::office::{Office, id_of};
use crate::pattern::{regex, space};
use crate::receipt::{signed, verdict_digest};
use crate::verify::REQUIRED_REVIEWS;
use crate::{Finding, list, no};
use dsi_contracts::digest;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::time::utc_millis;
use dsi_policy::redaction::redact;
use regex::Regex;
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::fmt::Write;
use std::sync::LazyLock;

/// An older receipt no longer counts.
pub const RECEIPT_MAX_AGE_MS: i64 = 86_400_000;
/// The checks that every receipt has to hold, besides [`REQUIRED_REVIEWS`].
pub const REQUIRED_CHECKS: [&str; 8] = [
    "candidate.applies",
    "scope.write",
    "scope.protected",
    "dependencies.unchanged",
    "tests.integrity",
    "redaction.scan",
    "holdout.isolation",
    "security.rules",
];

/// Everything that a draft is made of.
#[derive(Clone)]
pub struct Parts {
    /// The valid task.
    pub task: Value,
    /// The patch.
    pub candidate: Candidate,
    /// The signed receipt.
    pub envelope: Value,
    /// What the verifier listed for the person.
    pub risks: Vec<Finding>,
    /// One line.
    pub title: String,
    /// Why the change is made.
    pub rationale: String,
    /// How to see the effect.
    pub reproduction: String,
    /// How to undo it.
    pub rollback: String,
    /// `owner/name` of the target.
    pub repo: String,
    /// The branch that the draft is for.
    pub base_branch: String,
}
/// A draft. It is deterministic, so two people get the same digest from the same parts.
#[derive(Clone, Debug)]
pub struct Bundle {
    /// The record `dsi.pr-bundle.v1` that the digest covers.
    pub content: Value,
    /// Names the draft in an approval.
    pub digest: String,
    /// Why it must not be submitted. Empty when it may be shown to a person for approval.
    pub blockers: Vec<String>,
}
impl Bundle {
    /// A field of the content.
    #[must_use]
    pub fn text(&self, field: &str) -> &str {
        self.content[field].as_str().unwrap_or_default()
    }
    /// True when nothing is missing. It still needs an approval.
    #[must_use]
    pub fn ready(&self) -> bool {
        self.blockers.is_empty()
    }
}

static CLOSES: LazyLock<Regex> = LazyLock::new(|| regex(r"(?i)\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(:?\s+)(#|https?:|[0-9A-Za-z_.-]+/[0-9A-Za-z_.-]+#)"));
static HEADING: LazyLock<Regex> = LazyLock::new(|| regex(r"(?m)^(#{1,6})\s"));

/// Free text of an agent: refuses secrets, and stops mentions, closing keywords, HTML and markup that hides content.
fn prose(name: &str, value: &str, most: usize) -> Result<String> {
    let bad = |kind, code: &str| Err(DsiError::with(kind, code, name));
    if value.len() > most || value.trim_matches(space).is_empty() {
        return bad(Kind::Usage, "bundle_text_invalid");
    }
    if !redact(value).findings.is_empty() {
        return bad(Kind::Refused, "bundle_text_sensitive");
    }
    if value.bytes().any(|b| !matches!(b, b'\n' | 0x20..=0x7e)) || (name == "title" && value.contains('\n')) {
        return bad(Kind::Usage, "bundle_text_invalid");
    }
    let mut out = String::new();
    let mut c = value.trim_matches(space).chars().peekable();
    while let Some(x) = c.next() {
        match x {
            '<' => out.push_str("&lt;"),
            '@' if c.peek().is_some_and(char::is_ascii_alphanumeric) => out.push_str("@ "),
            _ => out.push(x),
        }
    }
    let out = CLOSES.replace_all(&out, "${1}${2}issue ${3}");
    Ok(HEADING.replace_all(&out, r"\${1} ").into_owned())
}

/// Codes that keep this evidence from being submitted.
fn blockers(p: &Parts, office: &Office) -> Result<Vec<String>> {
    let key = match signed(&p.envelope, office) {
        Ok(k) => k,
        Err(why) => return Ok(vec![why.to_owned()]),
    };
    let (r, c) = (&p.envelope["receipt"], &p.candidate);
    let mut out = BTreeSet::new();
    let mut add = |hit: bool, code: &str| {
        if hit {
            out.insert(code.to_owned());
        }
    };
    let checks = r["checks"].as_array().map(Vec::as_slice).unwrap_or_default();
    let task = Value::from(digest(&p.task)?);
    let target = p.repo.as_str();
    let (author, verifier) = (id_of(&r["author"]), id_of(&r["verifier"]));
    add(r["subject"]["kind"] != "patch" || r["subject"]["digest"] != c.digest(), "receipt_for_another_patch");
    add(r["task_id"] != p.task["id"] || !r["input_digests"].as_array().is_some_and(|l| l.contains(&task)), "receipt_for_another_task");
    add(r["repo"] != target || c.repo() != target || p.task["target"]["repo"] != target, "wrong_repository");
    add(r["base_sha"] != c.base_sha() || p.task["target"]["base_sha"] != c.base_sha(), "wrong_base");
    let same = matches!((office.identity(author), office.identity(verifier)), (Some(a), Some(b)) if a == b);
    add(r["independent"] != true || author == verifier || same, "not_independent");
    if let Some(x) = r["result"].as_str().filter(|x| *x != "passed") {
        add(true, &format!("verification_{x}"));
    }
    for id in REQUIRED_CHECKS.into_iter().chain(REQUIRED_REVIEWS.map(|(id, _)| id)) {
        let ok = checks.iter().rfind(|x| x["id"] == id).is_some_and(|x| x["outcome"] == "passed" && x["required"] == true);
        add(!ok, &format!("check_{}", id.replace('.', "_")));
    }
    // An optional case may fail to run, but the person must see a complete record first.
    add(checks.iter().any(|x| x["outcome"] != "passed"), "checks_not_all_passed");
    add(!checks.iter().any(|x| x["required"] == true && x["id"].as_str().is_some_and(|i| i.starts_with("case."))), "no_regression_case");
    let age = r["finished_at"].as_str().and_then(utc_millis).map(|t| office.now.saturating_sub(t));
    add(!age.is_some_and(|a| (0..=RECEIPT_MAX_AGE_MS).contains(&a)), "receipt_not_current");
    let mut out: Vec<String> = out.into_iter().collect();
    // Asked again here: somebody can leave between the verification and the submission.
    if office.withdrawn(verifier, Some(key.keyid))? || office.withdrawn(author, None)? {
        out.push("identity_withdrawn".to_owned());
    }
    // The verifier recorded which risks it found. A shorter list is not accepted.
    let risks = Value::from(digest(&list(&p.risks))?);
    if out.is_empty() && !r["output_digests"].as_array().is_some_and(|l| l.contains(&risks)) {
        out.push("risks_do_not_match_receipt".to_owned());
    }
    Ok(out)
}

fn is_branch(s: &str) -> bool {
    s.len() <= 100
        && s.starts_with(|c: char| c.is_ascii_alphanumeric())
        && s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'/' | b'-'))
        && !s.contains("..")
}

/// The draft for these parts. Only its blockers depend on the time and on who was withdrawn.
pub fn build_bundle(p: &Parts, office: &Office) -> Result<Bundle> {
    if !is_branch(&p.base_branch) {
        return Err(DsiError::new(Kind::Usage, "bundle_target_invalid"));
    }
    let blockers = blockers(p, office)?;
    let c = &p.candidate;
    let r = blockers.first().is_none_or(|b| b != "receipt_malformed").then(|| &p.envelope["receipt"]);
    let texts = [("title", &p.title, 120), ("rationale", &p.rationale, 4000), ("reproduction", &p.reproduction, 4000), ("rollback", &p.rollback, 2000)];
    let [title, rationale, reproduction, rollback] = texts.map(|(n, v, most)| prose(n, v, most));
    let title = title?;

    let mut body = format!("## Change\n\n{}\n\n## Files\n\n", rationale?);
    let line = |body: &mut String, text: std::fmt::Arguments| {
        // Writing to a string cannot fail.
        let _ = writeln!(body, "- {text}");
    };
    for f in c.files() {
        let what = match &f.now {
            None => " (deleted)",
            Some((_, true)) => " (executable)",
            Some(_) => "",
        };
        line(&mut body, format_args!("`{}`{what}", f.path));
    }
    let _ = write!(body, "\n## Reproduction\n\n{}\n\n## Evidence\n\n", reproduction?);
    line(&mut body, format_args!("Base: `{}`", c.base_sha()));
    line(&mut body, format_args!("Patch digest: `{}`", c.digest()));
    if let Some(r) = r {
        let n = &r["counts"];
        line(&mut body, format_args!("Receipt: `{}`", digest(&p.envelope)?));
        line(&mut body, format_args!("Verdict digest: `{}`", verdict_digest(r)?));
        line(&mut body, format_args!("Checks: {} passed, {} failed, {} skipped, {} not run", n["passed"], n["failed"], n["skipped"], n["not_run"]));
        line(&mut body, format_args!("Author: `{}`. Verifier: `{}`", id_of(&r["author"]), id_of(&r["verifier"])));
    } else {
        line(&mut body, format_args!("No valid receipt"));
    }
    body.push_str("\n## Open risks\n\n");
    let limitations = r.and_then(|r| r["limitations"].as_array()).map(Vec::as_slice).unwrap_or_default();
    for x in &p.risks {
        line(&mut body, format_args!("`{}`: {}", x.path.as_deref().unwrap_or("-"), x.code.replace('_', " ")));
    }
    for l in limitations {
        line(&mut body, format_args!("{}", l.as_str().unwrap_or_default()));
    }
    if p.risks.is_empty() && limitations.is_empty() {
        line(&mut body, format_args!("None recorded"));
    }
    let _ = write!(body, "\n## Rollback\n\n{}\n\n---\n\nDraft prepared by DSI. A person must review it. It approves nothing.", rollback?);

    let task: String = p.task["id"].as_str().unwrap_or_default().chars().map(|c| if c.is_ascii_alphanumeric() || c == '.' { c } else { '-' }).collect();
    let Some(short) = c.digest().get(..12) else { return no("candidate_malformed") };
    let content = json!({
        "schema": "dsi.pr-bundle.v1", "repo": p.repo, "base_branch": p.base_branch, "base_sha": c.base_sha(), "head_branch": format!("dsi/{task}/{short}"),
        "draft": true, "title": title, "body": body, "candidate_digest": c.digest(),
        "receipt_digest": if p.envelope.is_null() { None } else { Some(digest(&p.envelope)?) },
    });
    Ok(Bundle { digest: digest(&content)?, content, blockers })
}
