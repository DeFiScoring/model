//! Stop everything, and show what is left. Stopping never needs an approval, and it still kills running jobs when the
//! authority itself is broken.
use dsi_authority::broker::{Approvals, Broker};
use dsi_authority::store::{Authority, Clock, Dirs, announce_stop};
use dsi_contracts::error::{DsiError, Result};
use dsi_isolation::host::{kill_cgroup, list_cgroups};
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{ErrorKind, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

/// What to stop, and who says so.
pub struct Stop<'a> {
    /// The authority.
    pub dirs: &'a Dirs,
    /// Its clock.
    pub clock: Clock,
    /// Goes into the audit.
    pub by: &'a str,
    /// Goes into the audit as a digest.
    pub reason: &'a str,
    /// Files that allow a service to run which does not ask the broker while it runs. Anything but `enabled` means stopped.
    pub switches: &'a [PathBuf],
    /// Only the jobs of this runner. Leave it out in a real emergency: then every DSI job on this host ends.
    pub runner: Option<&'a Path>,
}
/// What the stop has done.
#[derive(Clone, Debug)]
pub struct Stopped {
    /// The halt is recorded, and survives a restart.
    pub halted: bool,
    /// Whoever asks the authority is refused, also while the halt is not recorded.
    pub announced: bool,
    /// Why the halt is not recorded.
    pub authority: Option<String>,
    /// The entry of the halt.
    pub audit_id: Option<String>,
    /// Jobs that were killed.
    pub jobs_killed: usize,
    /// Jobs that still run.
    pub survived: Vec<String>,
    /// Switches that are off now.
    pub switches_thrown: usize,
    /// Switches that are still on.
    pub still_enabled: usize,
    /// Until every job that was found first was dead.
    pub first_kill_ms: u64,
    /// Until the end.
    pub ms: u64,
}
impl Stopped {
    /// True when everything is off and recorded.
    pub fn ok(&self) -> bool {
        self.halted && self.survived.is_empty() && self.still_enabled == 0
    }
    /// The form for an operator.
    pub fn to_value(&self) -> Value {
        json!({
            "ok": self.ok(), "halted": self.halted, "announced": self.announced, "authority": self.authority, "audit_id": self.audit_id,
            "jobs_killed": self.jobs_killed, "survived": self.survived, "switches_thrown": self.switches_thrown, "still_enabled": self.still_enabled,
            "first_kill_ms": self.first_kill_ms, "ms": self.ms,
        })
    }
}

/// A durable stop. A missing file already means stopped, and truncation does not require extra disk space.
fn throw_switch(file: &Path) -> bool {
    let flags = rustix::fs::OFlags::NOFOLLOW | rustix::fs::OFlags::NONBLOCK;
    match std::fs::OpenOptions::new().write(true).custom_flags(flags.bits().cast_signed()).open(file) {
        Ok(mut f) => {
            f.metadata().is_ok_and(|m| m.is_file() && m.nlink() == 1)
                && f.set_len(0).and_then(|()| f.write_all(b"stopped\n").or_else(|_| f.set_len(0))).and_then(|()| f.sync_all()).is_ok()
        }
        Err(e) => e.kind() == ErrorKind::NotFound,
    }
}
fn ms(t: Instant) -> u64 {
    u64::try_from(t.elapsed().as_millis()).unwrap_or(u64::MAX)
}

/// Stops everything. It always runs to the end and says what did not work.
pub fn stop(s: Stop) -> Stopped {
    let begin = Instant::now();
    // The recorded halt can wait up to ten seconds for a lock. Whatever needs no lock comes first.
    let announced = announce_stop(&s.dirs.anchor).is_ok();
    let still_enabled = s.switches.iter().filter(|f| !throw_switch(f)).count();
    let jobs = || -> BTreeSet<String> { list_cgroups().into_iter().filter(|id| s.runner.is_none_or(|r| r.join("jobs").join(id).exists())).collect() };
    let mut killed = BTreeSet::new();
    let mut kill = || -> Vec<String> { jobs().into_iter().filter(|id| kill_cgroup(id).map(|()| killed.insert(id.clone())).is_err()).collect() };
    kill();
    let first_kill_ms = ms(begin);
    let halt = || -> Result<Option<String>> {
        let a = Authority::open(s.dirs, s.clock)?;
        // A halt needs no actor.
        let b = Broker::new(&a, Principals::new(BTreeMap::new())?, BTreeMap::new(), Policy::shipped(), Approvals::SignedDecision);
        Ok(b.halt(s.by, s.reason)?)
    };
    let (halted, authority, audit_id) = match halt() {
        Ok(id) => (true, None, id),
        Err(DsiError { code, .. }) => (false, Some(code), None),
    };
    // Several passes: a job can start between the listing and the halt.
    let mut survived = vec![];
    for _ in 0..40 {
        survived = kill();
        if jobs().is_empty() {
            break;
        }
        // Supervisors remove their own cgroups.
        std::thread::sleep(Duration::from_millis(25));
    }
    let (jobs_killed, switches_thrown) = (killed.len(), s.switches.len() - still_enabled);
    Stopped { halted, announced, authority, audit_id, jobs_killed, survived, switches_thrown, still_enabled, first_kill_ms, ms: ms(begin) }
}
