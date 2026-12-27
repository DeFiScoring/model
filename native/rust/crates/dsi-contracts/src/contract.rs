//! The shared contracts: their JSON Schemas, and the rules that a schema cannot express.
use std::collections::BTreeSet;
use std::sync::OnceLock;

use serde_json::Value;

use crate::canonical::{canonical, compare, digest};
use crate::error::{DsiError, Kind, Result, fail};
use crate::schema::{Registry, is_plain_path};
use crate::time::utc_millis;

/// The contracts for documents.
pub const CONTRACTS: [&str; 6] = ["task", "evidence", "citation", "permission", "decision", "receipt"];
/// The contracts of the process protocol.
pub const MESSAGES: [&str; 4] = ["process-request", "process-response", "cli-call", "cli-result"];
/// Roles of the control plane. Every other role except `human-owner` is a specialist.
pub const SERVICE_ROLES: [&str; 3] = ["capability-broker", "verification-runner", "pr-submitter"];
/// The states that a task never leaves.
pub const TERMINAL_STATES: [&str; 3] = ["verified", "rejected", "expired"];

macro_rules! schemas {
    ($($name:literal),*) => { [$(($name, include_str!(concat!("../../../../../contracts/schemas/", $name)))),*] };
}
static FILES: [(&str, &str); 12] = schemas![
    "citation.v1.schema.json",
    "cli-call.v1.schema.json",
    "cli-result.v1.schema.json",
    "common.v1.schema.json",
    "decision.v1.schema.json",
    "evidence.v1.schema.json",
    "exact.v1.schema.json",
    "permission.v1.schema.json",
    "process-request.v1.schema.json",
    "process-response.v1.schema.json",
    "receipt.v1.schema.json",
    "task.v1.schema.json"
];

fn registry() -> Result<&'static Registry> {
    static REGISTRY: OnceLock<Result<Registry>> = OnceLock::new();
    REGISTRY.get_or_init(|| Registry::new(&FILES)).as_ref().map_err(Clone::clone)
}

/// True when a path is inside a scope: an exact path, or a prefix that ends in `/`. A path such as `src/a/../../b` is
/// in no scope, so ask about the allowed scope too and never only whether a path is excluded.
#[must_use]
pub fn in_scope<S: AsRef<str>>(path: &str, scopes: &[S]) -> bool {
    is_plain_path(path) && scopes.iter().map(AsRef::as_ref).any(|s| if s.ends_with('/') { path.starts_with(s) } else { path == s })
}

fn text<'a>(v: &'a Value, pointer: &str) -> &'a str {
    v.pointer(pointer).and_then(Value::as_str).unwrap_or_default()
}
fn count(v: &Value, pointer: &str) -> i64 {
    v.pointer(pointer).and_then(Value::as_i64).unwrap_or_default()
}
fn list<'a>(v: &'a Value, pointer: &str) -> &'a [Value] {
    v.pointer(pointer).and_then(Value::as_array).map_or(&[], Vec::as_slice)
}
fn is_null(v: &Value, pointer: &str) -> bool {
    v.pointer(pointer).is_none_or(Value::is_null)
}

struct Found(BTreeSet<String>);
impl Found {
    fn when(&mut self, bad: bool, rule: &str) {
        if bad {
            self.0.insert(format!("rule:{rule}"));
        }
    }
}

fn citation(c: &Value, f: &mut Found) {
    let git = text(c, "/kind") == "git";
    f.when(git && count(c, "/end_line") < count(c, "/start_line"), "line_range_reversed");
    f.when(git && count(c, "/end_byte") <= count(c, "/start_byte"), "byte_range_empty");
    let chars = c.pointer("/locator/end_char").is_some();
    f.when(text(c, "/kind") == "document" && chars && count(c, "/locator/end_char") <= count(c, "/locator/start_char"), "char_range_empty");
}

