//! Validity of the shared contracts that carry authority: `dsi.permission.v1`,
//! `dsi.decision.v1` and `dsi.receipt.v1`.
//!
//! This is an adapter until `dsi-contracts` (#108) exists. The schemas in
//! `contracts/schemas/` stay the definition. `tests/vectors.rs` compares every
//! verdict here with the verdict of the legacy validator, and fails when one
//! of those schema files changes. It says only yes or no.
use crate::shapes::{as_count, as_integer, has_exact_keys, is_digest, is_id, is_reason, is_repo, is_revision};
use crate::time::utc_millis;
use serde_json::Value;
use std::collections::HashSet;

pub const ROLES: [&str; 20] = [
    "lead-orchestrator",
    "principal-architect",
    "repository-analyst",
    "defi-researcher",
    "protocol-specialist",
    "contract-assurance-analyst",
    "quant-researcher",
    "financial-mathematician",
    "python-ml-engineer",
    "typescript-cloudflare-engineer",
    "blockchain-data-engineer",
    "test-simulation-engineer",
    "data-integrity-analyst",
    "security-reviewer",
    "independent-code-reviewer",
    "documentation-evidence-editor",
    "capability-broker",
    "verification-runner",
    "pr-submitter",
    "human-owner",
];

fn text(v: &Value, ok: impl Fn(&str) -> bool) -> bool {
    v.as_str().is_some_and(ok)
}
fn one_of(v: &Value, list: &[&str]) -> bool {
    text(v, |s| list.contains(&s))
}
fn or_null(v: &Value, ok: impl Fn(&Value) -> bool) -> bool {
    v.is_null() || ok(v)
}
fn digest(v: &Value) -> bool {
    text(v, is_digest)
}
fn id(v: &Value) -> bool {
    text(v, is_id)
}
fn length(v: &Value, min: usize, max: usize) -> bool {
    text(v, |s| (min..=max).contains(&s.chars().count()))
}
fn list(v: &Value, max: usize, unique: bool, ok: impl Fn(&Value) -> bool) -> bool {
    v.as_array().is_some_and(|l| {
        // The items that must differ are all strings, so the text decides.
        l.len() <= max && l.iter().all(ok) && (!unique || l.iter().filter_map(Value::as_str).collect::<HashSet<_>>().len() == l.len())
    })
}
fn millis(v: &Value) -> Option<i64> {
    v.as_str().and_then(utc_millis)
}
fn in_order(from: &Value, to: &Value) -> bool {
    matches!((millis(from), millis(to)), (Some(a), Some(b)) if b >= a)
}

pub fn actor(v: &Value) -> bool {
    has_exact_keys(v, &["id", "role", "kind"])
        && id(&v["id"])
        && one_of(&v["role"], &ROLES)
        && one_of(&v["kind"], &["human", "model", "tool"])
        && (!one_of(&v["role"], &["capability-broker", "verification-runner"]) || v["kind"] == "tool")
}

/// An exact path, or a directory prefix that ends in one slash.
fn path_scope(s: &str) -> bool {
    let body = s.strip_suffix('/').unwrap_or(s);
    s.chars().count() <= 512
        && !body.is_empty()
        && body.split('/').all(|p| !matches!(p, "" | "." | ".."))
        && !s
            .chars()
            .any(|c| matches!(c, '\0'..='\u{1f}' | '\u{7f}' | '\u{2028}' | '\u{2029}' | '\\' | '*' | '?'))
}

pub fn permission(v: &Value) -> bool {
    has_exact_keys(
        v,
        &[
            "schema",
            "id",
            "actor",
            "task_id",
            "purpose",
            "operation",
            "tool",
            "inputs",
            "paths",
            "host",
            "max_bytes",
            "budget",
            "approval_digest",
            "requested_at",
            "expires_at",
        ],
    ) && v["schema"] == "dsi.permission.v1"
        && id(&v["id"])
        && actor(&v["actor"])
        && id(&v["task_id"])
        && text(&v["purpose"], is_reason)
        && text(&v["operation"], is_reason)
        && has_exact_keys(&v["tool"], &["name", "version", "digest"])
        && id(&v["tool"]["name"])
        && length(&v["tool"]["version"], 1, 64)
        && digest(&v["tool"]["digest"])
        && list(&v["inputs"], 256, false, |x| {
            has_exact_keys(x, &["digest", "classification", "bytes"])
                && digest(&x["digest"])
                && one_of(&x["classification"], &["public", "internal", "restricted"])
                && as_count(&x["bytes"]).is_some()
        })
        && list(&v["paths"], 256, true, |x| text(x, path_scope))
        && or_null(&v["host"], |x| {
            text(x, |s| {
                (1..=253).contains(&s.len()) && s.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'.' | b'-'))
            })
        })
        && as_count(&v["max_bytes"]).is_some()
        && has_exact_keys(
            &v["budget"],
            &["max_steps", "max_wall_ms", "max_tokens", "max_files", "max_changed_lines"],
        )
        && ["max_steps", "max_wall_ms"]
            .iter()
            .all(|k| as_count(&v["budget"][*k]).is_some_and(|n| n > 0))
        && ["max_tokens", "max_files", "max_changed_lines"]
            .iter()
            .all(|k| as_count(&v["budget"][*k]).is_some())
        && or_null(&v["approval_digest"], digest)
        && in_order(&v["requested_at"], &v["expires_at"])
}

