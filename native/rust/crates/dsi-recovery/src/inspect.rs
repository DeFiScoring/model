//! Runs the installed read-only store checks against a private, stopped copy.
use crate::files::{from_io, inside, real};
use crate::{no, refused};
use dsi_contracts::digest;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::json::parse;
use dsi_policy::shapes::has_exact_keys;
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::io::{Read, Seek};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const REPORT_LIMIT: u64 = 256 * 1024;
const PYTHON_STORES: [&str; 3] = ["attempts", "research", "verified"];

pub(crate) struct Verifier {
    program: PathBuf,
    floor: PathBuf,
}

pub(crate) fn separate_floor(floor: &Path, backup: &Path, target: &Path, authority_anchor: &Path) -> Result<PathBuf> {
    let floor = real(floor)?;
    for root in [backup, target, authority_anchor] {
        if inside(&floor, root)? || inside(root, &floor)? {
            return no("restore_floor_not_separate");
        }
    }
    if !floor.is_dir() {
        return Err(DsiError::new(Kind::Unavailable, "restore_floor_missing"));
    }
    Ok(floor)
}

impl Verifier {
    pub(crate) fn new(program: &Path, floor: &Path, backup: &Path, target: &Path, authority_anchor: &Path) -> Result<Self> {
        let floor = separate_floor(floor, backup, target, authority_anchor)?;
        let program = std::fs::canonicalize(program).map_err(|_| DsiError::new(Kind::Unavailable, "restore_verifier_missing"))?;
        if !program.is_file() || inside(&program, backup)? || inside(&program, target)? {
            return no("restore_verifier_not_installed");
        }
        Ok(Self { program, floor })
    }

    fn run(&self, copy: &Path, python: bool, metering: Option<&Path>) -> Result<(Option<i32>, Value)> {
        let (command, subcommand, floor_flag) = if python { ("restored", "check", "--watermarks") } else { ("tasks", "restored", "--anchor") };
        let failed = || DsiError::new(Kind::Unavailable, "restore_verifier_failed");
        // A file avoids blocking on a full pipe or on descendants holding stdout open.
        let mut output = tempfile::tempfile_in(copy.parent().unwrap_or(copy)).map_err(from_io)?;
        let mut cmd = Command::new(&self.program);
        cmd.args([command, subcommand])
            .arg(copy)
            .arg(floor_flag)
            .arg(&self.floor)
            .current_dir(copy)
            .env_clear()
            .env("HOME", copy)
            .env("DSI_HOME", copy)
            .env("PATH", "/usr/bin:/bin")
            .env("PYTHONDONTWRITEBYTECODE", "1")
            .stdin(Stdio::null())
            .stdout(Stdio::from(output.try_clone().map_err(from_io)?))
            .stderr(Stdio::null());
        if let Some(baseline) = metering.filter(|_| python) {
            cmd.arg("--metering-baseline").arg(baseline);
        }
        let mut child = cmd.spawn().map_err(|_| failed())?;
        let until = Instant::now() + Duration::from_secs(30);
        let outcome = loop {
            match child.try_wait() {
                Ok(Some(status)) => break Ok(status.code()),
                Ok(None) if Instant::now() < until && output.metadata().is_ok_and(|m| m.len() <= REPORT_LIMIT) => {
                    std::thread::sleep(Duration::from_millis(10));
                }
                _ => break Err(failed()),
            }
        };
        if outcome.is_err() {
            let _ = child.kill();
            let _ = child.wait();
        }
        let code = outcome?;
        output.rewind().map_err(from_io)?;
        let mut bytes = vec![];
        output.take(REPORT_LIMIT + 1).read_to_end(&mut bytes).map_err(from_io)?;
        if u64::try_from(bytes.len()).unwrap_or(u64::MAX) > REPORT_LIMIT {
            return Err(failed());
        }
        let report = parse(&bytes).map_err(|_| failed())?;
        Ok((code, report))
    }
}

fn verified_report(code: Option<i32>, report: &Value, expected: &[&str], group: &str) -> Result<Value> {
    let bad = || DsiError::with(Kind::Refused, "restore_report_invalid", group);
    if report["schema"] != "dsi.restore-check.v1" || !has_exact_keys(report, &["schema", "state", "code", "stores"]) {
        return Err(bad());
    }
    match (code, report["state"].as_str()) {
        (Some(1), Some("unproven")) => return Err(DsiError::with(Kind::Refused, "restore_store_unproven", group)),
        (Some(3), Some("refused")) => return Err(DsiError::with(Kind::Refused, "restore_store_refused", group)),
        (Some(0), Some("current")) if report["code"].is_null() => {}
        _ => return Err(bad()),
    }
    let mut names = BTreeSet::new();
    for store in report["stores"].as_array().ok_or_else(bad)? {
        let name = store["store"].as_str().ok_or_else(bad)?;
        let top = name.split('/').next().ok_or_else(bad)?;
        if store["state"] != "current" || !store["code"].is_null() || !expected.contains(&top) || !names.insert(name) {
            return Err(bad());
        }
        if group == "tasks" {
            if name != "tasks" {
                return Err(bad());
            }
            if store["leases"].as_u64().ok_or_else(bad)? != 0 {
                return no("restore_task_leases_present");
            }
        }
    }
    if expected.iter().any(|want| !names.iter().any(|name| name.split('/').next() == Some(*want))) {
        return Err(bad());
    }
    Ok(json!({ "stores": expected, "report_digest": digest(report)? }))
}

pub(crate) fn run(copy: &Path, stores: &[&str], python: Option<&Verifier>, tasks: Option<&Verifier>, metering: Option<&Path>) -> Result<Value> {
    let (python_stores, other): (Vec<_>, Vec<_>) = stores.iter().copied().partition(|s| PYTHON_STORES.contains(s));
    let has_python = !python_stores.is_empty();
    let has_tasks = other.contains(&"tasks");
    if other.iter().any(|s| *s != "tasks") || python.is_some() != has_python || tasks.is_some() != has_tasks {
        return Err(refused("restore_verification_scope"));
    }
    let check = |verifier: Option<&Verifier>, expected: &[&str], is_python, group| {
        verifier
            .map(|v| {
                let (code, report) = v.run(copy, is_python, metering)?;
                verified_report(code, &report, expected, group)
            })
            .transpose()
    };
    Ok(json!({ "python": check(python, &python_stores, true, "python")?, "tasks": check(tasks, &other, false, "tasks")? }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_successful_exit_cannot_hide_missing_or_noncurrent_store_evidence() {
        let report = |stores| json!({ "schema": "dsi.restore-check.v1", "state": "current", "code": null, "stores": stores });
        let current = json!({ "store": "tasks", "state": "current", "code": null, "leases": 0 });
        for bad in [
            json!([]),
            json!([current.clone(), current.clone()]),
            json!([{ "store": "tasks", "state": "unproven", "code": "no_anchor", "leases": 0 }]),
            json!([{ "store": "tasks", "state": "current", "code": null, "leases": 1 }]),
        ] {
            assert!(verified_report(Some(0), &report(bad), &["tasks"], "tasks").is_err());
        }
        assert!(verified_report(Some(3), &report(json!([current.clone()])), &["tasks"], "tasks").is_err());
        assert!(verified_report(Some(0), &report(json!([current])), &["tasks"], "tasks").is_ok());
    }
}