fn evidence(e: &Value, f: &mut Found) {
    let (trust, admitted) = (text(e, "/trust"), text(e, "/admission") == "admitted");
    f.when(text(e, "/kind") == "model-output" && !["untrusted", "unreviewed"].contains(&trust), "model_output_cannot_be_trusted");
    f.when(text(e, "/produced_by/kind") == "model" && ["deterministic", "reviewed"].contains(&trust), "model_cannot_vouch_for_itself");
    f.when(admitted && trust == "untrusted", "untrusted_evidence_admitted");
    f.when(admitted && list(e, "/citations").is_empty() && list(e, "/parents").is_empty(), "admitted_without_provenance");
    f.when(list(e, "/parents").contains(&e["id"]), "evidence_is_its_own_parent");
    for c in list(e, "/citations") {
        citation(c, f);
    }
}

fn task(t: &Value, f: &mut Found) {
    let (state, writes) = (text(t, "/state"), !list(t, "/scope/write").is_empty());
    let (read_only, leased, terminal) = (text(t, "/mode") == "read-only", !is_null(t, "/lease"), TERMINAL_STATES.contains(&state));
    f.when(read_only && writes, "read_only_task_has_write_scope");
    f.when(read_only && leased, "read_only_task_has_lease");
    f.when(!read_only && state != "proposed" && !writes, "write_task_without_write_scope");
    f.when(!read_only && ["leased", "running"].contains(&state) && !leased, "writer_without_lease");
    f.when(terminal == is_null(t, "/terminal_reason"), "terminal_reason_mismatch");
    f.when(terminal && leased, "terminal_task_holds_lease");
    f.when(t["parent"] == t["id"] || list(t, "/depends_on").contains(&t["id"]), "task_depends_on_itself");
}

fn decision(d: &Value, f: &mut Found) {
    let (kind, by) = (text(d, "/kind"), text(d, "/decided_by/kind"));
    f.when(kind == "human-approval" && by != "human", "approval_not_by_human");
    f.when(kind == "permission" && by == "model", "permission_decided_by_model");
    f.when(kind == "permission" && is_null(d, "/policy_digest"), "permission_without_policy");
}

fn receipt(r: &Value, f: &mut Found) {
    let (mut ids, mut blocked) = (BTreeSet::new(), false);
    let checks = list(r, "/checks");
    for c in checks {
        let outcome = text(c, "/outcome");
        f.when(!ids.insert(text(c, "/id")), "duplicate_check_id");
        blocked |= c["required"] == Value::Bool(true) && ["skipped", "not_run"].contains(&outcome);
        f.when(outcome == "passed" && !is_null(c, "/exit_code") && c["exit_code"] != 0, "passed_check_with_nonzero_exit");
    }
    let seen = |outcome: &str| checks.iter().filter(|c| text(c, "/outcome") == outcome).count();
    let wrong = |k: &str| r["counts"][k] != seen(k);
    f.when(["passed", "failed", "skipped", "not_run"].iter().any(|k| wrong(k)), "counts_do_not_match_checks");
    let result = if seen("failed") > 0 {
        "failed"
    } else if blocked || seen("passed") == 0 {
        "incomplete"
    } else {
        "passed"
    };
    f.when(text(r, "/result") != result, "result_does_not_follow_from_checks");
    f.when(r["independent"] == Value::Bool(true) && text(r, "/author/id") == text(r, "/verifier/id"), "verifier_is_author");
}

fn message(m: &Value, body: &str, f: &mut Found) -> Result<()> {
    let expected = Value::from(digest(&m[body])?);
    let failed = !is_null(m, "/error");
    if body == "input" {
        f.when(m["input_digest"] != expected, "input_digest_mismatch");
    } else {
        f.when(failed && !(is_null(m, "/output") && is_null(m, "/output_digest")), "error_with_output");
        f.when(!failed && m["output_digest"] != expected, "output_digest_mismatch");
    }
    Ok(())
}

