//! Independent verification of a candidate patch.
//!
//! Expected results stay outside the jail. A case passes only if the exact expected output appears, so a patch that exits
//! early with code 0 fails.
use crate::candidate::{Candidate, VERIFIER_DIR};
use crate::checks::{self, Input};
use crate::office::{Office, id_of};
use crate::pattern::space;
use crate::receipt::sign_receipt;
use crate::{Finding, list, no};
use dsi_contracts::contract::assert_contract;
use dsi_contracts::digest;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::time::{utc_millis, utc_text};
use dsi_isolation::leased::{Desk, Place, Who};
use dsi_isolation::limits::Limits;
use dsi_isolation::runner::{Jail, RunOptions, Status};
use dsi_isolation::tree::{Change, read_revision};
use dsi_policy::approval::{decision_signature_valid, is_signed_decision};
use dsi_policy::paths::check_relative_path;
use dsi_policy::shapes::{as_integer, has_exact_keys, is_id, strings};
use dsi_policy::signing::{SigningKey, public_key_text};
use dsi_policy::trust::Trust;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::path::Path;

/// The reviews that every patch needs, and the role that signs each.
pub const REQUIRED_REVIEWS: [(&str, &str); 2] = [("review.code", "independent-code-reviewer"), ("review.security", "security-reviewer")];
/// Signed reviews by the names in [`REQUIRED_REVIEWS`].
pub type Reviews = BTreeMap<String, Value>;

struct Case {
    id: String,
    /// It misses its expectation on the base and meets it on the candidate. Otherwise it meets it on both.
    regression: bool,
    argv: Vec<String>,
    required: bool,
    exit_code: i64,
    stdout: String,
}
/// The verifier's own cases. The writer never sees them.
pub struct Plan {
    canary: String,
    repeats: usize,
    files: Vec<Change>,
    cases: Vec<Case>,
    digest: String,
}
impl Plan {
    /// Reads `{ id, canary, repeats, files: [{ path, content }], cases: [{ id, kind, argv, required, expect: { exit_code, stdout } }] }`.
    /// Kind `regression` must miss its expectation on the base and meet it on the candidate. `preserve` must meet it on both.
    pub fn from_value(v: &Value) -> Result<Self> {
        let plan = || -> Option<Self> {
            let canary = v["canary"].as_str()?;
            let repeats = as_integer(&v["repeats"]).filter(|n| (2..=10).contains(n))?;
            let good = has_exact_keys(v, &["id", "canary", "repeats", "files", "cases"]) && is_id(v["id"].as_str()?) && canary.len() >= 16;
            let file = |f: &Value| {
                let path = f["path"].as_str()?;
                let good = has_exact_keys(f, &["path", "content"]) && check_relative_path(path).is_none() && path.starts_with(VERIFIER_DIR);
                good.then_some(Change { path: path.to_owned(), now: Some((f["content"].as_str()?.to_owned(), false)) })
            };
            let files = v["files"].as_array()?.iter().map(file).collect::<Option<Vec<_>>>()?;
            let mut ids = HashSet::new();
            let case = |c: &Value| {
                let id = c["id"].as_str()?;
                let named = id.len() <= 64
                    && id.starts_with(|c: char| c.is_ascii_lowercase())
                    && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-');
                let stdout = c["expect"]["stdout"].as_str()?;
                let good = has_exact_keys(c, &["id", "kind", "argv", "required", "expect"])
                    && named
                    && ids.insert(id.to_owned())
                    && has_exact_keys(&c["expect"], &["exit_code", "stdout"])
                    // Without output to compare, any program that exits 0 would pass.
                    && !stdout.trim_matches(space).is_empty();
                let regression = match c["kind"].as_str()? {
                    "regression" => true,
                    "preserve" => false,
                    _ => return None,
                };
                good.then_some(Case {
                    id: id.to_owned(),
                    regression,
                    argv: strings(&c["argv"])?.into_iter().map(str::to_owned).collect(),
                    required: c["required"].as_bool()?,
                    exit_code: as_integer(&c["expect"]["exit_code"])?,
                    stdout: stdout.to_owned(),
                })
            };
            let cases = v["cases"].as_array().filter(|l| l.len() <= 100)?.iter().map(case).collect::<Option<Vec<_>>>()?;
            // The mark shows up when somebody copies the files.
            let marked = files.is_empty() || files.iter().any(|f| f.now.as_ref().is_some_and(|(c, _)| c.contains(canary)));
            // A patch without a case that fails before and passes after shows no effect.
            let shows = cases.iter().any(|c| c.required && c.regression);
            (good && marked && shows).then_some(Self {
                canary: canary.to_owned(),
                repeats: usize::try_from(repeats).ok()?,
                files,
                cases,
                digest: digest(v).ok()?,
            })
        };
        plan().ok_or_else(|| DsiError::new(Kind::Refused, "verification_plan_invalid"))
    }
    /// Texts that only somebody who saw the plan can know.
    pub(crate) fn marks(&self) -> Vec<&str> {
        let long = self.cases.iter().map(|c| c.stdout.trim_matches(space)).filter(|s| s.encode_utf16().count() >= 24);
        std::iter::once(self.canary.as_str()).chain(long).collect()
    }
}

