//! A restore or a migration that is killed at a step, for the tests: `interrupted FILE`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
use dsi_authority::store::{Dirs, system_clock};
use dsi_policy::trust::Trust;
use dsi_recovery::backup::{Restore, restore};
use dsi_recovery::migrate::migrate;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::PathBuf;

fn main() {
    let job: Value = serde_json::from_slice(&std::fs::read(std::env::args().nth(1).unwrap()).unwrap()).unwrap();
    let path = |k: &str| PathBuf::from(job[k].as_str().unwrap());
    let hook = |step: &str| {
        if job["stage"] == step {
            rustix::process::kill_process(rustix::process::getpid(), rustix::process::Signal::KILL).unwrap();
        }
    };
    let clock = match job["now"].as_i64() {
        Some(t) => Box::new(move || Some(t)) as _,
        None => system_clock(),
    };
    if job["trust"].is_object() {
        let trust = Trust::from_value(&job["trust"]).unwrap();
        migrate(&Dirs::new(path("state"), path("anchor")), &Dirs::new(path("to_state"), path("to_anchor")), Some(&trust), clock, &hook).unwrap();
    } else {
        let r = Restore { backup: &path("backup"), target: &path("target"), anchor: &path("anchor"), checks: BTreeMap::new(), unchecked: &[] };
        restore(&r, clock, &hook).unwrap();
    }
}