pub fn decision(v: &Value) -> bool {
    has_exact_keys(
        v,
        &["schema", "id", "kind", "subject", "outcome", "reason", "decided_by", "policy_digest", "evidence_ids", "decided_at", "expires_at"],
    ) && v["schema"] == "dsi.decision.v1"
        && id(&v["id"])
        && one_of(&v["kind"], &["permission", "review", "gate", "human-approval"])
        && has_exact_keys(&v["subject"], &["kind", "digest"])
        && one_of(&v["subject"]["kind"], &["permission", "task", "patch", "evidence", "contract", "release", "receipt"])
        && digest(&v["subject"]["digest"])
        && one_of(&v["outcome"], &["allow", "deny", "abstain"])
        && text(&v["reason"], is_reason)
        && actor(&v["decided_by"])
        && or_null(&v["policy_digest"], digest)
        && list(&v["evidence_ids"], 256, true, id)
        && in_order(&v["decided_at"], &v["expires_at"])
        // Rules that the schema cannot express.
        && (v["kind"] != "human-approval" || v["decided_by"]["kind"] == "human")
        && (v["kind"] != "permission" || (v["decided_by"]["kind"] != "model" && !v["policy_digest"].is_null()))
}

pub fn receipt(v: &Value) -> bool {
    let shape = has_exact_keys(
        v,
        &[
            "schema",
            "id",
            "task_id",
            "subject",
            "repo",
            "base_sha",
            "author",
            "verifier",
            "independent",
            "checks",
            "counts",
            "result",
            "input_digests",
            "output_digests",
            "environment",
            "limitations",
            "started_at",
            "finished_at",
        ],
    ) && v["schema"] == "dsi.receipt.v1"
        && id(&v["id"])
        && id(&v["task_id"])
        && has_exact_keys(&v["subject"], &["kind", "digest"])
        && one_of(
            &v["subject"]["kind"],
            &["patch", "task", "index", "packet", "contract", "replay", "build"],
        )
        && digest(&v["subject"]["digest"])
        && text(&v["repo"], is_repo)
        && text(&v["base_sha"], is_revision)
        && actor(&v["author"])
        && actor(&v["verifier"])
        && v["independent"].is_boolean()
        && list(&v["checks"], 512, false, check)
        && has_exact_keys(&v["counts"], &["passed", "failed", "skipped", "not_run"])
        && one_of(&v["result"], &["passed", "failed", "incomplete"])
        && list(&v["input_digests"], 256, true, digest)
        && list(&v["output_digests"], 256, true, digest)
        && has_exact_keys(&v["environment"], &["platform", "runtime", "isolation", "network"])
        && length(&v["environment"]["platform"], 1, 64)
        && length(&v["environment"]["runtime"], 1, 64)
        && one_of(&v["environment"]["isolation"], &["none", "process", "container", "vm"])
        && one_of(&v["environment"]["network"], &["denied", "allowed", "unverified"])
        && list(&v["limitations"], 64, false, |x| length(x, 1, 500))
        && in_order(&v["started_at"], &v["finished_at"]);
    shape && counted(v)
}

fn check(c: &Value) -> bool {
    has_exact_keys(c, &["id", "argv", "required", "outcome", "exit_code", "output_digest"])
        && id(&c["id"])
        && or_null(&c["argv"], |x| {
            list(x, 64, false, |a| length(a, 0, 500)) && x.as_array().is_some_and(|l| !l.is_empty())
        })
        && c["required"].is_boolean()
        && one_of(&c["outcome"], &["passed", "failed", "skipped", "not_run"])
        && or_null(&c["exit_code"], |x| as_integer(x).is_some())
        && or_null(&c["output_digest"], digest)
}

/// The counts and the result have to follow from the checks.
fn counted(v: &Value) -> bool {
    let Some(checks) = v["checks"].as_array().filter(|l| !l.is_empty()) else {
        return false;
    };
    let n = |outcome: &str| checks.iter().filter(|c| c["outcome"] == outcome).count() as i64;
    let ids: HashSet<_> = checks.iter().filter_map(|c| c["id"].as_str()).collect();
    let blocked = checks
        .iter()
        .any(|c| c["required"] == true && one_of(&c["outcome"], &["skipped", "not_run"]));
    let result = if n("failed") > 0 {
        "failed"
    } else if blocked || n("passed") == 0 {
        "incomplete"
    } else {
        "passed"
    };
    ids.len() == checks.len()
        && !checks
            .iter()
            .any(|c| c["outcome"] == "passed" && as_integer(&c["exit_code"]).is_some_and(|x| x != 0))
        && ["passed", "failed", "skipped", "not_run"]
            .iter()
            .all(|k| as_count(&v["counts"][*k]) == Some(n(k)))
        && v["result"] == result
        && !(v["independent"] == true && v["author"]["id"] == v["verifier"]["id"])
}