/// The people and keys that a review has to be independent of.
pub(crate) struct Others<'a> {
    pub author: &'a str,
    pub verifier: &'a str,
    /// Identities and keys that already spoke for this patch. One person cannot be both reviewers, or verifier too.
    pub taken: HashSet<String>,
}
/// Why a review does not count, or None. An error means that the authority could not be asked.
pub(crate) fn review_problem(envelope: Option<&Value>, role: &str, subject: &str, office: &Office, o: &mut Others) -> Result<Option<&'static str>> {
    let Some(e) = envelope else { return Ok(Some("review_missing")) };
    if !is_signed_decision(e) {
        return Ok(Some("review_malformed"));
    }
    let d = &e["decision"];
    let by = id_of(&d["decided_by"]);
    if d["decided_by"]["role"] != role || !office.is(&d["decided_by"]) {
        return Ok(Some("reviewer_not_registered"));
    }
    let (Some(me), Some(author), Some(verifier)) = (office.identity(by), office.identity(o.author), office.identity(o.verifier)) else {
        return Ok(Some("identity_not_registered"));
    };
    if me == author || me == verifier {
        return Ok(Some("reviewer_not_independent"));
    }
    for id in [by, o.author, o.verifier] {
        if office.withdrawn(id, None)? {
            return Ok(Some("identity_withdrawn"));
        }
    }
    let Some(key) = office.signer(by, |k| decision_signature_valid(e, k)) else {
        return Ok(Some("review_signature"));
    };
    if office.withdrawn(by, Some(key.keyid))? {
        return Ok(Some("key_withdrawn"));
    }
    if o.taken.contains(&me) || o.taken.contains(&key.mark) {
        return Ok(Some("reviewer_counted_twice"));
    }
    if d["kind"] != "review" || d["subject"]["kind"] != "patch" || d["subject"]["digest"] != subject {
        return Ok(Some("review_of_another_patch"));
    }
    let time = |k: &str| d[k].as_str().and_then(utc_millis);
    let current = matches!((time("decided_at"), time("expires_at")), (Some(from), Some(to)) if (from..to).contains(&office.now));
    if as_integer(&e["epoch"]) != Some(office.epoch()?) || !current {
        return Ok(Some("review_not_current"));
    }
    if d["outcome"] != "allow" {
        return Ok(Some("review_rejected"));
    }
    o.taken.extend([me, key.mark]);
    Ok(None)
}