fn dates(v: &Value, f: &mut Found) {
    match v {
        Value::Array(items) => items.iter().for_each(|v| dates(v, f)),
        Value::Object(map) => {
            for (k, v) in map {
                match v {
                    Value::String(s) if k == "at" || k.ends_with("_at") => f.when(utc_millis(s).is_none(), "impossible_date"),
                    _ => dates(v, f),
                }
            }
        }
        _ => {}
    }
}

/// A sorted list of problems. An empty list means that the value is valid. Values are never repeated, only places.
///
/// # Errors
/// `usage` for an unknown contract.
pub fn problems(name: &str, value: &Value) -> Result<Vec<String>> {
    if !CONTRACTS.contains(&name) && !MESSAGES.contains(&name) {
        return fail(Kind::Usage, "unknown_contract");
    }
    let mut found = Found(registry()?.problems(&format!("{name}.v1.schema.json"), value)?);
    if found.0.is_empty() {
        let range = match name {
            "decision" => Some(("/decided_at", "/expires_at")),
            "permission" => Some(("/requested_at", "/expires_at")),
            "receipt" => Some(("/started_at", "/finished_at")),
            "task" => Some(("/created_at", "/updated_at")),
            _ => None,
        };
        if !MESSAGES.contains(&name) {
            dates(value, &mut found);
        }
        if let Some((from, to)) = range.and_then(|(a, b)| Some((utc_millis(text(value, a))?, utc_millis(text(value, b))?))) {
            found.when(to < from, "time_range_reversed");
        }
        match name {
            "citation" => citation(value, &mut found),
            "evidence" => evidence(value, &mut found),
            "task" => task(value, &mut found),
            "decision" => decision(value, &mut found),
            "receipt" => receipt(value, &mut found),
            "process-request" => message(value, "input", &mut found)?,
            "process-response" => message(value, "output", &mut found)?,
            _ => {}
        }
        // A value that has no digest, such as an integer beyond 2^53 - 1, cannot be signed or cited. A strict reader refuses it already.
        if let Err(e) = canonical(value) {
            found.0.insert(format!("rule:{}", e.code));
        }
    }
    let mut out: Vec<_> = found.0.into_iter().collect();
    out.sort_by(|a, b| compare(a, b));
    Ok(out)
}

/// Fails with the first problems when a value does not fit its contract.
///
/// # Errors
/// `usage` with `invalid_NAME`.
pub fn assert_contract(name: &str, value: &Value) -> Result<()> {
    let mut list = problems(name, value)?;
    if list.is_empty() {
        return Ok(());
    }
    list.truncate(8);
    Err(DsiError::with(Kind::Usage, format!("invalid_{}", name.replace('-', "_")), list.join(", ")))
}

/// What a decision has to be about.
#[derive(Clone, Copy, Debug)]
pub struct Ask<'a> {
    /// The kind of the decision.
    pub kind: &'a str,
    /// The kind of its subject.
    pub subject_kind: &'a str,
    /// The exact subject. Its digest is compared.
    pub subject: &'a Value,
    /// The time to decide for.
    pub at: &'a str,
}

/// Why a decision does not allow this exact subject at this time, or `None` when it does.
#[must_use]
pub fn decision_refusal(d: &Value, ask: &Ask) -> Option<&'static str> {
    if !problems("decision", d).is_ok_and(|p| p.is_empty()) {
        return Some("invalid_decision");
    }
    let Some(now) = utc_millis(ask.at) else { return Some("invalid_time") };
    let subject = digest(ask.subject).ok();
    if text(d, "/kind") != ask.kind {
        Some("wrong_decision_kind")
    } else if text(d, "/subject/kind") != ask.subject_kind || subject.as_deref() != Some(text(d, "/subject/digest")) {
        Some("subject_changed")
    } else if text(d, "/outcome") != "allow" {
        Some("not_allowed")
    } else if utc_millis(text(d, "/decided_at")).is_none_or(|t| now < t) {
        Some("not_yet_valid")
    } else if utc_millis(text(d, "/expires_at")).is_none_or(|t| now >= t) {
        Some("decision_expired")
    } else {
        None
    }
}
