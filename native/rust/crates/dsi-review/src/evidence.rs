//! What stands behind a patch, by kind, and what is still missing. A passing test, a model's opinion, an independent
//! agent's review and a person's approval are different things. This keeps them apart when the evidence goes to the next
//! reader, and never adds them up to a "yes".
use crate::candidate::Candidate;
use crate::office::{Office, id_of};
use crate::receipt::{signed, verdict_digest};
use crate::verify::{Others, REQUIRED_REVIEWS, Reviews, review_problem};
use dsi_authority::ledger::Ledger;
use dsi_contracts::digest;
use dsi_contracts::error::Result;
use dsi_policy::decision::Request;
use serde_json::{Value, json};
use std::collections::{BTreeSet, HashSet};

/// The kinds of evidence and what each one means.
pub const KINDS: [(&str, &str); 5] = [
    ("automated-test", "A registered verifier ran it and signed the receipt."),
    ("model-review", "A model says so. No proof of who, or not independent. It counts for nothing."),
    ("independent-agent-review", "Signed by a registered model or tool that is neither author nor verifier."),
    ("human-review", "Signed by a registered person who is neither author nor verifier. A review, not an approval."),
    ("human-approval", "Signed by a registered owner for this exact submission. Only the authority can say so."),
];

/// Everything that is known about one candidate.
pub struct Evidence<'a> {
    /// The patch.
    pub candidate: &'a Candidate,
    /// Signed receipts. The first one is the main one.
    pub receipts: &'a [Value],
    /// Signed reviews. They are checked again here and not taken from the receipt.
    pub reviews: &'a Reviews,
    /// `{ id, role, kind }` of the writer.
    pub author: &'a Value,
    /// The ledger and the `pr_submit` request of this patch. The ledger is asked. What a caller says counts for nothing.
    pub approval: Option<(&'a Ledger<'a>, &'a Request)>,
}
struct Good {
    identity: String,
    verdict: String,
    verifier: String,
    mark: String,
}

/// The report `dsi.evidence-report.v1`. Even a complete one says `qualified: false`, because all identities are synthetic.
pub fn evidence_report(e: &Evidence, office: &Office) -> Result<Value> {
    let (subject, author) = (e.candidate.digest(), id_of(e.author));
    let writer = office.identity(author);
    let item = |kind: &str, by: Option<&str>, code: Option<&str>, digest: Option<String>| json!({ "kind": kind, "by": by, "counts": code.is_none(), "code": code, "digest": digest });
    let (mut items, mut missing, mut good) = (vec![], BTreeSet::new(), Vec::<Good>::new());
    for x in e.receipts {
        let r = &x["receipt"];
        let key = signed(x, office).and_then(|k| {
            if r["subject"]["kind"] != "patch" || r["subject"]["digest"] != subject {
                Err("receipt_for_another_patch")
            } else if r["author"]["id"] != author {
                Err("receipt_names_another_author")
            } else {
                Ok(k)
            }
        });
        let key = match key {
            Ok(k) => k,
            Err(why) => {
                items.push(item("automated-test", None, Some(why), None));
                continue;
            }
        };
        let by = id_of(&r["verifier"]);
        let me = office.identity(by);
        let why = if me.is_none() || writer.is_none() {
            Some("identity_not_registered")
        } else if me == writer {
            Some("verifier_is_author")
        } else if office.withdrawn(by, Some(key.keyid))? {
            Some("identity_withdrawn")
        } else {
            match r["result"].as_str() {
                Some("passed") => None,
                Some("failed") => Some("verification_failed"),
                _ => Some("verification_incomplete"),
            }
        };
        items.push(item("automated-test", Some(by), why, Some(digest(x)?)));
        if let (None, Some(identity)) = (why, me) {
            good.push(Good { identity, verdict: verdict_digest(r)?, verifier: by.to_owned(), mark: key.mark });
        }
    }
    let first = good.first();
    if first.is_none() {
        missing.insert("automated-test");
    }
    // Two receipts from one verifier are one opinion.
    let reproduced = first.is_some_and(|f| good.iter().any(|g| g.identity != f.identity && g.verdict == f.verdict));
    if !reproduced {
        missing.insert("second-verifier");
    }
    if first.is_some_and(|f| good.iter().any(|g| g.verdict != f.verdict)) {
        missing.insert("verifiers-disagree");
    }

    let taken: HashSet<String> = good.iter().flat_map(|g| [g.mark.clone(), g.identity.clone()]).collect();
    let mut others = Others { author, verifier: first.map_or(author, |g| &g.verifier), taken };
    let mut person = false;
    for (id, role) in REQUIRED_REVIEWS {
        let Some(x) = e.reviews.get(id) else {
            missing.insert(id);
            continue;
        };
        let why = review_problem(Some(x), role, subject, office, &mut others)?;
        let by = &x["decision"]["decided_by"];
        let known = Some(id_of(by)).filter(|n| office.trust.principal(n).is_some());
        // A valid objection is worth as much as a valid yes.
        let kind = match why {
            None | Some("review_rejected") if by["kind"] == "human" => "human-review",
            None | Some("review_rejected") => "independent-agent-review",
            _ => "model-review",
        };
        items.push(item(kind, known, why, if why.is_none() { Some(digest(x)?) } else { None }));
        if why.is_some() {
            missing.insert(id);
        }
        person |= why.is_none() && kind == "human-review";
    }
    if !person {
        missing.insert("human-review");
    }
    let approved = e.approval.is_some_and(|(l, r)| r.operation == "pr_submit" && r.patch_digest.as_deref() == Some(subject) && l.standing(Some(r)).is_none());
    if approved {
        items.push(item("human-approval", None, None, None));
    } else {
        missing.insert("human-approval");
    }
    Ok(json!({
        "schema": "dsi.evidence-report.v1", "repo": e.candidate.repo(), "base_sha": e.candidate.base_sha(), "candidate_digest": subject,
        "verdict_digest": first.map(|g| &g.verdict), "reproduced": reproduced, "evidence": items, "missing": missing, "qualified": false,
    }))
}

/// What a second verifier needs to repeat the verdict from a clean checkout. It holds digests and the exact revision, never
/// the plan: the plan goes to the verifier by another way, so that the author cannot read it here.
pub fn handoff(report: &Value, task: &Value, plan: &Value, runner_digest: &str) -> Result<Value> {
    let t = &task["target"];
    if report["schema"] != "dsi.evidence-report.v1" || t["repo"] != report["repo"] || t["base_sha"] != report["base_sha"] {
        return crate::no("handoff_does_not_match");
    }
    Ok(json!({
        "schema": "dsi.verification-handoff.v1", "repo": report["repo"], "base_sha": report["base_sha"], "task_id": task["id"],
        "candidate_digest": report["candidate_digest"], "expected_verdict_digest": report["verdict_digest"],
        "inputs": { "task": digest(task)?, "plan": digest(plan)?, "runner": runner_digest }, "missing": report["missing"], "qualified": false,
    }))
}