/// What is verified, by whom, and with what.
pub struct Order<'a> {
    /// The valid task that the patch belongs to.
    pub task: &'a Value,
    /// The patch.
    pub candidate: &'a Candidate,
    /// `{ id, role, kind }` of the writer.
    pub author: &'a Value,
    /// See [`Plan::from_value`].
    pub plan: &'a Value,
    /// A clone that holds the base.
    pub repo: &'a Path,
    /// A broker session with the duty to verify. The broker refuses it to an actor who wrote for this task.
    pub who: &'a Who,
    /// What the reviewers signed.
    pub reviews: &'a Reviews,
    /// For each run.
    pub limits: Limits,
    /// The registered key of the verifier.
    pub key: &'a SigningKey,
}
/// The result of a verification.
#[derive(Clone, Debug)]
pub struct Verdict {
    /// The signed receipt.
    pub envelope: Value,
    /// Reasons by check. They hold no expected value, so the writer may see them.
    pub findings: BTreeMap<String, Vec<Finding>>,
    /// Allowed patterns that a person should look at.
    pub risks: Vec<Finding>,
}
impl Verdict {
    /// The receipt without its signature.
    #[must_use]
    pub fn receipt(&self) -> &Value {
        &self.envelope["receipt"]
    }
}

struct Done {
    /// It ran to its end.
    ran: bool,
    /// It reached a limit.
    stopped: bool,
    exit_code: Option<i64>,
    met: bool,
}
/// The checks of a receipt while they are made.
#[derive(Default)]
struct Sheet {
    list: Vec<Value>,
    findings: BTreeMap<String, Vec<Finding>>,
    passed: usize,
    failed: usize,
    not_run: usize,
}
impl Sheet {
    fn add(&mut self, id: &str, outcome: &'static str, found: Vec<Finding>, case: Option<(&Case, Option<i64>)>) -> Result<()> {
        *match outcome {
            "passed" => &mut self.passed,
            "failed" => &mut self.failed,
            _ => &mut self.not_run,
        } += 1;
        let (argv, required, exit_code) = case.map_or((None, true, None), |(c, x)| (Some(&c.argv), c.required, x));
        self.list
            .push(json!({ "id": id, "argv": argv, "required": required, "outcome": outcome, "exit_code": exit_code, "output_digest": digest(&list(&found))? }));
        if !found.is_empty() {
            self.findings.insert(id.to_owned(), found);
        }
        Ok(())
    }
    fn found(&mut self, id: &str, found: Vec<Finding>) -> Result<()> {
        let outcome = if found.is_empty() { "passed" } else { "failed" };
        self.add(id, outcome, found, None)
    }
}

/// Checks a candidate and signs what was found. An error means that there is no verdict at all.
pub fn verify_candidate<J: Jail>(desk: &Desk<J>, trust: &Trust, order: &Order) -> Result<Verdict> {
    let Order { task, candidate, author, who, .. } = *order;
    let started = (desk.now)();
    let office = || Office { broker: desk.broker, trust, now: (desk.now)() };
    let at_start = office();
    assert_contract("task", task)?;
    let plan = Plan::from_value(order.plan)?;
    if task["mode"] != "write" {
        return no("task_not_writable");
    }
    if task["target"]["repo"] != candidate.repo() {
        return no("candidate_wrong_repository");
    }
    if task["target"]["base_sha"] != candidate.base_sha() {
        return no("candidate_wrong_base");
    }
    if task["id"] != *who.task_id {
        return no("verifier_wrong_task");
    }
    let me = id_of(&who.actor);
    let (Some(writer), Some(mine)) = (at_start.identity(id_of(author)), at_start.identity(me)) else {
        return no("identity_not_registered");
    };
    if writer == mine {
        return no("verifier_is_author");
    }
    let check_author = |office: &Office<'_>| {
        if !office.is(author) {
            return no("author_not_registered");
        }
        if office.withdrawn(id_of(author), None)? {
            return no("author_withdrawn");
        }
        // Match every writer the authority recorded, including writers added while the review was running.
        if desk.broker.writers_of(&who.task_id)?.iter().any(|w| office.identity(w).as_ref() != Some(&writer)) {
            return no("author_is_not_the_writer");
        }
        Ok(())
    };
    check_author(&at_start)?;
    let mark = public_key_text(&order.key.verifying_key());
    // Nobody could use a receipt with another key.
    let Some(key) = at_start.signer(me, |k| public_key_text(k) == mark).filter(|_| at_start.is(&who.actor)) else {
        return no("verifier_not_registered");
    };
    let may_go_on = || {
        if desk.broker.stopped()? {
            return Err(DsiError::with(Kind::Refused, "broker_denied", "halted"));
        }
        if office().withdrawn(me, Some(key.keyid))? { no("verifier_withdrawn") } else { Ok(()) }
    };
    may_go_on()?;

    let base = read_revision(order.repo, candidate.base_sha())?;
    let input = Input { base: &base.files, masked: &base.masked, candidate, task };
    let mut sheet = Sheet::default();
    sheet.found("candidate.applies", checks::applies_to_base(&input))?;
    sheet.found("scope.write", checks::scope(&input))?;
    sheet.found("scope.protected", checks::protected_paths(&input))?;
    sheet.found("dependencies.unchanged", checks::dependencies(&input))?;
    sheet.found("tests.integrity", checks::test_integrity(&input))?;
    sheet.found("redaction.scan", checks::redaction(&input))?;
    sheet.found("holdout.isolation", checks::holdout(&input, &plan))?;
    let (block, risks) = checks::security(&input);
    sheet.found("security.rules", block)?;

    // Hostile code only runs when the static checks found nothing.
    if sheet.failed == 0 {
        run_cases(desk, order, &plan, &mut sheet)?;
    } else {
        for c in &plan.cases {
            sheet.add(&format!("case.{}", c.id), "not_run", vec![Finding::new("static_checks_failed", None)], Some((c, None)))?;
        }
    }

    let mut others = Others { author: id_of(author), verifier: me, taken: HashSet::from([mark]) };
    let at_review = office();
    for (id, role) in REQUIRED_REVIEWS {
        let why = review_problem(order.reviews.get(id), role, candidate.digest(), &at_review, &mut others)?;
        let outcome = why.map_or("passed", |w| if w == "review_missing" { "not_run" } else { "failed" });
        sheet.add(id, outcome, why.map(|w| Finding::new(w, None)).into_iter().collect(), None)?;
    }

    let blocked = sheet.list.iter().any(|c| c["required"] == true && c["outcome"] == "not_run");
    let result = if sheet.failed > 0 {
        "failed"
    } else if blocked || sheet.passed == 0 {
        "incomplete"
    } else {
        "passed"
    };
    let mut inputs = BTreeSet::from([digest(task)?, plan.digest.clone(), desk.runner.tool_pin().1]);
    for (id, _) in REQUIRED_REVIEWS {
        if let Some(r) = order.reviews.get(id) {
            inputs.insert(digest(r)?);
        }
    }
    let mut limitations = vec![
        "Static rules find known patterns only. They do not show that the patch is safe.".to_owned(),
        "Independence is by registered identity. Two registrations for one person or model are not detected.".to_owned(),
    ];
    if !base.masked.is_empty() {
        limitations.push(format!("{} credential-named file(s) of the base were left out of the run.", base.masked.len()));
    }
    let utc = |ms: i64| utc_text(ms).ok_or_else(|| DsiError::new(Kind::Unavailable, "time_invalid"));
    let short = candidate.digest().get(..16).unwrap_or_default();
    let receipt = json!({
        "schema": "dsi.receipt.v1", "id": format!("receipt-{short}-{started}"), "task_id": task["id"], "subject": { "kind": "patch", "digest": candidate.digest() },
        "repo": candidate.repo(), "base_sha": candidate.base_sha(), "author": author, "verifier": who.actor, "independent": true, "checks": sheet.list,
        "counts": { "passed": sheet.passed, "failed": sheet.failed, "skipped": 0, "not_run": sheet.not_run }, "result": result,
        "input_digests": inputs, "output_digests": [digest(&list(&risks))?],
        "environment": {
            "platform": format!("{}-{}", std::env::consts::OS, std::env::consts::ARCH), "runtime": concat!("dsi-review ", env!("CARGO_PKG_VERSION")),
            "isolation": "container", "network": "denied",
        },
        "limitations": limitations, "started_at": utc(started)?, "finished_at": utc(started.max((desk.now)()))?,
    });
    assert_contract("receipt", &receipt)?;
    may_go_on()?;
    check_author(&office())?;
    Ok(Verdict { envelope: sign_receipt(receipt, order.key)?, findings: sheet.findings, risks })
}

/// Runs every case once on the base and several times on the candidate. Both workspaces are gone afterwards in any case.
fn run_cases<J: Jail>(desk: &Desk<J>, order: &Order, plan: &Plan, sheet: &mut Sheet) -> Result<()> {
    let c = order.candidate;
    let space = |files: &[Change]| {
        let all: Vec<Change> = files.iter().chain(&plan.files).cloned().collect();
        desk.runner.create_workspace(order.repo, c.base_sha(), &all)
    };
    let mut before = space(&[])?;
    let mut now = match space(c.files()) {
        Ok(s) => s,
        Err(e) => {
            desk.runner.destroy(before)?;
            return Err(e);
        }
    };
    let ran = plan.cases.iter().try_for_each(|case| one_case(desk, order, plan, case, (&mut before, &mut now), sheet));
    let gone = [desk.runner.destroy(before), desk.runner.destroy(now)];
    ran?;
    gone.into_iter().collect()
}
fn one_case<J: Jail>(desk: &Desk<J>, order: &Order, plan: &Plan, case: &Case, (base, now): (&mut J::Space, &mut J::Space), sheet: &mut Sheet) -> Result<()> {
    let argv: Vec<&str> = case.argv.iter().map(String::as_str).collect();
    let once = |ws: &mut J::Space| {
        let options = RunOptions { limits: order.limits.clone(), read_only_work: true, ..RunOptions::default() };
        let r = desk.run(order.who, ws, Place { path: "verification-root/", lease: None }, &argv, options)?;
        let ran = r.status == Status::Completed;
        let met = ran && r.exit_code == Some(case.exit_code) && r.stdout == case.stdout;
        Ok::<_, DsiError>(Done { ran, stopped: r.status == Status::Limit, exit_code: r.exit_code, met })
    };
    let before = once(base)?;
    let after = (0..plan.repeats).map(|_| once(now)).collect::<Result<Vec<_>>>()?;
    let any = |f: fn(&Done) -> bool| after.iter().any(f);
    let (outcome, code) = if !before.ran {
        ("not_run", Some("base_run_inconclusive"))
    } else if any(|a| !a.ran && !a.stopped) {
        ("not_run", Some("candidate_run_inconclusive"))
    } else if case.regression && before.met {
        ("failed", Some("already_passes_on_base"))
    } else if !case.regression && !before.met {
        ("failed", Some("fails_on_base"))
    } else if after.iter().all(|a| a.met) {
        ("passed", None)
    } else if any(|a| a.met) {
        ("failed", Some("flaky"))
    } else if any(|a| a.stopped) {
        ("failed", Some("limit_reached"))
    } else {
        ("failed", Some("wrong_result"))
    };
    // The shared contract knows no other code than 0 for a pass.
    let last = after.last().and_then(|a| a.exit_code).filter(|n| outcome != "passed" || *n == 0);
    sheet.add(&format!("case.{}", case.id), outcome, code.map(|c| Finding::new(c, None)).into_iter().collect(), Some((case, last)))
}
